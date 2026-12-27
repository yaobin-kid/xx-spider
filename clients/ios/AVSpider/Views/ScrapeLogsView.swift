import SwiftUI
import UIKit

/// 采集日志：按采集源查看最近 50 次采集的统计（解析 / 入库 / 已存在跳过 / 墓碑跳过），
/// 并展示失败条目队列 —— 支持只重试失败条目，不用整源重跑。
struct ScrapeLogsView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    /// 打开时优先展示的采集源（通常是首页当前筛选的源）
    var initialSourceId: String? = nil

    private enum LogFilter: String, CaseIterable {
        case all, ok, running, error

        var title: String {
            switch self {
            case .all: return "全部"
            case .ok: return "成功"
            case .running: return "采集中"
            case .error: return "失败"
            }
        }
    }

    /// 概览：跨规则一屏看清今天的数据与异常；明细：保留按源查看日志的方式
    private enum ViewMode: String, CaseIterable {
        case overview, detail

        var title: String {
            self == .overview ? "概览" : "明细"
        }
    }

    private enum OverviewRange: String, CaseIterable {
        case today, yesterday, week, all

        var title: String {
            switch self {
            case .today: return "今天"
            case .yesterday: return "昨天"
            case .week: return "近 7 天"
            case .all: return "全部"
            }
        }
    }

    @State private var sources: [SourceItem] = []
    @State private var selectedSource: String?
    @State private var logs: [CustomScrapeLog] = []
    @State private var failures: [ScrapeFailure] = []
    @State private var filter: LogFilter = .all
    @State private var loading = false
    @State private var retrying = false
    // 跨规则概览：默认展示，避免为了看整体情况反复切换规则
    @State private var mode: ViewMode = .overview
    @State private var range: OverviewRange = .today
    @State private var overview: ScrapeLogOverviewResponse?
    // 放弃失败条目：一直失败时可以不再重试，直接入墓碑跳过
    @State private var abandoning = false
    @State private var confirmAbandonAll = false
    @State private var pendingAbandon: ScrapeFailure?
    @State private var errorMessage: String?
    @State private var banner: String?

    private var customSources: [SourceItem] {
        sources.filter { $0.id.hasPrefix("custom_") }
    }

    private var currentSourceName: String {
        customSources.first(where: { $0.id == selectedSource })?.name ?? "选择采集源"
    }

    private var visibleLogs: [CustomScrapeLog] {
        switch filter {
        case .all: return logs
        case .ok: return logs.filter { $0.status == "ok" }
        case .running: return logs.filter { $0.status == "running" }
        case .error: return logs.filter { $0.status != "ok" && $0.status != "running" }
        }
    }

    private struct LogSummary {
        var parsed = 0
        var saved = 0
        var skipped = 0
        var tombstone = 0
        var noMagnet = 0
        var detailFailed = 0
    }

    /// 汇总始终基于当前采集源的全部日志，不随状态筛选变化。
    private var summary: LogSummary {
        logs.reduce(into: LogSummary()) { result, log in
            result.parsed += log.listItemCount
            result.saved += log.savedCount
            result.skipped += log.skippedCount
            result.tombstone += log.tombstoneSkipped
            result.noMagnet += log.noMagnetSkipped
            result.detailFailed += log.detailFailedCount
        }
    }

    /// 后端按时间倒序返回，图表恢复为左旧右新，最多展示最近 10 次。
    private var trendLogs: [CustomScrapeLog] {
        Array(logs.prefix(10).reversed())
    }

    private func combinedSkipCount(for log: CustomScrapeLog) -> Int {
        log.skippedCount + log.tombstoneSkipped + log.noMagnetSkipped
    }

    private func trendBarTotal(_ log: CustomScrapeLog) -> Int {
        max(
            log.listItemCount,
            log.savedCount + combinedSkipCount(for: log) + log.detailFailedCount
        )
    }

    private var trendMaximum: Int {
        max(trendLogs.map { trendBarTotal($0) }.max() ?? 0, 1)
    }

    var body: some View {
        NavigationStack {
            ZStack(alignment: .top) {
                Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

                ScrollView {
                    LazyVStack(spacing: 12) {
                        modePicker
                        if mode == .overview {
                            overviewContent
                        } else {
                            detailContent
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                }
                .refreshable { await reload() }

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
            .navigationTitle("采集日志")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("关闭") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    if mode == .overview {
                        Menu {
                            Button {
                                copyLogs()
                            } label: {
                                Label("复制概览", systemImage: "doc.on.doc")
                            }
                            Button {
                                Task { await reload() }
                            } label: {
                                Label("刷新", systemImage: "arrow.clockwise")
                            }
                        } label: {
                            Image(systemName: "ellipsis.circle")
                        }
                    } else {
                        Menu {
                            Button {
                                copyLogs()
                            } label: {
                                Label("复制当前日志", systemImage: "doc.on.doc")
                            }
                            if customSources.isEmpty {
                                Text("暂无自定义采集源")
                            } else {
                                Divider()
                                ForEach(customSources) { source in
                                    Button {
                                        selectedSource = source.id
                                        Task { await reload() }
                                    } label: {
                                        if source.id == selectedSource {
                                            Label(source.name, systemImage: "checkmark")
                                        } else {
                                            Text(source.name)
                                        }
                                    }
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: "line.3.horizontal.decrease.circle")
                                Text(currentSourceName)
                                    .lineLimit(1)
                            }
                            .font(.footnote.weight(.semibold))
                        }
                        .disabled(customSources.isEmpty)
                    }
                }
            }
            .task { await bootstrap() }
            .task(id: autoRefreshKey) {
                guard hasRunningWork else { return }
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 2_000_000_000)
                    if Task.isCancelled { break }
                    await reload()
                }
            }
            .alert(
                "放弃该失败条目？",
                isPresented: Binding(
                    get: { pendingAbandon != nil },
                    set: { if !$0 { pendingAbandon = nil } }
                ),
                presenting: pendingAbandon
            ) { item in
                Button("放弃", role: .destructive) {
                    pendingAbandon = nil
                    Task { await abandonFailure(item) }
                }
                Button("取消", role: .cancel) { pendingAbandon = nil }
            } message: { item in
                Text("「\(item.title.isEmpty ? item.externalId : item.title)」会加入墓碑，之后采集和重试都不再处理。")
            }
            .confirmationDialog(
                "放弃全部 \(failures.count) 条失败条目？",
                isPresented: $confirmAbandonAll,
                titleVisibility: .visible
            ) {
                Button("全部放弃（加入墓碑）", role: .destructive) {
                    Task { await abandonAllFailures() }
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text("这些条目将加入墓碑，之后采集和重试都不再处理。")
            }
        }
    }

    // MARK: - 概览（跨规则）

    private var modePicker: some View {
        HStack(spacing: 6) {
            ForEach(ViewMode.allCases, id: \.self) { item in
                Button {
                    guard mode != item else { return }
                    mode = item
                    errorMessage = nil
                    Task { await reload() }
                } label: {
                    Text(item.title)
                        .font(.caption.weight(.semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 7)
                        .background(mode == item ? Color.blue.opacity(0.55) : Color.white.opacity(0.06))
                        .foregroundStyle(mode == item ? Color.white : Color.secondary)
                        .clipShape(RoundedRectangle(cornerRadius: 8))
                }
                .buttonStyle(.plain)
            }
        }
    }

    private var rangePicker: some View {
        HStack(spacing: 6) {
            ForEach(OverviewRange.allCases, id: \.self) { item in
                Button {
                    guard range != item else { return }
                    range = item
                    Task { await reload() }
                } label: {
                    Text(item.title)
                        .font(.caption2.weight(.semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 5)
                        .background(range == item ? Color.white.opacity(0.16) : Color.white.opacity(0.05))
                        .foregroundStyle(range == item ? Color.white : Color.secondary)
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
        }
    }

    @ViewBuilder
    private var overviewContent: some View {
        rangePicker

        if let overview {
            overviewTotalsCard(overview)
            overviewCharts(overview)
            if overview.sources.isEmpty {
                emptyState(
                    icon: "tray",
                    title: "没有可展示的规则",
                    detail: "还没有启用任何自定义采集规则。"
                )
            } else {
                ForEach(overview.sources) { item in
                    overviewRuleRow(item)
                }
            }
        } else if let errorMessage {
            emptyState(icon: "exclamationmark.triangle", title: "加载失败", detail: errorMessage)
        } else if loading {
            ProgressView()
                .padding(.top, 60)
                .frame(maxWidth: .infinity)
        } else {
            emptyState(
                icon: "chart.bar.doc.horizontal",
                title: "暂无概览数据",
                detail: "采集一次后，这里会按规则汇总解析、入库、跳过与失败，异常规则会排在最前面。"
            )
        }
    }

    private func overviewTotalsCard(_ data: ScrapeLogOverviewResponse) -> some View {
        let totals = data.totals
        let problemCount = data.sources.filter { $0.hasProblem }.count
        let skipped = totals.skippedCount + totals.tombstoneSkipped + totals.noMagnetSkipped
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("\(range.title)汇总", systemImage: "sum")
                    .font(.subheadline.weight(.semibold))
                Spacer()
                if problemCount > 0 {
                    Text("\(problemCount) 个规则异常")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.red)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Color.red.opacity(0.15))
                        .clipShape(Capsule())
                } else {
                    Text("\(data.sources.count) 个规则")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }

            LazyVGrid(
                columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3),
                spacing: 8
            ) {
                summaryMetric("采集次数", totals.runCount, .blue)
                summaryMetric("解析", totals.listItemCount, .blue)
                summaryMetric("入库", totals.savedCount, .green)
                summaryMetric("跳过", skipped, .orange)
                summaryMetric("详情失败", totals.detailFailedCount, .red)
                summaryMetric("失败次数", totals.failedRuns, totals.failedRuns > 0 ? .red : .white.opacity(0.45))
            }

            if totals.runningRuns > 0 {
                Text("\(totals.runningRuns) 个采集任务进行中，数据会持续更新")
                    .font(.caption2)
                    .foregroundStyle(Color.blue)
            }
        }
        .padding(14)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    // MARK: - 概览图表

    private func overviewCharts(_ data: ScrapeLogOverviewResponse) -> some View {
        let totals = data.totals
        let skipped = totals.skippedCount + totals.tombstoneSkipped + totals.noMagnetSkipped
        let failed = totals.detailFailedCount
        return VStack(spacing: 12) {
            if totals.savedCount + skipped + failed > 0 {
                overviewDonutCard(totals)
            }
            if !data.recentRuns.isEmpty {
                overviewTrendCard(data.recentRuns)
            }
        }
    }

    private func overviewDonutCard(_ totals: ScrapeOverviewTotals) -> some View {
        let skipped = totals.skippedCount + totals.tombstoneSkipped + totals.noMagnetSkipped
        let failed = totals.detailFailedCount
        let segments: [(value: Int, color: Color)] = [
            (totals.savedCount, .green),
            (skipped, .orange),
            (failed, .red),
        ]
        let total = max(totals.savedCount + skipped + failed, 1)
        let legend: [(title: String, value: Int, color: Color)] = [
            ("入库", totals.savedCount, .green),
            ("跳过", skipped, .orange),
            ("失败", failed, .red),
        ]
        return VStack(alignment: .leading, spacing: 12) {
            Label("解析结果占比", systemImage: "chart.pie.fill")
                .font(.subheadline.weight(.semibold))

            HStack(spacing: 18) {
                OverviewDonutChart(
                    segments: segments,
                    centerTitle: "总解析",
                    centerValue: "\(totals.listItemCount)"
                )

                VStack(alignment: .leading, spacing: 9) {
                    ForEach(legend.indices, id: \.self) { index in
                        let item = legend[index]
                        HStack(spacing: 6) {
                            RoundedRectangle(cornerRadius: 2)
                                .fill(item.color)
                                .frame(width: 8, height: 8)
                            Text(item.title)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Spacer(minLength: 4)
                            Text("\(item.value)")
                                .font(.caption.weight(.semibold).monospacedDigit())
                                .foregroundStyle(item.color)
                            Text("\(Int((Double(item.value) / Double(total) * 100).rounded()))%")
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(.secondary)
                                .frame(width: 36, alignment: .trailing)
                        }
                    }
                }
                .frame(maxWidth: .infinity)
            }
        }
        .padding(14)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    private func overviewTrendCard(_ runs: [ScrapeOverviewRun]) -> some View {
        let labelStep = max(1, Int(ceil(Double(runs.count) / 4.0)))
        return VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("最近 \(runs.count) 次采集趋势", systemImage: "chart.line.uptrend.xyaxis")
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Text("左旧右新")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            HStack(spacing: 12) {
                chartLegend("入库", .green)
                chartLegend("跳过", .orange)
                chartLegend("失败", .red)
                Spacer(minLength: 0)
            }

            OverviewLineChart(runs: runs)
                .frame(height: 132)

            HStack(spacing: 0) {
                ForEach(runs.indices, id: \.self) { index in
                    Text(index % labelStep == 0 ? Self.formatChartTime(runs[index].startedAt) : "")
                        .font(.system(size: 8, weight: .medium, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
        .padding(14)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    private func overviewStatus(_ item: ScrapeOverviewSource) -> (text: String, color: Color) {
        if item.runningRuns > 0 { return ("采集中", .blue) }
        if item.failedRuns > 0 { return ("有失败", .red) }
        if item.detailFailedCount > 0 { return ("有失败条目", .red) }
        if item.runCount == 0 { return ("未采集", .white.opacity(0.45)) }
        return ("正常", .green)
    }

    private func overviewRuleRow(_ item: ScrapeOverviewSource) -> some View {
        let skipped = item.skippedCount + item.tombstoneSkipped + item.noMagnetSkipped
        let status = overviewStatus(item)
        return Button {
            selectedSource = item.sourceId
            mode = .detail
            errorMessage = nil
            Task { await reload() }
        } label: {
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 7) {
                    Circle()
                        .fill(status.color)
                        .frame(width: 7, height: 7)
                    Text(item.sourceName)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.white)
                        .lineLimit(1)
                    Spacer(minLength: 4)
                    Text(status.text)
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(status.color)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(status.color.opacity(0.15))
                        .clipShape(Capsule())
                }

                HStack(spacing: 0) {
                    overviewMetric("解析", item.listItemCount, .white.opacity(0.78))
                    overviewMetric("入库", item.savedCount, .green)
                    overviewMetric("跳过", skipped, .orange)
                    overviewMetric("失败", item.detailFailedCount, item.detailFailedCount > 0 ? .red : .white.opacity(0.5))
                }

                overviewRatioBar(saved: item.savedCount, skipped: skipped, failed: item.detailFailedCount)

                if item.hasProblem {
                    Text(item.problemReason)
                        .font(.caption2.weight(.medium))
                        .foregroundStyle(.red.opacity(0.9))
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } else if !item.lastStartedAt.isEmpty {
                    Text("最近 \(Self.formatLogTime(item.lastStartedAt)) · \(statusLabel(item.lastStatus)) · \(item.runCount) 次采集")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                        .minimumScaleFactor(0.8)
                }
            }
            .padding(12)
            .background(Color.white.opacity(0.05))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .stroke(
                        item.hasProblem ? Color.red.opacity(0.45) : Color.white.opacity(0.07),
                        lineWidth: 1
                    )
            )
        }
        .buttonStyle(.plain)
    }

    private func overviewMetric(_ title: String, _ value: Int, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .font(.system(size: 10))
                .foregroundStyle(.secondary)
            Text("\(value)")
                .font(.system(size: 15, weight: .semibold, design: .monospaced))
                .foregroundStyle(color)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// 入库 / 跳过 / 失败占比条，一眼看出这条规则的数据结构是否正常。
    private func overviewRatioBar(saved: Int, skipped: Int, failed: Int) -> some View {
        let total = max(saved + skipped + failed, 1)
        return GeometryReader { proxy in
            HStack(spacing: 0) {
                Rectangle()
                    .fill(Color.green.opacity(0.85))
                    .frame(width: proxy.size.width * CGFloat(saved) / CGFloat(total))
                Rectangle()
                    .fill(Color.orange.opacity(0.85))
                    .frame(width: proxy.size.width * CGFloat(skipped) / CGFloat(total))
                Rectangle()
                    .fill(Color.red.opacity(0.85))
                    .frame(width: proxy.size.width * CGFloat(failed) / CGFloat(total))
            }
            .clipShape(Capsule())
        }
        .frame(height: 4)
        .background(Color.white.opacity(0.06).clipShape(Capsule()))
    }

    // MARK: - 明细（按规则）

    @ViewBuilder
    private var detailContent: some View {
        if !logs.isEmpty {
            summarySection
            trendSection
        }
        filterBar
        failureSection

        if let errorMessage {
            emptyState(icon: "exclamationmark.triangle", title: "加载失败", detail: errorMessage)
        } else if loading && logs.isEmpty {
            ProgressView()
                .padding(.top, 80)
                .frame(maxWidth: .infinity)
        } else if visibleLogs.isEmpty {
            emptyState(
                icon: "doc.text.magnifyingglass",
                title: logs.isEmpty ? "暂无采集日志" : "当前筛选下没有日志",
                detail: logs.isEmpty
                    ? "在首页采集一次后，这里会记录解析条数、入库条数、跳过与墓碑跳过的统计。"
                    : "切换上方筛选可以查看其它状态的日志。"
            )
        } else {
            ForEach(visibleLogs) { log in
                logCard(log)
            }
        }
    }

    // MARK: - 汇总与趋势

    private var summarySection: some View {
        let totals = summary
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("最近日志汇总", systemImage: "sum")
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Text("共 \(logs.count) 次")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            LazyVGrid(
                columns: Array(repeating: GridItem(.flexible(), spacing: 8), count: 3),
                spacing: 8
            ) {
                summaryMetric("总解析", totals.parsed, .blue)
                summaryMetric("入库", totals.saved, .green)
                summaryMetric("已存在", totals.skipped, .orange)
                summaryMetric("墓碑", totals.tombstone, .orange.opacity(0.75))
                summaryMetric("无磁力", totals.noMagnet, .yellow)
                summaryMetric("详情失败", totals.detailFailed, .red)
            }
        }
        .padding(14)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    private func summaryMetric(_ title: String, _ value: Int, _ color: Color) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(.secondary)
            Text("\(value)")
                .font(.system(size: 20, weight: .bold, design: .monospaced))
                .foregroundStyle(color)
                .lineLimit(1)
                .minimumScaleFactor(0.7)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.vertical, 9)
        .background(Color.black.opacity(0.14))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private var trendSection: some View {
        let chartLogs = trendLogs
        let maximum = trendMaximum
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("最近 \(chartLogs.count) 次采集", systemImage: "chart.bar.fill")
                    .font(.subheadline.weight(.semibold))
                Spacer()
                Text("左旧右新")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            HStack(spacing: 12) {
                chartLegend("入库", .green)
                chartLegend("跳过", .orange)
                chartLegend("失败", .red)
                chartLegend("其他", .white.opacity(0.22))
                Spacer(minLength: 0)
            }

            HStack(alignment: .bottom, spacing: 4) {
                ForEach(chartLogs) { log in
                    trendBar(log, maximum: maximum)
                }
            }
            .frame(maxWidth: .infinity)
        }
        .padding(14)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    private func chartLegend(_ title: String, _ color: Color) -> some View {
        HStack(spacing: 4) {
            Circle()
                .fill(color)
                .frame(width: 5, height: 5)
            Text(title)
                .font(.system(size: 10))
                .foregroundStyle(.secondary)
        }
    }

    private func trendBar(_ log: CustomScrapeLog, maximum: Int) -> some View {
        let skipped = combinedSkipCount(for: log)
        let total = trendBarTotal(log)
        let other = max(0, total - log.savedCount - skipped - log.detailFailedCount)
        return VStack(spacing: 5) {
            Text("\(log.listItemCount)")
                .font(.system(size: 9, weight: .semibold, design: .monospaced))
                .foregroundStyle(.white.opacity(0.65))
                .lineLimit(1)
                .minimumScaleFactor(0.65)

            GeometryReader { proxy in
                ZStack(alignment: .bottom) {
                    RoundedRectangle(cornerRadius: 3)
                        .fill(Color.white.opacity(0.035))

                    VStack(spacing: 0) {
                        chartSegment(
                            count: other,
                            maximum: maximum,
                            height: proxy.size.height,
                            color: .white.opacity(0.22)
                        )
                        chartSegment(
                            count: log.detailFailedCount,
                            maximum: maximum,
                            height: proxy.size.height,
                            color: .red.opacity(0.9)
                        )
                        chartSegment(
                            count: skipped,
                            maximum: maximum,
                            height: proxy.size.height,
                            color: .orange.opacity(0.9)
                        )
                        chartSegment(
                            count: log.savedCount,
                            maximum: maximum,
                            height: proxy.size.height,
                            color: .green.opacity(0.9)
                        )
                    }
                    .clipShape(RoundedRectangle(cornerRadius: 3))
                }
            }
            .frame(height: 92)

            Text(log.status == "running" ? "进行中" : Self.formatChartTime(log.startedAt))
                .font(.system(size: 8, weight: .medium, design: .monospaced))
                .foregroundStyle(log.status == "running" ? Color.blue : Color.secondary)
                .lineLimit(1)
                .minimumScaleFactor(0.65)
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(
            "\(Self.formatLogTime(log.startedAt))，解析 \(log.listItemCount)，入库 \(log.savedCount)，跳过 \(skipped)，详情失败 \(log.detailFailedCount)"
        ))
    }

    private func chartSegment(
        count: Int,
        maximum: Int,
        height: CGFloat,
        color: Color
    ) -> some View {
        Rectangle()
            .fill(color)
            .frame(height: count > 0 ? height * CGFloat(count) / CGFloat(maximum) : 0)
    }

    // MARK: - 筛选与失败条目

    private var filterBar: some View {
        HStack(spacing: 6) {
            ForEach(LogFilter.allCases, id: \.self) { item in
                Button {
                    filter = item
                } label: {
                    Text("\(item.title) \(count(for: item))")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 9)
                        .padding(.vertical, 4)
                        .background(
                            filter == item ? Color.blue.opacity(0.28) : Color.white.opacity(0.06)
                        )
                        .foregroundStyle(filter == item ? Color.white : Color.secondary)
                        .clipShape(Capsule())
                }
                .buttonStyle(.plain)
            }
            Spacer()
        }
    }

    private func count(for item: LogFilter) -> Int {
        switch item {
        case .all: return logs.count
        case .ok: return logs.filter { $0.status == "ok" }.count
        case .running: return logs.filter { $0.status == "running" }.count
        case .error: return logs.filter { $0.status != "ok" && $0.status != "running" }.count
        }
    }

    /// 是否有正在执行的采集：有就按 2 秒轮询，采集中也能看到统计变化
    private var hasRunningWork: Bool {
        if mode == .overview {
            return overview?.sources.contains(where: { $0.runningRuns > 0 }) ?? false
        }
        return logs.contains(where: { $0.status == "running" })
    }

    private var autoRefreshKey: String {
        "\(mode.rawValue)-\(hasRunningWork)-\(range.rawValue)"
    }

    @ViewBuilder
    private var failureSection: some View {
        if !failures.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("失败条目 \(failures.count) 条")
                        .font(.caption.weight(.bold))
                        .foregroundStyle(Color.red.opacity(0.9))
                    Spacer()
                    Button {
                        confirmAbandonAll = true
                    } label: {
                        Text(abandoning ? "处理中..." : "全部放弃")
                            .font(.caption2.weight(.semibold))
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    .disabled(retrying || abandoning)
                    Button {
                        Task { await retryFailures() }
                    } label: {
                        Text(retrying ? "重试中..." : "只重试失败条目")
                            .font(.caption2.weight(.semibold))
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.mini)
                    .disabled(retrying || abandoning)
                }

                Text("一直失败就点「放弃」：移出失败队列并加入墓碑，采集和重试都不再处理。")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                ForEach(failures.prefix(8)) { item in
                    HStack(alignment: .top, spacing: 8) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.title.isEmpty ? item.externalId : item.title)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(.white.opacity(0.9))
                            Text("\(item.error) · 已尝试 \(item.attempts) 次")
                                .font(.caption2)
                                .foregroundStyle(Color.red.opacity(0.8))
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 4)
                        Button("放弃") {
                            pendingAbandon = item
                        }
                        .font(.caption2)
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                        .disabled(retrying || abandoning)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }

                if failures.count > 8 {
                    Text("还有 \(failures.count - 8) 条，未全部展示")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(12)
            .background(Color.red.opacity(0.12))
            .clipShape(RoundedRectangle(cornerRadius: 12))
            .overlay(
                RoundedRectangle(cornerRadius: 12)
                    .stroke(Color.red.opacity(0.3), lineWidth: 1)
            )
        }
    }

    // MARK: - 日志卡片

    private func statusLabel(_ status: String) -> String {
        if status == "ok" { return "成功" }
        return status == "running" ? "采集中" : "失败"
    }

    private func statusColor(_ status: String) -> Color {
        if status == "ok" { return .green }
        return status == "running" ? .blue : .red
    }

    private func logCard(_ log: CustomScrapeLog) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(statusLabel(log.status))
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(statusColor(log.status))
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(
                        statusColor(log.status).opacity(0.16)
                    )
                    .clipShape(Capsule())

                Text(Self.formatLogTime(log.startedAt))
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Spacer()

                Text(log.status == "running"
                    ? "进行中"
                    : "耗时 \(Self.formatDuration(log.startedAt, log.finishedAt))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            logStatsTable(log)

            if !log.message.isEmpty {
                Text(log.message)
                    .font(.caption)
                    .foregroundStyle(.white.opacity(0.72))
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, 9)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .leading) {
                        RoundedRectangle(cornerRadius: 1)
                            .fill(Color.blue.opacity(0.55))
                            .frame(width: 2)
                    }
            }

            if !log.logs.isEmpty {
                DisclosureGroup {
                    logDetail(log)
                        .padding(.top, 8)
                } label: {
                    Label("明细日志 \(log.logs.count) 行", systemImage: "list.bullet.rectangle")
                        .font(.caption2.weight(.semibold))
                }
                .tint(.blue)
            }
        }
        .padding(12)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    /// 两列指标、三行固定表格，0 也展示，避免不同日志之间位置跳动。
    private func logStatsTable(_ log: CustomScrapeLog) -> some View {
        Grid(horizontalSpacing: 8, verticalSpacing: 8) {
            GridRow {
                tableTitle("总解析")
                tableValue(log.listItemCount, .blue)
                tableTitle("入库")
                    .padding(.leading, 6)
                tableValue(log.savedCount, .green)
            }
            Divider()
                .gridCellColumns(4)
                .opacity(0.25)
            GridRow {
                tableTitle("已存在")
                tableValue(log.skippedCount, .orange)
                tableTitle("墓碑")
                    .padding(.leading, 6)
                tableValue(log.tombstoneSkipped, .orange.opacity(0.75))
            }
            Divider()
                .gridCellColumns(4)
                .opacity(0.25)
            GridRow {
                tableTitle("无磁力")
                tableValue(log.noMagnetSkipped, .yellow)
                tableTitle("详情失败")
                    .padding(.leading, 6)
                tableValue(log.detailFailedCount, .red)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(Color.black.opacity(0.14))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func tableTitle(_ title: String) -> some View {
        Text(title)
            .font(.caption2)
            .foregroundStyle(.secondary)
            .frame(width: 52, alignment: .leading)
    }

    private func tableValue(_ value: Int, _ color: Color) -> some View {
        Text("\(value)")
            .font(.system(size: 14, weight: .semibold, design: .monospaced))
            .foregroundStyle(color)
            .lineLimit(1)
            .minimumScaleFactor(0.7)
            .frame(minWidth: 34, alignment: .trailing)
    }

    /// 明细日志：按「第 X/Y 页」分组，每行带状态圆点与 [序号/总数] 徽标，等宽显示方便扫读。
    private func logDetail(_ log: CustomScrapeLog) -> some View {
        let lines = log.logs.map { Self.parseLogLine($0) }
        return VStack(alignment: .leading, spacing: 5) {
            ForEach(Array(lines.enumerated()), id: \.offset) { index, line in
                if let page = line.page, index == 0 || lines[index - 1].page != page {
                    Text("第 \(page)/\(line.totalPages ?? page) 页")
                        .font(.system(size: 10, weight: .bold, design: .rounded))
                        .foregroundStyle(.white.opacity(0.5))
                        .padding(.top, index == 0 ? 0 : 8)
                }
                logLineView(line)
            }
        }
        .padding(.leading, 2)
    }

    private func logLineView(_ line: ParsedLogLine) -> some View {
        let tone = Self.color(for: line.tone)
        return HStack(alignment: .top, spacing: 7) {
            Circle()
                .fill(tone)
                .frame(width: 5, height: 5)
                .padding(.top, 5)

            if let index = line.index, let total = line.total {
                Text("\(index)/\(total)")
                    .font(.system(size: 9.5, weight: .semibold, design: .monospaced))
                    .foregroundStyle(.white.opacity(0.55))
                    .padding(.horizontal, 4)
                    .padding(.vertical, 1.5)
                    .background(Color.white.opacity(0.07))
                    .clipShape(RoundedRectangle(cornerRadius: 4, style: .continuous))
            }

            Text(line.text)
                .font(.system(size: 11, design: .monospaced))
                .foregroundStyle(tone)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: - 明细行解析

    private enum LogTone {
        case ok, fail, skip, info
    }

    private struct ParsedLogLine {
        var page: Int?
        var totalPages: Int?
        var index: Int?
        var total: Int?
        var text: String
        var tone: LogTone
    }

    /// 后端每行形如「第 1/5 页 [3/24] 入库 EEE-005 ...」
    private static let logPrefixRegex = try? NSRegularExpression(
        pattern: #"^第\s*(\d+)/(\d+)\s*页\s*\[(\d+)/(\d+)\]\s*"#
    )

    private static func parseLogLine(_ raw: String) -> ParsedLogLine {
        var rest = raw
        var page: Int?
        var totalPages: Int?
        var index: Int?
        var total: Int?
        if let regex = logPrefixRegex {
            let range = NSRange(raw.startIndex..<raw.endIndex, in: raw)
            if let match = regex.firstMatch(in: raw, options: [], range: range),
               let matched = Range(match.range, in: raw) {
                func group(_ i: Int) -> Int? {
                    guard let r = Range(match.range(at: i), in: raw) else { return nil }
                    return Int(raw[r])
                }
                page = group(1)
                totalPages = group(2)
                index = group(3)
                total = group(4)
                rest = String(raw[matched.upperBound...])
            }
        }

        let tone: LogTone
        if rest.contains("失败") || rest.contains("错误") || rest.contains("异常") || rest.contains("超时") {
            tone = .fail
        } else if rest.contains("跳过") || rest.contains("已存在")
            || rest.contains("墓碑") || rest.contains("无磁力") {
            tone = .skip
        } else if rest.contains("入库") || rest.contains("成功") || rest.contains("完成") {
            tone = .ok
        } else {
            tone = .info
        }
        return ParsedLogLine(
            page: page,
            totalPages: totalPages,
            index: index,
            total: total,
            text: rest,
            tone: tone
        )
    }

    private static func color(for tone: LogTone) -> Color {
        switch tone {
        case .ok: return Color.green.opacity(0.85)
        case .fail: return Color.red.opacity(0.9)
        case .skip: return Color.orange.opacity(0.85)
        case .info: return Color.white.opacity(0.72)
        }
    }

    private func emptyState(icon: String, title: String, detail: String) -> some View {
        VStack(spacing: 10) {
            Image(systemName: icon)
                .font(.system(size: 34))
                .foregroundStyle(.secondary)
            Text(title)
                .font(.subheadline.weight(.semibold))
            Text(detail)
                .font(.caption)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 70)
        .padding(.horizontal, 32)
    }

    // MARK: - 数据

    private func bootstrap() async {
        if sources.isEmpty {
            if let loaded = try? await api.fetchSources(forceRefresh: true) {
                sources = loaded
            }
        }
        if selectedSource == nil {
            let preferred = initialSourceId.flatMap { id in
                customSources.contains(where: { $0.id == id }) ? id : nil
            }
            selectedSource = preferred ?? customSources.first?.id
        }
        await reload()
    }

    /// 概览的时间范围按设备本地时区换算，后端只负责按时间过滤与聚合。
    private func rangeBounds() -> (Date?, Date?) {
        let calendar = Calendar.current
        let now = Date()
        switch range {
        case .today:
            let start = calendar.startOfDay(for: now)
            return (start, calendar.date(byAdding: .day, value: 1, to: start))
        case .yesterday:
            let todayStart = calendar.startOfDay(for: now)
            let start = calendar.date(byAdding: .day, value: -1, to: todayStart)
            return (start, todayStart)
        case .week:
            let todayStart = calendar.startOfDay(for: now)
            let start = calendar.date(byAdding: .day, value: -6, to: todayStart)
            return (start, calendar.date(byAdding: .day, value: 1, to: todayStart))
        case .all:
            return (nil, nil)
        }
    }

    private func reload() async {
        switch mode {
        case .overview:
            await reloadOverview()
        case .detail:
            await reloadDetail()
        }
    }

    private func reloadOverview() async {
        loading = true
        errorMessage = nil
        let bounds = rangeBounds()
        do {
            overview = try await api.fetchScrapeLogOverview(since: bounds.0, until: bounds.1)
        } catch {
            overview = nil
            errorMessage = error.localizedDescription
        }
        loading = false
    }

    private func reloadDetail() async {
        guard let source = selectedSource else {
            logs = []
            failures = []
            return
        }
        loading = true
        errorMessage = nil
        do {
            logs = try await api.fetchScrapeLogs(sourceId: source)
            let failureResp = try await api.fetchScrapeFailures(sourceId: source)
            failures = failureResp.items
        } catch {
            logs = []
            failures = []
            errorMessage = error.localizedDescription
        }
        loading = false
    }

    private func retryFailures() async {
        guard let source = selectedSource else { return }
        retrying = true
        do {
            let res = try await api.retryScrapeFailures(sourceId: source)
            banner = res.attempted == 0
                ? "失败队列为空，无需重试"
                : "失败重试：成功 \(res.savedCount) 条" + (res.failedCount > 0 ? "，仍失败 \(res.failedCount) 条" : "")
        } catch {
            banner = error.localizedDescription
        }
        retrying = false
        await reload()
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            banner = nil
        }
    }

    private func abandonFailure(_ item: ScrapeFailure) async {
        abandoning = true
        do {
            try await api.abandonScrapeFailure(sourceId: item.sourceId, externalId: item.externalId)
            banner = "已放弃该失败条目，并加入墓碑"
        } catch {
            banner = error.localizedDescription
        }
        abandoning = false
        await reload()
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            banner = nil
        }
    }

    private func abandonAllFailures() async {
        guard let source = selectedSource else { return }
        abandoning = true
        do {
            let count = try await api.abandonAllScrapeFailures(sourceId: source)
            banner = "已放弃 \(count) 条失败条目，并加入墓碑"
        } catch {
            banner = error.localizedDescription
        }
        abandoning = false
        await reload()
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            banner = nil
        }
    }

    private func copyLogs() {
        if mode == .overview {
            guard let overview else {
                banner = "当前没有可复制的概览"
                return
            }
            let totals = overview.totals
            let head = "\(range.title)：\(totals.runCount) 次采集，解析 \(totals.listItemCount)，"
                + "入库 \(totals.savedCount)，失败 \(totals.failedRuns) 次 / 详情失败 \(totals.detailFailedCount) 条"
            let rows = overview.sources.map { item -> String in
                let skipped = item.skippedCount + item.tombstoneSkipped + item.noMagnetSkipped
                var line = "\(item.sourceName)：\(item.runCount) 次，解析 \(item.listItemCount)，"
                    + "入库 \(item.savedCount)，跳过 \(skipped)，失败 \(item.detailFailedCount)"
                if item.hasProblem {
                    line += "（\(item.problemReason)）"
                }
                return line
            }
            UIPasteboard.general.string = ([head] + rows).joined(separator: "\n")
            banner = "概览已复制到剪贴板"
            Task {
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                banner = nil
            }
            return
        }
        let text = visibleLogs
            .map { log in
                let head = "[\(Self.formatLogTime(log.startedAt))] "
                    + statusLabel(log.status)
                    + (log.status == "running"
                        ? " 进行中"
                        : " 耗时 \(Self.formatDuration(log.startedAt, log.finishedAt))")
                    + " 解析 \(log.listItemCount) 入库 \(log.savedCount) 跳过 \(log.skippedCount)"
                return ([head, log.message] + log.logs).filter { !$0.isEmpty }.joined(separator: "\n")
            }
            .joined(separator: "\n\n----------------\n\n")
        guard !text.isEmpty else {
            banner = "当前没有可复制的日志"
            return
        }
        UIPasteboard.general.string = text
        banner = "日志已复制到剪贴板"
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            banner = nil
        }
    }

    /// 后端存的是 UTC ISO 时间，这里按设备本地时区显示
    private static let isoFractional: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter
    }()

    private static let isoPlain: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter
    }()

    private static let localDisplay: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "MM-dd HH:mm"
        return formatter
    }()

    static func formatLogTime(_ iso: String) -> String {
        guard !iso.isEmpty else { return "-" }
        let date = isoFractional.date(from: iso) ?? isoPlain.date(from: iso)
        guard let date else {
            return String(iso.prefix(16)).replacingOccurrences(of: "T", with: " ")
        }
        return localDisplay.string(from: date)
    }

    static func formatChartTime(_ iso: String) -> String {
        let display = formatLogTime(iso)
        return display.count > 5 ? String(display.suffix(5)) : display
    }

    /// 采集耗时：用开始/结束时间算出来，不用额外存字段
    static func formatDuration(_ startedAt: String, _ finishedAt: String) -> String {
        guard let start = isoFractional.date(from: startedAt) ?? isoPlain.date(from: startedAt),
              let end = isoFractional.date(from: finishedAt) ?? isoPlain.date(from: finishedAt),
              end >= start else {
            return "-"
        }
        let seconds = Int(end.timeIntervalSince(start).rounded())
        if seconds < 60 { return "\(seconds) 秒" }
        return "\(seconds / 60) 分 \(seconds % 60) 秒"
    }
}

