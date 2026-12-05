"""Plugin discovery, configuration management, and isolated execution runtime."""

from __future__ import annotations

import importlib.util
import inspect
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

from ..config import Settings
from ..db import Database, utc_now_iso
from ..security import merge_preserving_secrets, redact_sensitive_config


class PluginError(Exception):
    """Raised when a plugin cannot be found, is disabled, or fails execution."""


class PluginManager:
    """Discovers and runs scraper and downloader plugins following standard protocols."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self._module_cache: dict[tuple[str, str], ModuleType] = {}

    def _kind_dir(self, kind: str) -> Path:
        folder = "scrapers" if kind == "scraper" else "downloaders"
        return self.settings.plugins_dir / folder

    def discover_manifests(self, kind: str) -> list[dict[str, Any]]:
        """Read all valid manifest.json files under plugins/{scrapers|downloaders}."""
        base_dir = self._kind_dir(kind)
        if not base_dir.is_dir():
            return []
        manifests: list[dict[str, Any]] = []
        for child in sorted(base_dir.iterdir()):
            manifest_path = child / "manifest.json"
            entry_path = child / "plugin.py"
            if child.is_dir() and manifest_path.is_file() and entry_path.is_file():
                try:
                    data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    if data.get("id"):
                        data["_dir"] = str(child)
                        manifests.append(data)
                except Exception:
                    continue
        return manifests

    def _get_stored_record(self, kind: str, plugin_id: str, manifest: dict[str, Any]) -> dict[str, Any]:
        default_enabled = bool(manifest.get("defaultEnabled", True))
        default_config = dict(manifest.get("defaultConfig") or {})
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT enabled, config_json FROM plugin_configs WHERE kind = ? AND plugin_id = ?",
                (kind, plugin_id),
            ).fetchone()
            if row is None:
                now = utc_now_iso()
                conn.execute(
                    """
                    INSERT INTO plugin_configs (kind, plugin_id, enabled, config_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        kind,
                        plugin_id,
                        1 if default_enabled else 0,
                        json.dumps(default_config, ensure_ascii=False),
                        now,
                    ),
                )
                return {"enabled": default_enabled, "config": default_config}
            stored_cfg = json.loads(row["config_json"] or "{}")
            merged_cfg = {**default_config, **stored_cfg}
            return {"enabled": bool(row["enabled"]), "config": merged_cfg}

    def list_plugins(self, kind: str | None = None) -> list[dict[str, Any]]:
        """Return discovered plugins with sanitized config safe for client display."""
        kinds = [kind] if kind in ("scraper", "downloader") else ["scraper", "downloader"]
        results: list[dict[str, Any]] = []
        for k in kinds:
            for manifest in self.discover_manifests(k):
                pid = str(manifest["id"])
                rec = self._get_stored_record(k, pid, manifest)
                clean_manifest = {m_k: m_v for m_k, m_v in manifest.items() if not m_k.startswith("_")}
                results.append(
                    {
                        "kind": k,
                        "id": pid,
                        "manifest": clean_manifest,
                        "enabled": rec["enabled"],
                        "config": redact_sensitive_config(rec["config"]),
                    }
                )
        return results

    def get_plugin(self, kind: str, plugin_id: str) -> tuple[dict[str, Any], bool, dict[str, Any]]:
        """Return (manifest, enabled, raw_config) for server-internal execution."""
        for manifest in self.discover_manifests(kind):
            if manifest.get("id") == plugin_id:
                rec = self._get_stored_record(kind, plugin_id, manifest)
                return manifest, rec["enabled"], rec["config"]
        raise PluginError(f"未找到插件: {kind}/{plugin_id}")

    def update_plugin(
        self, kind: str, plugin_id: str, *, enabled: bool | None, config: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Enable/disable a plugin and update its config while preserving masked secrets."""
        manifest, current_enabled, current_cfg = self.get_plugin(kind, plugin_id)
        new_enabled = current_enabled if enabled is None else bool(enabled)
        new_cfg = (
            merge_preserving_secrets(current_cfg, config)
            if config is not None
            else current_cfg
        )
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE plugin_configs
                SET enabled = ?, config_json = ?, updated_at = ?
                WHERE kind = ? AND plugin_id = ?
                """,
                (
                    1 if new_enabled else 0,
                    json.dumps(new_cfg, ensure_ascii=False),
                    utc_now_iso(),
                    kind,
                    plugin_id,
                ),
            )
        clean_manifest = {m_k: m_v for m_k, m_v in manifest.items() if not m_k.startswith("_")}
        return {
            "kind": kind,
            "id": plugin_id,
            "manifest": clean_manifest,
            "enabled": new_enabled,
            "config": redact_sensitive_config(new_cfg),
        }

    def _load_module(self, kind: str, plugin_id: str, manifest: dict[str, Any]) -> ModuleType:
        cache_key = (kind, plugin_id)
        if cache_key in self._module_cache:
            return self._module_cache[cache_key]
        plugin_dir = Path(manifest["_dir"])
        entry_file = plugin_dir / "plugin.py"
        mod_name = f"avspider_plugin_{kind}_{plugin_id}"
        spec = importlib.util.spec_from_file_location(mod_name, entry_file)
        if spec is None or spec.loader is None:
            raise PluginError(f"无法加载插件入口: {entry_file}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        spec.loader.exec_module(module)
        self._module_cache[cache_key] = module
        return module

    async def execute_scraper(self, source_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute an enabled scraper plugin with Section 6.1 protocol payload."""
        manifest, enabled, raw_cfg = self.get_plugin("scraper", source_id)
        if not enabled:
            raise PluginError(f"采集插件未启用: {source_id}")
        module = self._load_module("scraper", source_id, manifest)
        runner = getattr(module, "run", None)
        if runner is None:
            raise PluginError(f"采集插件缺少 run(payload) 函数: {source_id}")
        enriched_payload = {**payload, "pluginConfig": raw_cfg}
        result = runner(enriched_payload)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, dict):
            raise PluginError(f"采集插件返回值格式无效: {source_id}")
        return result

    async def execute_downloader(self, downloader_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute an enabled downloader plugin with Section 6.2 protocol payload."""
        manifest, enabled, raw_cfg = self.get_plugin("downloader", downloader_id)
        if not enabled:
            raise PluginError(f"下载插件未启用: {downloader_id}")
        module = self._load_module("downloader", downloader_id, manifest)
        runner = getattr(module, "run", None)
        if runner is None:
            raise PluginError(f"下载插件缺少 run(payload) 函数: {downloader_id}")
        enriched_payload = {**payload, "config": raw_cfg}
        result = runner(enriched_payload)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, dict):
            raise PluginError(f"下载插件返回值格式无效: {downloader_id}")
        return result

    def resolve_downloader_id(self, preferred_id: str | None) -> str:
        """Select the requested enabled downloader or fall back to the first enabled one."""
        if preferred_id:
            _, enabled, _ = self.get_plugin("downloader", preferred_id)
            if enabled:
                return preferred_id
            raise PluginError(f"指定的下载器插件未启用: {preferred_id}")
        for item in self.list_plugins("downloader"):
            if item["enabled"]:
                return item["id"]
        raise PluginError("当前没有已启用的下载推送插件")
