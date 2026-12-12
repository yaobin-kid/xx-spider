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
        case all, ok, error

        var title: String {
            switch self {
            case .all: return "全部"
            case .ok: return "成功"
            case .error: return "失败"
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
        case .error: return logs.filter { $0.status != "ok" }
        }
    }

    var body: some View {
        NavigationStack {
            ZStack(alignment: .top) {
                Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

                ScrollView {
                    LazyVStack(spacing: 10) {
                        filterBar
                        failureSection

                        if let errorMessage {
                            emptyState(icon: "exclamationmark.triangle", title: "加载失败", detail: errorMessage)
                        } else if loading && logs.isEmpty {
                            ProgressView().padding(.top, 80)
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
            .task { await bootstrap() }
        }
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
        case .error: return logs.filter { $0.status != "ok" }.count
        }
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
                        Task { await retryFailures() }
                    } label: {
                        Text(retrying ? "重试中..." : "只重试失败条目")
                            .font(.caption2.weight(.semibold))
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.mini)
                    .disabled(retrying)
                }

                Text("修好站点或规则后只重试这些条目，不用整源重跑。")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                ForEach(failures.prefix(8)) { item in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.title.isEmpty ? item.externalId : item.title)
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(.white.opacity(0.9))
                        Text("\(item.error) · 已尝试 \(item.attempts) 次")
                            .font(.caption2)
                            .foregroundStyle(Color.red.opacity(0.8))
                            .fixedSize(horizontal: false, vertical: true)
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

    private func logCard(_ log: CustomScrapeLog) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(log.status == "ok" ? "成功" : "失败")
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(log.status == "ok" ? Color.green : Color.red)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(
                        (log.status == "ok" ? Color.green : Color.red).opacity(0.16)
                    )
                    .clipShape(Capsule())

                Text(Self.formatLogTime(log.startedAt))
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Spacer()

                Text("耗时 \(Self.formatDuration(log.startedAt, log.finishedAt))")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }

            FlowLayout(spacing: 6) {
                statChip("解析 \(log.listItemCount)")
                statChip("入库 \(log.savedCount)")
                statChip("已存在 \(log.skippedCount)")
                statChip("墓碑跳过 \(log.tombstoneSkipped)")
                if log.noMagnetSkipped > 0 {
                    statChip("无磁力 \(log.noMagnetSkipped)")
                }
                if log.detailFailedCount > 0 {
                    statChip("详情失败 \(log.detailFailedCount)")
                }
            }

            if !log.message.isEmpty {
                Text(log.message)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !log.logs.isEmpty {
                DisclosureGroup("明细日志（\(log.logs.count) 条）") {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(log.logs.enumerated()), id: \.offset) { _, line in
                            Text(line)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                    .padding(.top, 6)
                }
                .font(.caption2.weight(.semibold))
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

    private func statChip(_ text: String) -> some View {
        Text(text)
            .font(.caption2)
            .foregroundStyle(.white.opacity(0.85))
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(Color.blue.opacity(0.16))
            .clipShape(Capsule())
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
        if selectedSource != nil {
            await reload()
        }
    }

    private func reload() async {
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

    private func copyLogs() {
        let text = visibleLogs
            .map { log in
                let head = "[\(Self.formatLogTime(log.startedAt))] "
                    + (log.status == "ok" ? "成功" : "失败")
                    + " 耗时 \(Self.formatDuration(log.startedAt, log.finishedAt))"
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
