import SwiftUI
import UIKit

/// 相似影片板块：按番号把不同采集源上的同一部影片聚在一起。
/// 长按卡片进入选择模式（可长按后直接拖动连续圈选），选择模式下按住滑动即可快速多选。
struct SimilarMoviesView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    @State private var groups: [SimilarGroup] = []
    @State private var sourceNames: [String: String] = [:]
    @State private var loading = false
    @State private var selecting = false
    @State private var selectedIds: Set<Int> = []
    @State private var confirmDelete = false
    @State private var deleting = false
    @State private var toastMessage: String?
    @State private var path: [Int] = []
    /// 卡片在内容坐标系里的位置，用于“滑动选择”判断手指落在哪张卡片上
    @State private var cardFrames: [Int: CGRect] = [:]
    /// 本次拖动是选中(true)还是取消选中(false)，nil 表示还没开始拖
    @State private var dragSelectMode: Bool?
    /// 长按进入选择模式后，手指抬起还会被识别成一次点击，用时间窗口把它挡掉
    @State private var suppressTapUntil: Date = .distantPast

    private let cardSpace = "similarBoard"

    private let columns = [
        GridItem(.flexible(), spacing: 10),
        GridItem(.flexible(), spacing: 10),
        GridItem(.flexible(), spacing: 10)
    ]

    var body: some View {
        NavigationStack(path: $path) {
            content
        }
    }

    private var content: some View {
        ZStack(alignment: .bottom) {
            Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

            ScrollView {
                if groups.isEmpty {
                    emptyState
                } else {
                    VStack(spacing: 16) {
                        ForEach(groups) { group in
                            groupSection(group)
                        }
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .padding(.bottom, selecting ? 76 : 0)
                    .coordinateSpace(name: cardSpace)
                    .onPreferenceChange(CardFrameKey.self) { cardFrames = $0 }
                    .simultaneousGesture(dragSelectGesture)
                }
            }
            .refreshable { await reload(forceRefresh: true) }

            if selecting {
                selectionBar
            }
        }
        .navigationTitle(selecting ? "已选择 \(selectedIds.count) 项" : "相似影片")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                if selecting {
                    Button("取消") { exitSelection() }
                        .font(.footnote.weight(.semibold))
                } else {
                    Button("关闭") { dismiss() }
                        .font(.footnote.weight(.semibold))
                }
            }
            ToolbarItem(placement: .topBarTrailing) {
                if selecting {
                    Button(allSelected ? "取消全选" : "全选") { toggleSelectAll() }
                        .font(.footnote.weight(.semibold))
                        .disabled(allMovieIds.isEmpty)
                }
            }
        }
        .navigationDestination(for: Int.self) { movieId in
            MovieDetailView(
                movieId: movieId,
                onUpdated: {
                    Task { await reload(forceRefresh: true) }
                },
                onOpenSimilar: { nextId in
                    // 替换当前详情页，避免连续点相似影片时越叠越深
                    guard !path.isEmpty else { return }
                    path = Array(path.dropLast()) + [nextId]
                }
            )
        }
        .overlay(alignment: .top) {
            if let toastMessage {
                Text(toastMessage)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color.blue.opacity(0.95))
                    .clipShape(Capsule())
                    .shadow(radius: 8)
                    .padding(.top, 8)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .task { await reload() }
        .confirmationDialog(
            "删除选中的 \(selectedIds.count) 部影片？",
            isPresented: $confirmDelete,
            titleVisibility: .visible
        ) {
            Button("删除", role: .destructive) {
                Task { await deleteSelected() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("删除后这些记录会被移除，并标记为已删除，避免再次采集入库。")
        }
    }

    // MARK: - 分组

    private func groupSection(_ group: SimilarGroup) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Text(group.code.isEmpty ? group.key : group.code)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(.white)
                Text("\(group.items.count) 个来源")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(Color.white.opacity(0.08))
                    .clipShape(Capsule())
                Spacer()
            }

            LazyVGrid(columns: columns, alignment: .leading, spacing: 12) {
                ForEach(group.items) { movie in
                    card(movie)
                }
            }
        }
        .padding(12)
        .background(Color.white.opacity(0.04))
        .clipShape(RoundedRectangle(cornerRadius: 14))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(Color.white.opacity(0.07), lineWidth: 1)
        )
    }

    /// 点击：普通模式进详情（push 到板块的导航栈），选择模式切换选中。
    /// 长按用 simultaneousGesture，不抢点击识别；再用时间窗口挡掉长按抬起时的那一次点击，
    /// 这样既不会“长按后误进详情”，也不会“点击进不了详情”。
    private func card(_ movie: MovieSummary) -> some View {
        cardBody(movie)
            .contentShape(Rectangle())
            .onTapGesture {
                guard Date() >= suppressTapUntil else { return }
                if selecting {
                    toggle(movie.id)
                } else {
                    path.append(movie.id)
                }
            }
            .simultaneousGesture(longPressSelectGesture(movie))
    }

    private func cardBody(_ movie: MovieSummary) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.white.opacity(0.06))
                .frame(maxWidth: .infinity)
                .frame(height: 128)
                .overlay {
                    SimilarCoverThumb(movieId: movie.id)
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(alignment: .topLeading) {
                    if selecting {
                        Image(systemName: selectedIds.contains(movie.id) ? "checkmark.circle.fill" : "circle")
                            .font(.system(size: 20, weight: .bold))
                            .foregroundStyle(selectedIds.contains(movie.id) ? Color.blue : Color.white)
                            .background(Circle().fill(Color.black.opacity(0.5)))
                            .padding(7)
                            .transition(.scale.combined(with: .opacity))
                    }
                }

            Text(movie.code.isEmpty ? movie.title : movie.code)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.white)
                .lineLimit(1)

            // 数据源信息，便于区分同一部片子来自哪个平台
            HStack(spacing: 3) {
                Image(systemName: "externaldrive")
                    .font(.system(size: 9))
                Text(sourceName(movie.sourceId))
                    .lineLimit(1)
            }
            .font(.caption2)
            .foregroundStyle(.secondary)
        }
        .padding(6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 10))
        .overlay(
            RoundedRectangle(cornerRadius: 10)
                .stroke(
                    selectedIds.contains(movie.id)
                        ? Color.blue.opacity(0.9)
                        : Color.white.opacity(0.06),
                    lineWidth: selectedIds.contains(movie.id) ? 2 : 1
                )
        )
        .background(
            GeometryReader { proxy in
                Color.clear.preference(
                    key: CardFrameKey.self,
                    value: [movie.id: proxy.frame(in: .named(cardSpace))]
                )
            }
        )
    }

    // MARK: - 滑动选择

    /// 长按卡片进入选择模式，不松手继续拖动即可一路圈选。
    private func longPressSelectGesture(_ movie: MovieSummary) -> some Gesture {
        LongPressGesture(minimumDuration: 0.3)
            .sequenced(
                before: DragGesture(minimumDistance: 0, coordinateSpace: .named(cardSpace))
            )
            .onChanged { value in
                guard case .second(true, let drag?) = value else { return }
                // 长按已生效，紧随其后的抬起事件不要再当成点击
                suppressTapUntil = Date().addingTimeInterval(0.5)
                if !selecting {
                    UIImpactFeedbackGenerator(style: .medium).impactOccurred()
                    withAnimation(.easeInOut(duration: 0.2)) {
                        selecting = true
                        selectedIds = [movie.id]
                    }
                    // 从长按的这张卡片开始，往后划过都是“选中”
                    dragSelectMode = true
                    return
                }
                applyDrag(at: drag.location)
            }
            .onEnded { _ in dragSelectMode = nil }
    }

    /// 选择模式下按住滑动：划过即选中（从已选卡片起滑则划过去是取消选中）
    private var dragSelectGesture: some Gesture {
        DragGesture(minimumDistance: 8, coordinateSpace: .named(cardSpace))
            .onChanged { value in
                guard selecting else { return }
                applyDrag(at: value.location)
            }
            .onEnded { _ in dragSelectMode = nil }
    }

    private func movieId(at point: CGPoint) -> Int? {
        cardFrames.first(where: { $0.value.contains(point) })?.key
    }

    private func applyDrag(at point: CGPoint) {
        guard let id = movieId(at: point) else { return }
        if dragSelectMode == nil {
            // 第一张卡片决定本次是“选中”还是“取消选中”，与相册一致
            dragSelectMode = !selectedIds.contains(id)
        }
        guard let mode = dragSelectMode else { return }
        if mode, !selectedIds.contains(id) {
            UISelectionFeedbackGenerator().selectionChanged()
            withAnimation(.easeInOut(duration: 0.12)) { selectedIds.insert(id) }
        } else if !mode, selectedIds.contains(id) {
            UISelectionFeedbackGenerator().selectionChanged()
            withAnimation(.easeInOut(duration: 0.12)) { selectedIds.remove(id) }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 10) {
            if loading {
                ProgressView()
            } else {
                Image(systemName: "square.on.square")
                    .font(.system(size: 34))
                    .foregroundStyle(.secondary)
                Text("暂无相似影片")
                    .font(.subheadline.weight(.semibold))
                Text("当同一番号被多个采集源采集到时，会自动聚合到这里。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 120)
        .padding(.horizontal, 32)
    }

    // MARK: - 选择与删除

    private var selectionBar: some View {
        HStack(spacing: 14) {
            Text("已选 \(selectedIds.count) 部")
                .font(.footnote.weight(.semibold))
            Spacer()
            Button(role: .destructive) {
                confirmDelete = true
            } label: {
                Text(deleting ? "删除中…" : "删除")
                    .font(.footnote.weight(.bold))
                    .foregroundStyle(deleting ? Color.secondary : Color.red)
            }
            .buttonStyle(.plain)
            .disabled(deleting || selectedIds.isEmpty)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .padding(.bottom, 6)
        .background(.ultraThinMaterial)
    }

    private func exitSelection() {
        withAnimation(.easeInOut(duration: 0.2)) {
            selecting = false
            selectedIds.removeAll()
        }
    }

    private var allMovieIds: [Int] {
        groups.flatMap { $0.items.map(\.id) }
    }

    private var allSelected: Bool {
        let ids = allMovieIds
        return !ids.isEmpty && selectedIds.count == ids.count
    }

    private func toggle(_ id: Int) {
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        withAnimation(.easeInOut(duration: 0.15)) {
            if selectedIds.contains(id) {
                selectedIds.remove(id)
            } else {
                selectedIds.insert(id)
            }
        }
    }

    private func toggleSelectAll() {
        if allSelected {
            selectedIds.removeAll()
        } else {
            selectedIds = Set(allMovieIds)
        }
    }

    private func deleteSelected() async {
        let ids = Array(selectedIds)
        guard !ids.isEmpty else { return }
        deleting = true
        var failed = 0
        for id in ids {
            do {
                try await api.deleteMovie(id: id)
            } catch {
                failed += 1
            }
        }
        deleting = false
        exitSelection()
        await reload(forceRefresh: true)
        if failed == 0 {
            showToast("已删除 \(ids.count) 部影片")
        } else {
            showToast("已删除 \(ids.count - failed) 部，\(failed) 部失败")
        }
    }

    // MARK: - 数据

    private func sourceName(_ sourceId: String) -> String {
        sourceNames[sourceId] ?? sourceId
    }

    private func reload(forceRefresh: Bool = false) async {
        loading = true
        cardFrames = [:]
        do {
            async let groupsTask = api.fetchSimilarGroups(forceRefresh: forceRefresh)
            async let sourcesTask = api.fetchSources(forceRefresh: forceRefresh)
            let fetchedGroups = try await groupsTask
            let fetchedSources = try await sourcesTask
            groups = fetchedGroups
            sourceNames = Dictionary(
                uniqueKeysWithValues: fetchedSources.map { ($0.id, $0.name) }
            )
        } catch {
            showToast("加载失败：\(error.localizedDescription)")
        }
        loading = false
    }

    private func showToast(_ message: String) {
        withAnimation(.easeOut(duration: 0.2)) { toastMessage = message }
        Task {
            try? await Task.sleep(nanoseconds: 2_400_000_000)
            await MainActor.run {
                withAnimation(.easeIn(duration: 0.2)) { toastMessage = nil }
            }
        }
    }
}

/// 记录每张卡片在内容坐标系中的位置，滑动选择时据此判断手指下的影片。
private struct CardFrameKey: PreferenceKey {
    static var defaultValue: [Int: CGRect] = [:]

    static func reduce(value: inout [Int: CGRect], nextValue: () -> [Int: CGRect]) {
        value.merge(nextValue()) { _, new in new }
    }
}

/// 相似影片卡片封面，固定尺寸由外层容器控制，只负责加载与缓存。
private struct SimilarCoverThumb: View {
    @EnvironmentObject var api: APIClient

    let movieId: Int

    @State private var image: UIImage?

    var body: some View {
        Group {
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFill()
            } else {
                Image(systemName: "photo")
                    .font(.title3)
                    .foregroundStyle(.secondary)
            }
        }
        .task(id: movieId) {
            if let cached = CoverImageCache.shared.image(for: movieId) {
                image = cached
                return
            }
            image = try? await api.fetchCoverImage(movieId: movieId)
        }
    }
}
