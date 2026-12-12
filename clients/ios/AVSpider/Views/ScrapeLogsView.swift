import SwiftUI

/// 采集日志：按采集源查看最近 10 次采集的统计（解析 / 入库 / 已存在跳过 / 墓碑跳过）。
struct ScrapeLogsView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    /// 打开时优先展示的采集源（通常是首页当前筛选的源）
    var initialSourceId: String? = nil

    @State private var sources: [SourceItem] = []
    @State private var selectedSource: String?
    @State private var logs: [CustomScrapeLog] = []
    @State private var loading = false
    @State private var errorMessage: String?

    private var customSources: [SourceItem] {
        sources.filter { $0.id.hasPrefix("custom_") }
    }

    private var currentSourceName: String {
        customSources.first(where: { $0.id == selectedSource })?.name ?? "选择采集源"
    }

    var body: some View {
        NavigationStack {
            ZStack(alignment: .top) {
                Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

                ScrollView {
                    if let errorMessage {
                        emptyState(icon: "exclamationmark.triangle", title: "加载失败", detail: errorMessage)
                    } else if loading && logs.isEmpty {
                        ProgressView().padding(.top, 120)
                    } else if logs.isEmpty {
                        emptyState(
                            icon: "doc.text.magnifyingglass",
                            title: "暂无采集日志",
                            detail: "在首页采集一次后，这里会记录解析条数、入库条数、跳过与墓碑跳过的统计。"
                        )
                    } else {
                        LazyVStack(spacing: 10) {
                            ForEach(logs) { log in
                                logCard(log)
                            }
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                    }
                }
                .refreshable { await reload() }
            }
            .navigationTitle("采集日志")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button("关闭") { dismiss() }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        if customSources.isEmpty {
                            Text("暂无自定义采集源")
                        } else {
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
        .padding(.top, 110)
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
            return
        }
        loading = true
        errorMessage = nil
        do {
            logs = try await api.fetchScrapeLogs(sourceId: source)
        } catch {
            logs = []
            errorMessage = error.localizedDescription
        }
        loading = false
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
}
