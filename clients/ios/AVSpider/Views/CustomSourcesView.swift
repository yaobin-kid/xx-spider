import SwiftUI

/// 采集源管理：iOS 端查看自定义采集源、启停、单源采集、进入日志。
/// 规则本身仍在网页端配置，避免手机上填一堆选择器。
struct CustomSourcesView: View {
    @EnvironmentObject var api: APIClient

    @State private var sources: [CustomSourceItem] = []
    @State private var loading = false
    @State private var errorMessage: String?
    @State private var collectingId: String?
    @State private var togglingId: String?
    @State private var progress: ScrapeProgress?
    @State private var banner: String?
    @State private var logTarget: LogSheetTarget?

    var body: some View {
        List {
            if let errorMessage {
                Section {
                    Text(errorMessage)
                        .font(.footnote)
                        .foregroundStyle(.red)
                    Button("重新加载") { Task { await reload(forceRefresh: true) } }
                }
            }

            if loading && sources.isEmpty {
                Section { ProgressView() }
            } else if sources.isEmpty && errorMessage == nil {
                Section {
                    Text("暂无自定义采集源，请先在网页端创建。")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }

            Section {
                ForEach(sources) { source in
                    row(source)
                }
            } footer: {
                Text("启停会立即生效；采集只跑该源最近 1 页，已入库的会自动跳过。")
                    .font(.caption2)
            }
        }
        .navigationTitle("采集源管理")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    Task { await reload(forceRefresh: true) }
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .disabled(loading)
            }
        }
        .overlay(alignment: .top) {
            if let banner {
                Text(banner)
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .background(Color.blue.opacity(0.95))
                    .clipShape(Capsule())
                    .shadow(radius: 8)
                    .padding(.top, 8)
            }
        }
        .sheet(item: $logTarget) { target in
            ScrapeLogsView(initialSourceId: target.id)
                .environmentObject(api)
        }
        .task { await reload(forceRefresh: false) }
    }

    @ViewBuilder
    private func row(_ source: CustomSourceItem) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(source.name)
                        .font(.subheadline.weight(.semibold))
                    Text(source.id)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                Spacer()
                Toggle("", isOn: Binding(
                    get: { source.enabled },
                    set: { value in Task { await toggle(source, enabled: value) } }
                ))
                .labelsHidden()
                .disabled(togglingId == source.id)
            }

            if collectingId == source.id, let progress {
                VStack(alignment: .leading, spacing: 4) {
                    Text(progressLine(progress))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                    ProgressView(value: progressFraction(progress))
                        .tint(.blue)
                }
            }

            HStack(spacing: 8) {
                Button {
                    Task { await collect(source) }
                } label: {
                    Text(collectingId == source.id ? "采集中..." : "采集此源")
                        .font(.caption.weight(.semibold))
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(collectingId != nil)

                Button {
                    logTarget = LogSheetTarget(id: source.id)
                } label: {
                    Label("采集日志", systemImage: "doc.text.magnifyingglass")
                        .font(.caption.weight(.semibold))
                }
                .buttonStyle(.bordered)
                .controlSize(.small)

                Spacer()
            }
        }
        .padding(.vertical, 4)
        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
            Button {
                logTarget = LogSheetTarget(id: source.id)
            } label: {
                Label("日志", systemImage: "doc.text")
            }
            .tint(.blue)
        }
    }

    private func progressLine(_ progress: ScrapeProgress) -> String {
        var parts: [String] = []
        if progress.totalPages > 0 {
            parts.append("第 \(max(1, progress.page))/\(progress.totalPages) 页")
        }
        if progress.totalItems > 0 {
            parts.append("已处理 \(progress.processed)/\(progress.totalItems) 条")
        }
        parts.append("入库 \(progress.savedCount) 条")
        if progress.failedCount > 0 {
            parts.append("失败 \(progress.failedCount) 条")
        }
        return parts.joined(separator: " · ")
    }

    private func progressFraction(_ progress: ScrapeProgress) -> Double {
        guard progress.totalItems > 0 else { return 0 }
        return min(1, Double(progress.processed) / Double(progress.totalItems))
    }

    // MARK: - 数据

    private func reload(forceRefresh: Bool) async {
        loading = true
        errorMessage = nil
        do {
            sources = try await api.fetchCustomSources(forceRefresh: forceRefresh)
        } catch {
            errorMessage = error.localizedDescription
        }
        loading = false
    }

    private func toggle(_ source: CustomSourceItem, enabled: Bool) async {
        togglingId = source.id
        do {
            try await api.updateCustomSourceEnabled(sourceId: source.id, enabled: enabled)
            flash("\(source.name) 已\(enabled ? "启用" : "禁用")")
            await reload(forceRefresh: true)
        } catch {
            flash(error.localizedDescription)
        }
        togglingId = nil
    }

    private func collect(_ source: CustomSourceItem) async {
        collectingId = source.id
        progress = nil
        let poll = Task {
            while !Task.isCancelled {
                if let snapshot = try? await api.fetchScrapeProgress() {
                    progress = snapshot
                }
                try? await Task.sleep(nanoseconds: 800_000_000)
            }
        }
        do {
            let res = try await api.runScrape(sourceId: source.id)
            var message = "采集完成：新增 \(res.savedCount) 部，跳过 \(res.skippedCount ?? 0) 部"
            if let failed = res.detailFailedCount, failed > 0 {
                message += "，\(failed) 部详情失败（可在日志里只重试失败条目）"
            }
            flash(message)
            logTarget = LogSheetTarget(id: source.id)
        } catch {
            flash(error.localizedDescription)
        }
        poll.cancel()
        progress = nil
        collectingId = nil
    }

    private func flash(_ message: String) {
        banner = message
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            banner = nil
        }
    }
}

/// sheet(item:) 需要一个 Identifiable 值，这里给采集源 ID 包一层
private struct LogSheetTarget: Identifiable {
    let id: String
}