/// 环形占比图：入库 / 跳过 / 失败，中心显示总解析数。
private struct OverviewDonutChart: View {
    let segments: [(value: Int, color: Color)]
    let centerTitle: String
    let centerValue: String

    private var total: Int {
        max(segments.reduce(0) { $0 + $1.value }, 1)
    }

    var body: some View {
        ZStack {
            Circle()
                .stroke(Color.white.opacity(0.07), lineWidth: 16)
            ForEach(segments.indices, id: \.self) { index in
                if segments[index].value > 0 {
                    Circle()
                        .trim(from: startFraction(index), to: endFraction(index))
                        .stroke(
                            segments[index].color,
                            style: StrokeStyle(lineWidth: 16, lineCap: .butt)
                        )
                        .rotationEffect(.degrees(-90))
                }
            }
            VStack(spacing: 1) {
                Text(centerValue)
                    .font(.system(size: 21, weight: .bold, design: .monospaced))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                Text(centerTitle)
                    .font(.system(size: 10))
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 22)
        }
        .frame(width: 126, height: 126)
    }

    private func startFraction(_ index: Int) -> Double {
        let sum = segments.prefix(index).reduce(0) { $0 + $1.value }
        return Double(sum) / Double(total)
    }

    private func endFraction(_ index: Int) -> Double {
        Double(segments.prefix(index + 1).reduce(0) { $0 + $1.value }) / Double(total)
    }
}

