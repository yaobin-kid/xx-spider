#!/usr/bin/env bash
#
# AVSpider 私有根 CA + 服务器证书签发脚本（方案 B：设备安装根证书后信任）
#
# 用法:
#   ./gen-certs.sh init-ca                              生成私有根 CA（只需执行一次）
#   ./gen-certs.sh issue  <域名或IP>[,<域名或IP>...]      用根 CA 签发服务器证书
#   ./gen-certs.sh renew  <域名或IP>[,<域名或IP>...]      重新签发服务器证书（根证书与设备信任不变）
#   ./gen-certs.sh verify                                校验证书链与 SAN
#
# 示例:
#   ./gen-certs.sh issue av.example.com,192.168.1.10
#   ./gen-certs.sh issue '*.example.com'                通配符证书，覆盖任意一级子域名
#   # 只用 IP 直连时也建议同时带上域名，方便以后切换
#   # 通配符一定要加引号，否则会被当前目录下的同名文件展开
#
# 产物:
#   deploy/certs/root/rootCA.key    根私钥（务必备份并离线保存，泄露等于所有设备失守）
#   deploy/certs/root/rootCA.crt    根证书 PEM
#   deploy/certs/root/rootCA.cer    根证书 DER —— 安装到 iOS 设备时用这个
#   deploy/certs/server/server.key  服务器私钥
#   deploy/certs/server/server.crt  服务器证书 —— nginx ssl_certificate 用这个
#   deploy/certs/server/server.ext  本次签发的扩展配置（含 SAN），续期时会覆盖
#

# 注意:
#   1. 根私钥 rootCA.key 不要提交仓库、不要发给任何人；产物目录已在 .gitignore 中。
#   2. 叶子证书续期不需要重装设备上的根证书；只有重建根 CA 才需要所有设备重装。
#   3. 需要 OpenSSL 1.1.1+（用到 -addext）。

set -euo pipefail
# 关闭通配符展开，允许直接传 *.ybns.pw 这类参数
set -f

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CERTS_DIR="${CERTS_DIR:-$SCRIPT_DIR/certs}"
ROOT_DIR="$CERTS_DIR/root"
SERVER_DIR="$CERTS_DIR/server"

ROOT_KEY="$ROOT_DIR/rootCA.key"
ROOT_CRT="$ROOT_DIR/rootCA.crt"
ROOT_CER="$ROOT_DIR/rootCA.cer"
ROOT_SRL="$ROOT_DIR/rootCA.srl"
ROOT_CNF="$ROOT_DIR/rootCA.cnf"

SERVER_KEY="$SERVER_DIR/server.key"
SERVER_CSR="$SERVER_DIR/server.csr"
SERVER_CRT="$SERVER_DIR/server.crt"
SERVER_EXT="$SERVER_DIR/server.ext"
SERVER_CNF="$SERVER_DIR/server-csr.cnf"

ROOT_DAYS="${ROOT_DAYS:-3650}"   # 根证书有效期（私有 CA 不受 Apple 398/825 天限制）
LEAF_DAYS="${LEAF_DAYS:-825}"    # 服务器证书有效期
CURVE="${CURVE:-P-256}"          # 可用 P-256 / P-384，iOS 全支持
ROOT_CN="${ROOT_CN:-AVSpider Private Root CA}"

require_openssl() {
  command -v openssl >/dev/null 2>&1 || {
    echo "错误：未找到 openssl，请先安装（如 apt install openssl）" >&2
    exit 1
  }
  local ver
  ver="$(openssl version | awk '{print $2}')"
  case "$ver" in
    1.0.*|0.*) echo "错误：OpenSSL 版本过低（$ver），需要 1.1.1 及以上" >&2; exit 1 ;;
  esac
}

init_ca() {
  if [[ -f "$ROOT_KEY" ]]; then
    echo "根 CA 已存在：$ROOT_KEY"
    echo "如确需重建，请先备份并删除整个 $ROOT_DIR 目录。"
    echo "警告：重建根 CA 后，所有已信任旧根证书的设备都必须重新安装并信任新根证书。"
    exit 1
  fi

  mkdir -p "$ROOT_DIR"
  chmod 700 "$ROOT_DIR"

  # 用配置文件而非 -subj，避免 Git Bash/Cygwin 把 "/O=..." 误当成路径转换
  cat > "$ROOT_CNF" <<EOF
[req]
distinguished_name = dn
x509_extensions = v3_ca
prompt = no

[dn]
O = AVSpider
CN = $ROOT_CN

[v3_ca]
basicConstraints = critical,CA:TRUE,pathlen:0
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
EOF

  openssl genpkey -algorithm EC -pkeyopt "ec_paramgen_curve:$CURVE" -out "$ROOT_KEY"
  openssl req -x509 -new -key "$ROOT_KEY" -sha256 -days "$ROOT_DAYS" \
    -config "$ROOT_CNF" -out "$ROOT_CRT"
  openssl x509 -in "$ROOT_CRT" -outform DER -out "$ROOT_CER"
  chmod 600 "$ROOT_KEY" "$ROOT_CNF"

  echo "== 根 CA 已生成 =="
  echo "  根私钥: $ROOT_KEY  （务必备份，不要外传）"
  echo "  根证书: $ROOT_CRT  （PEM）"
  echo "  安装用: $ROOT_CER  （DER，iOS 用这个文件）"
  openssl x509 -in "$ROOT_CRT" -noout -subject -dates
}

