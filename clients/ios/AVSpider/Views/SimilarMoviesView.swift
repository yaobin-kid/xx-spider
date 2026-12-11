import SwiftUI
import UIKit

/// 相似影片板块：按番号把不同采集源上的同一部影片聚在一起。
/// 长按卡片进入选择模式（类似相册多选），此时点击卡片只切换选中，不进入详情。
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

    /// 普通模式：点卡片进详情、长按进入选择模式；
    /// 选择模式：点卡片只切换选中，像相册一样连续多选。
    @ViewBuilder
    private func card(_ movie: MovieSummary) -> some View {
        if selecting {
            Button {
                withAnimation(.easeInOut(duration: 0.15)) { toggle(movie.id) }
            } label: {
                cardBody(movie)
            }
            .buttonStyle(.plain)
        } else {
            NavigationLink(value: movie.id) {
                cardBody(movie)
            }
            .buttonStyle(.plain)
            .highPriorityGesture(
                LongPressGesture(minimumDuration: 0.35).onEnded { _ in
                    UIImpactFeedbackGenerator(style: .medium).impactOccurred()
                    withAnimation(.easeInOut(duration: 0.2)) {
                        selecting = true
                        selectedIds = [movie.id]
                    }
                }
            )
        }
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
        if selectedIds.contains(id) {
            selectedIds.remove(id)
        } else {
            selectedIds.insert(id)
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