/// 折线趋势图：跨规则最近几次采集的入库 / 跳过 / 失败，纯 SwiftUI 绘制。
private struct OverviewLineChart: View {
    let runs: [ScrapeOverviewRun]

    private var maximum: Int {
        let peak = runs.map { max($0.savedCount, max($0.skippedCount, $0.failedCount)) }.max() ?? 0
        return max(peak, 1)
    }

    var body: some View {
        GeometryReader { proxy in
            ZStack {
                ForEach(0..<4, id: \.self) { index in
                    Path { path in
                        let y = proxy.size.height * CGFloat(index) / 3
                        path.move(to: CGPoint(x: 0, y: y))
                        path.addLine(to: CGPoint(x: proxy.size.width, y: y))
                    }
                    .stroke(
                        Color.white.opacity(0.06),
                        style: StrokeStyle(lineWidth: 1, dash: [3, 4])
                    )
                }

                line(values: runs.map { $0.savedCount }, color: .green, size: proxy.size)
                line(values: runs.map { $0.skippedCount }, color: .orange, size: proxy.size)
                line(values: runs.map { $0.failedCount }, color: .red, size: proxy.size)
            }
        }
    }

    private func pointX(_ index: Int, count: Int, width: CGFloat) -> CGFloat {
        guard count > 1 else { return width / 2 }
        return width * CGFloat(index) / CGFloat(count - 1)
    }

    private func line(values: [Int], color: Color, size: CGSize) -> some View {
        let peak = CGFloat(max(maximum, 1))
        return ZStack {
            Path { path in
                for (index, value) in values.enumerated() {
                    let x = pointX(index, count: values.count, width: size.width)
                    let y = size.height - size.height * CGFloat(value) / peak
                    if index == 0 {
                        path.move(to: CGPoint(x: x, y: y))
                    } else {
                        path.addLine(to: CGPoint(x: x, y: y))
                    }
                }
            }
            .stroke(color, style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))

            ForEach(Array(values.enumerated()), id: \.offset) { index, value in
                Circle()
                    .fill(color)
                    .frame(width: 4, height: 4)
                    .position(
                        x: pointX(index, count: values.count, width: size.width),
                        y: size.height - size.height * CGFloat(value) / peak
                    )
            }
        }
    }
}
