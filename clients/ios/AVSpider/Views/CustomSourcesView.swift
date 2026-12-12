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
    // 批量采集：勾选多个源后按站点分组并行（同站点仍串行）
    @State private var isSelecting = false
    @State private var selectedIds: Set<String> = []
    @State private var batchRunning = false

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

            if let progress, let items = progress.sources, items.count > 1 {
                Section("并行采集进度") {
                    ForEach(items) { item in
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(item.sourceName.isEmpty ? item.sourceId : item.sourceName)
                                    .font(.caption.weight(.semibold))
                                Spacer()
                                Text(item.running ? "进行中" : (item.status == "ok" ? "完成" : "失败"))
                                    .font(.caption2)
                                    .foregroundStyle(
                                        item.running
                                            ? Color.blue
                                            : (item.status == "ok" ? Color.green : Color.red)
                                    )
                            }
                            Text(progressLine(item))
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }

            Section {
                ForEach(sources) { source in
                    row(source)
                }
            } footer: {
                Text(
                    isSelecting
                        ? "勾选多个采集源后并行采集：同域名串行、不同域名并行。"
                        : "启停会立即生效；采集只跑该源最近 1 页，已入库的会自动跳过。"
                )
                .font(.caption2)
            }
        }
        .navigationTitle("采集源管理")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                if !sources.isEmpty && collectingId == nil && !batchRunning {
                    Button(isSelecting ? "完成" : "选择") {
                        isSelecting.toggle()
                        if !isSelecting {
                            selectedIds.removeAll()
                        }
                    }
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    Task { await reload(forceRefresh: true) }
                } label: {
                    Image(systemName: "arrow.clockwise")
                }
                .disabled(loading)
            }
        }
        .safeAreaInset(edge: .bottom) {
            if isSelecting {
                HStack {
                    Text("已选 \(selectedIds.count) 个采集源")
                        .font(.footnote)
                    Spacer()
                    Button {
                        Task { await collectBatch() }
                    } label: {
                        Text(batchRunning ? "并行采集中..." : "并行采集选中")
                            .font(.footnote.weight(.semibold))
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(selectedIds.isEmpty || batchRunning || collectingId != nil)
                }
                .padding(.horizontal)
                .padding(.vertical, 8)
                .background(.bar)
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

    private static let lastScrapeTimeFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        return formatter
    }()

    private static let lastScrapeDateFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy/MM/dd"
        return formatter
    }()

    /// 上次采集时间：今天是「今天 HH:mm:ss」，其它日期显示完整日期。
    private func lastScrapeTimeText(_ iso: String) -> String {
        guard !iso.isEmpty else { return "-" }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        guard let date = fractional.date(from: iso) ?? plain.date(from: iso) else {
            return iso
        }
        let time = Self.lastScrapeTimeFormatter.string(from: date)
        if Calendar.current.isDateInToday(date) {
            return "今天 \(time)"
        }
        return "\(Self.lastScrapeDateFormatter.string(from: date)) \(time)"
    }

    @ViewBuilder
    private func row(_ source: CustomSourceItem) -> some View {
        HStack(alignment: .top, spacing: 10) {
            if isSelecting {
                Button {
                    toggleSelection(source.id)
                } label: {
                    Image(
                        systemName: selectedIds.contains(source.id)
                            ? "checkmark.circle.fill"
                            : "circle"
                    )
                    .font(.title3)
                    .foregroundStyle(
                        selectedIds.contains(source.id) ? Color.accentColor : Color.secondary
                    )
                }
                .buttonStyle(.plain)
                .padding(.top, 2)
            }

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
                    if !isSelecting {
                        Toggle("", isOn: Binding(
                            get: { source.enabled },
                            set: { value in Task { await toggle(source, enabled: value) } }
                        ))
                        .labelsHidden()
                        .disabled(togglingId == source.id || batchRunning)
                    }
                }

                if let stat = source.lastScrape {
                    let tone: Color = stat.status == "ok"
                        ? .green
                        : (stat.status == "running" ? .blue : .red)
                    HStack(spacing: 8) {
                        Text("上次 \(lastScrapeTimeText(stat.startedAt))")
                            .foregroundStyle(tone)
                        Text(stat.status == "ok" ? "成功" : (stat.status == "running" ? "采集中" : "失败"))
                            .foregroundStyle(tone)
                        Text("解析 \(stat.listItemCount)")
                        Text("入库 \(stat.savedCount)")
                        Text("跳过 \(stat.skippedCount)")
                        if stat.tombstoneSkipped > 0 {
                            Text("墓碑 \(stat.tombstoneSkipped)")
                        }
                        if stat.detailFailedCount > 0 {
                            Text("失败 \(stat.detailFailedCount)")
                                .foregroundStyle(Color.red.opacity(0.9))
                        }
                    }
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(tone.opacity(0.12))
                    .clipShape(RoundedRectangle(cornerRadius: 6))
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

                if !isSelecting {
                    HStack(spacing: 8) {
                        Button {
                            Task { await collect(source) }
                        } label: {
                            Text(collectingId == source.id ? "采集中..." : "采集此源")
                                .font(.caption.weight(.semibold))
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(collectingId != nil || batchRunning)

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
            }
        }
        .padding(.vertical, 4)
        .contentShape(Rectangle())
        .onTapGesture {
            if isSelecting {
                toggleSelection(source.id)
            }
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: true) {
            Button {
                logTarget = LogSheetTarget(id: source.id)
            } label: {
                Label("日志", systemImage: "doc.text")
            }
            .tint(.blue)
        }
    }

    /// 批量采集时按源展示“第几页 / 已处理 / 入库 / 失败”。
    private func progressLine(_ progress: ScrapeSourceProgress) -> String {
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

    private func toggleSelection(_ sourceId: String) {
        if selectedIds.contains(sourceId) {
            selectedIds.remove(sourceId)
        } else {
            selectedIds.insert(sourceId)
        }
    }

    /// 批量采集：同站点分组串行、不同站点并行，进度区按源展示。
    private func collectBatch() async {
        let targets = sources.filter { selectedIds.contains($0.id) }
        guard !targets.isEmpty else { return }
        batchRunning = true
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
            let res = try await api.runScrapeBatch(sourceIds: targets.map(\.id))
            var message = "并行采集完成：\(res.succeeded)/\(res.sourceCount) 个源，入库 \(res.savedCount) 部"
            if res.failed > 0 {
                message += "，\(res.failed) 个源失败"
            }
            flash(message)
            selectedIds.removeAll()
            isSelecting = false
        } catch {
            flash(error.localizedDescription)
        }
        poll.cancel()
        progress = nil
        batchRunning = false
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