# 把 "a.com,192.168.1.10,fe80::1" 转成 OpenSSL 的 SAN 串
build_san() {
  local raw="$1" san="" item
  local IFS=','
  for item in $raw; do
    item="$(printf '%s' "$item" | tr -d '[:space:]')"
    [[ -z "$item" ]] && continue
    if [[ "$item" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || [[ "$item" == *:* ]]; then
      san="${san}IP:${item},"
    else
      san="${san}DNS:${item},"
    fi
  done
  san="${san%,}"
  if [[ -z "$san" ]]; then
    echo "错误：至少需要一个域名或 IP" >&2
    exit 1
  fi
  printf '%s' "$san"
}

issue_server() {
  local names="$1" san primary
  if [[ ! -f "$ROOT_KEY" || ! -f "$ROOT_CRT" ]]; then
    echo "错误：未找到根 CA，请先执行：$0 init-ca" >&2
    exit 1
  fi

  san="$(build_san "$names")"
  primary="${names%%,*}"
  primary="$(printf '%s' "$primary" | tr -d '[:space:]')"

  mkdir -p "$SERVER_DIR"

  # 每次签发都换新私钥，避免复用旧密钥
  openssl genpkey -algorithm EC -pkeyopt "ec_paramgen_curve:$CURVE" -out "$SERVER_KEY"

  cat > "$SERVER_CNF" <<EOF
[req]
distinguished_name = dn
prompt = no

[dn]
O = AVSpider
CN = $primary
EOF
  openssl req -new -key "$SERVER_KEY" -config "$SERVER_CNF" -out "$SERVER_CSR"

  # iOS 强制要求 SAN（只写 CN 会被判为证书不匹配）；用 IP 访问必须有 IP SAN
  cat > "$SERVER_EXT" <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
subjectAltName=$san
EOF

  openssl x509 -req -in "$SERVER_CSR" \
    -CA "$ROOT_CRT" -CAkey "$ROOT_KEY" \
    -CAcreateserial -CAserial "$ROOT_SRL" \
    -days "$LEAF_DAYS" -sha256 -extfile "$SERVER_EXT" \
    -out "$SERVER_CRT"

  chmod 600 "$SERVER_KEY" "$SERVER_CSR" "$SERVER_CNF"
  rm -f "$SERVER_CSR" "$SERVER_CNF"

  echo "== 服务器证书已签发 =="
  echo "  私钥: $SERVER_KEY"
  echo "  证书: $SERVER_CRT"
  echo "  SAN : $san"
  echo
  verify_server
  echo
  echo "nginx 里这样引用："
  echo "  ssl_certificate     $SERVER_CRT"
  echo "  ssl_certificate_key $SERVER_KEY"
  echo
  echo "提示：若 nginx 不是以 root 启动，请 chown 给运行用户并把私钥权限改为 640。"
}

verify_server() {
  if [[ ! -f "$SERVER_CRT" ]]; then
    echo "错误：未找到 $SERVER_CRT，请先执行 issue" >&2
    exit 1
  fi

  echo "== 证书链校验 =="
  openssl verify -CAfile "$ROOT_CRT" "$SERVER_CRT"

  echo "== 证书信息 =="
  openssl x509 -in "$SERVER_CRT" -noout -subject -issuer -dates

  echo "== SAN（必须包含你实际访问用的域名/IP） =="
  openssl x509 -in "$SERVER_CRT" -noout -ext subjectAltName
}

usage() {
  cat <<'EOF'
用法:
  ./gen-certs.sh init-ca                              生成私有根 CA（只需一次）
  ./gen-certs.sh issue  <域名或IP>[,<域名或IP>...]      签发服务器证书
  ./gen-certs.sh renew  <域名或IP>[,<域名或IP>...]      重新签发服务器证书
  ./gen-certs.sh verify                                校验证书链与 SAN

示例:
  ./gen-certs.sh init-ca
  ./gen-certs.sh issue av.example.com,192.168.1.10
  ./gen-certs.sh issue '*.example.com'
  通配符证书覆盖任意一级子域名（a.example.com），不含 example.com 本身，也不含多级（a.b.example.com）；
  需要这些就一起写上：./gen-certs.sh issue '*.example.com,example.com'

可用环境变量:
  ROOT_DAYS  根证书有效天数，默认 3650
  LEAF_DAYS  服务器证书有效天数，默认 825
  CURVE      密钥曲线，默认 P-256
  CERTS_DIR  证书输出目录，默认脚本同级的 certs
EOF
}

require_openssl

case "${1:-}" in
  init-ca)
    init_ca
    ;;
  issue|renew)
    if [[ $# -lt 2 ]]; then
      echo "错误：缺少域名/IP 参数" >&2
      usage
      exit 1
    fi
    if [[ "${1}" == "renew" ]]; then
      echo "重新签发服务器证书（设备上的根证书信任保持不变）"
    fi
    issue_server "$2"
    ;;
  verify)
    verify_server
    ;;
  -h|--help|help|"")
    usage
    ;;
  *)
    echo "错误：未知命令 $1" >&2
    usage
    exit 1
    ;;
esac
