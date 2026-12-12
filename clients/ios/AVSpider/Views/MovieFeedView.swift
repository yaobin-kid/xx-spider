import SwiftUI
import UIKit

struct AuthCoverView: View {
    @EnvironmentObject var api: APIClient
    let movieId: Int
    @State private var image: UIImage?

    var body: some View {
        GeometryReader { geo in
            ZStack {
                Color(white: 0.12)
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                        .frame(width: geo.size.width, height: geo.size.height)
                        .clipped()
                } else {
                    Image(systemName: "film")
                        .font(.title2)
                        .foregroundStyle(.white.opacity(0.25))
                }
            }
        }
        .task(id: movieId) {
            if let cached = CoverImageCache.shared.image(for: movieId) {
                image = cached
                return
            }
            if let fetched = try? await api.fetchCoverImage(movieId: movieId) {
                image = fetched
            }
        }
    }
}

struct StatusBadge: View {
    let status: String

    private var color: Color {
        switch status {
        case "queued": return .blue
        case "downloading": return .purple
        case "completed": return .green
        case "duplicate": return .orange
        case "failed": return .red
        default: return .gray
        }
    }

    var body: some View {
        if status != "not_downloaded" {
            Text(statusDisplayName(status))
                .font(.system(size: 10, weight: .semibold))
                .padding(.horizontal, 7)
                .padding(.vertical, 3)
                .background(color.opacity(0.92))
                .foregroundStyle(.white)
                .clipShape(Capsule())
        }
    }
}

struct MagnetPickerSheet: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    let movie: MovieSummary
    let onPicked: (DownloadTask) -> Void

    @State private var detail: MovieDetail?
    @State private var pushingId: Int?
    @State private var errorMsg: String?

    var body: some View {
        NavigationStack {
            Group {
                if let detail {
                    List {
                        Section {
                            ForEach(detail.magnets) { magnet in
                                VStack(alignment: .leading, spacing: 8) {
                                    HStack(spacing: 6) {
                                        if magnet.isRecommended {
                                            Label("一键默认最优", systemImage: "star.fill")
                                                .font(.caption2.bold())
                                                .padding(.horizontal, 8)
                                                .padding(.vertical, 3)
                                                .background(Color.orange.opacity(0.2))
                                                .foregroundStyle(.orange)
                                                .clipShape(Capsule())
                                        }
                                        if magnet.pushedCount > 0 {
                                            Label("已推送 \(magnet.pushedCount) 次", systemImage: "checkmark.circle.fill")
                                                .font(.caption2.bold())
                                                .padding(.horizontal, 8)
                                                .padding(.vertical, 3)
                                                .background(Color.green.opacity(0.2))
                                                .foregroundStyle(.green)
                                                .clipShape(Capsule())
                                        }
                                        Spacer()
                                        if !magnet.sizeText.isEmpty {
                                            Text(magnet.sizeText)
                                                .font(.caption.monospacedDigit().weight(.semibold))
                                                .foregroundStyle(.blue)
                                        }
                                    }

                                    Text(magnet.fileName.isEmpty ? magnet.infoHash : magnet.fileName)
                                        .font(.subheadline.weight(.medium))
                                        .lineLimit(2)

                                    HStack(spacing: 10) {
                                        Button {
                                            UIPasteboard.general.string = magnet.magnetUri
                                            UIImpactFeedbackGenerator(style: .light).impactOccurred()
                                        } label: {
                                            Label("复制磁力", systemImage: "doc.on.doc")
                                                .font(.caption)
                                        }
                                        .buttonStyle(.bordered)

                                        Spacer()

                                        Button {
                                            Task { await push(magnetId: magnet.id) }
                                        } label: {
                                            if pushingId == magnet.id {
                                                ProgressView().controlSize(.small)
                                            } else {
                                                Label("推送此链", systemImage: "arrow.down.circle.fill")
                                                    .font(.caption.weight(.semibold))
                                            }
                                        }
                                        .buttonStyle(.borderedProminent)
                                        .disabled(pushingId != nil)
                                    }
                                }
                                .padding(.vertical, 4)
                            }
                        } header: {
                            Text("请选择要推送到下载器的磁力链接（共 \(detail.magnets.count) 条）")
                        }
                    }
                } else if let errorMsg {
                    VStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle")
                            .font(.largeTitle)
                            .foregroundStyle(.orange)
                        Text("加载失败")
                            .font(.headline)
                        Text(errorMsg)
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .padding()
                } else {
                    ProgressView("正在读取磁力列表...")
                }
            }
            .navigationTitle(movie.code.isEmpty ? "选择磁力链接" : movie.code)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("完成") { dismiss() }
                }
            }
            .task {
                do {
                    detail = try await api.fetchMovieDetail(id: movie.id, markViewed: false)
                } catch {
                    errorMsg = error.localizedDescription
                }
            }
        }
    }

    private func push(magnetId: Int) async {
        pushingId = magnetId
        do {
            let task = try await api.pushDownload(movieId: movie.id, magnetId: magnetId)
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            onPicked(task)
            dismiss()
        } catch {
            errorMsg = error.localizedDescription
        }
        pushingId = nil
    }
}

struct MovieCardView: View {
    let movie: MovieSummary
    let isPushing: Bool
    let onOpen: () -> Void
    let onQuickDownload: () -> Void
    let onPickMagnet: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ZStack {
                AuthCoverView(movieId: movie.id)
                    .aspectRatio(0.72, contentMode: .fit)

                LinearGradient(
                    colors: [.clear, .black.opacity(0.72)],
                    startPoint: .center,
                    endPoint: .bottom
                )

                VStack {
                    HStack {
                        if movie.isNew == true {
                            Text("NEW")
                                .font(.system(size: 10, weight: .heavy))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Color.pink.opacity(0.92))
                                .foregroundStyle(.white)
                                .clipShape(Capsule())
                        }
                        if movie.isViewed {
                            Text("已看")
                                .font(.system(size: 10, weight: .semibold))
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(.ultraThinMaterial)
                                .foregroundStyle(.green)
                                .clipShape(Capsule())
                        }
                        Spacer()
                        StatusBadge(status: movie.downloadStatus)
                    }
                    Spacer()
                    HStack {
                        if movie.ratingScore > 0 {
                            HStack(spacing: 3) {
                                Image(systemName: "star.fill")
                                    .font(.system(size: 9))
                                    .foregroundStyle(.yellow)
                                Text(String(format: "%.2f", movie.ratingScore))
                                    .font(.system(size: 11, weight: .bold).monospacedDigit())
                                    .foregroundStyle(.white)
                            }
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(.black.opacity(0.65))
                            .clipShape(Capsule())
                        }
                        Spacer()
                        if movie.hasMagnet {
                            HStack(spacing: 3) {
                                Image(systemName: "link")
                                    .font(.system(size: 9))
                                Text("\(movie.magnetCount)")
                                    .font(.system(size: 10, weight: .bold))
                            }
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.green.opacity(0.85))
                            .foregroundStyle(.white)
                            .clipShape(Capsule())
                        }
                    }
                }
                .padding(8)
            }
            .clipped()
            .contentShape(Rectangle())
            .onTapGesture { onOpen() }

            VStack(alignment: .leading, spacing: 6) {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 6) {
                        Text(movie.code.isEmpty ? movie.externalId : movie.code)
                            .font(.system(size: 11, weight: .bold, design: .monospaced))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 2)
                            .background(Color.blue.opacity(0.18))
                            .foregroundStyle(.blue)
                            .cornerRadius(5)
                            .lineLimit(1)

                        Spacer(minLength: 0)

                        if !movie.hasMagnet {
                            Text("无磁力")
                                .font(.system(size: 10))
                                .foregroundStyle(.secondary)
                        }
                    }

                    Text(movie.title)
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(.primary)
                        .lineLimit(2)
                        .frame(height: 36, alignment: .topLeading)

                    HStack(spacing: 4) {
                        Image(systemName: "person.fill")
                            .font(.system(size: 10))
                            .foregroundStyle(.secondary)
                        Text(movie.actors.isEmpty ? "未知演员" : movie.actors.joined(separator: " / "))
                            .font(.system(size: 11))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    }
                }
                .contentShape(Rectangle())
                .onTapGesture { onOpen() }

                HStack(spacing: 6) {
                    Button(action: onQuickDownload) {
                        HStack(spacing: 4) {
                            if isPushing {
                                ProgressView().controlSize(.small).tint(.white)
                            } else {
                                Image(systemName: "arrow.down.circle.fill")
                                    .font(.system(size: 12))
                            }
                            Text(movie.magnetCount > 1 ? "一键最优" : "一键下载")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 7)
                        .background(movie.hasMagnet ? Color.blue : Color.gray.opacity(0.3))
                        .foregroundStyle(.white)
                        .cornerRadius(8)
                    }
                    .buttonStyle(.plain)
                    .disabled(!movie.hasMagnet || isPushing)

                    if movie.magnetCount > 1 {
                        Button(action: onPickMagnet) {
                            Text("选链")
                                .font(.system(size: 11, weight: .semibold))
                                .padding(.horizontal, 9)
                                .padding(.vertical, 7)
                                .background(Color.white.opacity(0.1))
                                .foregroundStyle(.white)
                                .cornerRadius(8)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(.top, 2)
            }
            .padding(10)
        }
        .background(Color(white: 0.11))
        .overlay(
            RoundedRectangle(cornerRadius: 14)
                .stroke(Color.white.opacity(0.08), lineWidth: 1)
        )
        .cornerRadius(14)
    }
}

struct MovieFeedView: View {
    @EnvironmentObject var api: APIClient

    @State private var sources: [SourceItem] = []
    @State private var selectedSource: String?
    @State private var viewedFilter = "all"
    @State private var queuedFilter = "all"
    @State private var keyword = ""
    @State private var movies: [MovieSummary] = []
    @State private var totalMovies = 0
    @State private var currentPage = 1
    @State private var loading = false
    @State private var scraping = false
    @State private var pushingMovieId: Int?
    @State private var pickerMovie: MovieSummary?
    @State private var toastMessage: String?
    @State private var detailPath: [Int] = []
    @State private var didInitialLoad = false
    @State private var showSimilarBoard = false
    @State private var showScrapeLogs = false
    @State private var showSettings = false
    /// 采集进度：采集接口是阻塞调用，靠轮询快照显示“跑到第几页”
    @State private var scrapeProgress: ScrapeProgress?
    /// 自动加载更多失败后置 true，暂停自动触发，避免反复弹错误
    @State private var loadMoreFailed = false

    private let columns = [
        GridItem(.flexible(), spacing: 12),
        GridItem(.flexible(), spacing: 12)
    ]

    var body: some View {
        NavigationStack(path: $detailPath) {
            ZStack(alignment: .top) {
                Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

                VStack(spacing: 0) {
                    if scraping, let scrapeProgress {
                        scrapeProgressBanner(scrapeProgress)
                    }
                    ScrollView {
                        // 筛选栏跟随内容滚动：在顶部时可见，往下滑自然移出屏幕，不占固定区域
                        filterBar

                        if movies.isEmpty && !loading {
                            VStack(spacing: 12) {
                                Image(systemName: "film.stack")
                                    .font(.system(size: 40))
                                    .foregroundStyle(.secondary)
                                Text("暂无匹配影片")
                                    .font(.headline)
                                Button("立即从插件采集最新数据") {
                                    Task { await triggerScrape() }
                                }
                                .buttonStyle(.borderedProminent)
                            }
                            .padding(.top, 80)
                        } else {
                            LazyVGrid(columns: columns, spacing: 12) {
                                ForEach(movies) { movie in
                                    MovieCardView(
                                        movie: movie,
                                        isPushing: pushingMovieId == movie.id,
                                        onOpen: { detailPath.append(movie.id) },
                                        onQuickDownload: {
                                            Task { await quickDownload(movieId: movie.id) }
                                        },
                                        onPickMagnet: {
                                            pickerMovie = movie
                                        }
                                    )
                                }
                            }
                            .padding(.horizontal, 12)
                            .padding(.top, 4)
                            .padding(.bottom, 24)

                            if movies.count < totalMovies {
                                // 滑到列表末尾自动加载下一页；这个 onAppear 就是“已到底”的信号，
                                // 下面的按钮只作为加载失败时的手动兜底。
                                Group {
                                    if loading {
                                        HStack(spacing: 6) {
                                            ProgressView().controlSize(.small)
                                            Text("正在加载更多…")
                                                .font(.caption)
                                                .foregroundStyle(.secondary)
                                        }
                                    } else {
                                        Button {
                                            Task { await loadMore() }
                                        } label: {
                                            Text("加载更多 (\(movies.count)/\(totalMovies))")
                                                .font(.caption.weight(.medium))
                                                .foregroundStyle(.secondary)
                                        }
                                        .buttonStyle(.plain)
                                    }
                                }
                                .frame(maxWidth: .infinity)
                                .padding(.vertical, 16)
                                .padding(.bottom, 24)
                                .onAppear {
                                    // 加载失败后不再自动重试，避免一直弹错误；点按钮可手动重试
                                    if !loadMoreFailed {
                                        Task { await loadMore() }
                                    }
                                }
                            }
                        }
                    }
                    .refreshable { await reload(forceRefresh: true) }
                }

                if let toastMessage {
                    Text(toastMessage)
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 16)
                        .padding(.vertical, 10)
                        .background(Color.blue.opacity(0.95))
                        .clipShape(Capsule())
                        .shadow(radius: 8)
                        .padding(.top, 8)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .navigationTitle("AVSpider (\(totalMovies))")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $keyword, prompt: "搜索片名 / 番号 / 演员 / 标签")
            .onSubmit(of: .search) { Task { await reload() } }
            .onChange(of: selectedSource) { _ in Task { await reload() } }
            .onChange(of: viewedFilter) { _ in Task { await reload() } }
            .onChange(of: queuedFilter) { _ in Task { await reload() } }
            .toolbar {
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button {
                        showScrapeLogs = true
                    } label: {
                        Image(systemName: "doc.text.magnifyingglass")
                    }

                    Button {
                        Task { await triggerScrape() }
                    } label: {
                        if scraping {
                            ProgressView().controlSize(.small)
                        } else {
                            Image(systemName: "arrow.clockwise.icloud")
                        }
                    }
                    .disabled(scraping)

                    NavigationLink(destination: DownloadHistoryView()) {
                        Image(systemName: "clock.arrow.circlepath")
                    }

                    Button {
                        showSettings = true
                    } label: {
                        Image(systemName: "gearshape")
                    }
                }
            }
            .navigationDestination(for: Int.self) { movieId in
                MovieDetailView(
                    movieId: movieId,
                    onUpdated: {
                        // 详情页会异步标记“已看”，返回列表时只刷新已加载的页，不要重置分页
                        Task { await refreshLoadedPages() }
                    }
                )
            }
            .sheet(item: $pickerMovie) { movie in
                MagnetPickerSheet(movie: movie) { task in
                    showToast("\(statusDisplayName(task.status)): \(task.message)")
                    Task { await reload(forceRefresh: true) }
                }
                .environmentObject(api)
            }
            .sheet(isPresented: $showSimilarBoard) {
                SimilarMoviesView()
                    .environmentObject(api)
            }
            .sheet(isPresented: $showScrapeLogs) {
                ScrapeLogsView(initialSourceId: selectedSource)
                    .environmentObject(api)
            }
            .sheet(isPresented: $showSettings) {
                SettingsView()
                    .environmentObject(api)
            }
            .task {
                // 从详情页返回时 .task 可能重新执行，这里保证只在首次进入时加载，
                // 否则会把 currentPage 重置为 1、列表退回第一页
                guard !didInitialLoad else { return }
                didInitialLoad = true
                await reload()
            }
        }
    }

    /// 采集中的实时进度条：第几页 / 已处理几条 / 入库与失败数
    private func scrapeProgressBanner(_ progress: ScrapeProgress) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack {
                Text(progress.message.isEmpty ? "正在采集…" : progress.message)
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(.white)
                    .lineLimit(1)
                Spacer()
                if progress.totalPages > 0 {
                    Text("第 \(max(1, progress.page))/\(progress.totalPages) 页")
                        .font(.caption2)
                        .foregroundStyle(.white.opacity(0.75))
                }
            }
            ProgressView(
                value: progress.totalItems > 0
                    ? min(1, Double(progress.processed) / Double(progress.totalItems))
                    : 0
            )
            .tint(.white)
            Text(
                "入库 \(progress.savedCount) 条 · 失败 \(progress.failedCount) 条"
                    + (progress.currentTitle.isEmpty ? "" : " · 当前：\(progress.currentTitle)")
            )
            .font(.caption2)
            .foregroundStyle(.white.opacity(0.75))
            .lineLimit(1)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.blue.opacity(0.35))
    }

    /// 首页筛选栏，作为滚动内容的第一块，随页面滚动自然隐藏。
    private var filterBar: some View {        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 8) {
                Text("筛选")
                    .font(.caption2.bold())
                    .foregroundStyle(.secondary)
                if hasActiveFilter {
                    Button("重置") { resetFilters() }
                        .font(.caption2.weight(.semibold))
                        .buttonStyle(.plain)
                        .foregroundStyle(Color.accentColor)
                }
                Spacer()

                // 相似影片板块：按番号聚合多个采集源的同一部影片
                Button {
                    showSimilarBoard = true
                } label: {
                    HStack(spacing: 3) {
                        Image(systemName: "square.on.square")
                        Text("相似影片")
                    }
                    .font(.caption2.weight(.semibold))
                    .foregroundStyle(Color.accentColor)
                }
                .buttonStyle(.plain)
            }

            filterRow("观看") {
                filterChip(title: "全部", active: viewedFilter == "all") {
                    viewedFilter = "all"
                }
                filterChip(title: "未看", active: viewedFilter == "unviewed") {
                    viewedFilter = "unviewed"
                }
                filterChip(title: "已看", active: viewedFilter == "viewed") {
                    viewedFilter = "viewed"
                }
            }

            filterRow("队列") {
                filterChip(title: "全部", active: queuedFilter == "all") {
                    queuedFilter = "all"
                }
                filterChip(title: "已入队", active: queuedFilter == "yes") {
                    queuedFilter = "yes"
                }
                filterChip(title: "未入队", active: queuedFilter == "no") {
                    queuedFilter = "no"
                }
            }

            filterRow("来源") {
                filterChip(title: "全部", active: selectedSource == nil) {
                    selectedSource = nil
                }
                ForEach(sources) { src in
                    filterChip(title: src.name, active: selectedSource == src.id) {
                        selectedSource = src.id
                    }
                }
            }
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(Color(red: 0.06, green: 0.07, blue: 0.1))
        .overlay(alignment: .bottom) {
            Rectangle()
                .fill(Color.white.opacity(0.06))
                .frame(height: 1)
        }
    }

    private var hasActiveFilter: Bool {
        viewedFilter != "all" || queuedFilter != "all" || selectedSource != nil
    }

    private func resetFilters() {
        viewedFilter = "all"
        queuedFilter = "all"
        selectedSource = nil
    }

    /// 每一类筛选一行：左侧固定标签 + 右侧可横向滑动的选项
    private func filterRow<Content: View>(
        _ title: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        HStack(alignment: .center, spacing: 8) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .frame(width: 26, alignment: .leading)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    content()
                }
                .padding(.trailing, 4)
            }
        }
    }

    private func filterChip(title: String, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.caption.weight(.semibold))
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(active ? Color.blue : Color.white.opacity(0.06))
                .foregroundStyle(active ? .white : .secondary)
                .clipShape(Capsule())
                .overlay(
                    Capsule()
                        .stroke(active ? Color.blue : Color.white.opacity(0.14), lineWidth: 1)
                )
        }
        .buttonStyle(.plain)
    }

    private func showToast(_ msg: String) {
        withAnimation { toastMessage = msg }
        Task {
            try? await Task.sleep(nanoseconds: 2_800_000_000)
            withAnimation {
                if toastMessage == msg { toastMessage = nil }
            }
        }
    }

    private func reload(forceRefresh: Bool = false) async {
        loading = true
        defer { loading = false }
        do {
            if sources.isEmpty {
                sources = try await api.fetchSources(forceRefresh: forceRefresh)
            }
            let res = try await api.fetchMovies(
                sourceId: selectedSource,
                keyword: keyword,
                viewed: viewedFilter,
                queued: queuedFilter,
                page: 1,
                forceRefresh: forceRefresh
            )
            movies = res.items
            currentPage = 1
            totalMovies = res.total
            loadMoreFailed = false
        } catch {
            showToast(error.localizedDescription)
        }
    }

    /// 详情页往返后刷新已加载的全部页，保持分页进度。
    /// 之前这里直接 reload 会重置回第一页，导致“加载更多”成功但列表只剩一页。
    private func refreshLoadedPages() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }

        let pageCount = max(currentPage, 1)
        var collected: [MovieSummary] = []
        var fetchedPages = 1
        do {
            if sources.isEmpty {
                sources = try await api.fetchSources(forceRefresh: true)
            }
            for page in 1...pageCount {
                let res = try await api.fetchMovies(
                    sourceId: selectedSource,
                    keyword: keyword,
                    viewed: viewedFilter,
                    queued: queuedFilter,
                    page: page,
                    forceRefresh: true
                )
                collected.append(contentsOf: res.items)
                totalMovies = res.total
                fetchedPages = page
                if res.items.isEmpty || collected.count >= res.total { break }
            }
            var seen = Set<Int>()
            movies = collected.filter { seen.insert($0.id).inserted }
            currentPage = max(fetchedPages, 1)
        } catch {
            showToast(error.localizedDescription)
        }
    }

    private func loadMore() async {
        guard !loading else { return }
        loading = true
        defer { loading = false }

        let nextPage = currentPage + 1
        do {            if sources.isEmpty {
                sources = try await api.fetchSources(forceRefresh: true)
            }
            let res = try await api.fetchMovies(
                sourceId: selectedSource,
                keyword: keyword,
                viewed: viewedFilter,
                queued: queuedFilter,
                page: nextPage,
                forceRefresh: true
            )
            // 数据在两次请求之间可能被采集/查看改变，按 id 去重，避免重复插入导致列表不刷新
            let existing = Set(movies.map(\.id))
            movies.append(contentsOf: res.items.filter { !existing.contains($0.id) })
            currentPage = nextPage
            totalMovies = res.total
            loadMoreFailed = false
        } catch {
            // 失败后先停掉自动加载，避免哨兵一直可见导致反复报错
            loadMoreFailed = true
            showToast(error.localizedDescription)
        }
    }

    private func quickDownload(movieId: Int) async {
        pushingMovieId = movieId
        do {
            let task = try await api.pushDownload(movieId: movieId)
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            showToast("\(statusDisplayName(task.status)): \(task.message)")
            await reload(forceRefresh: true)
        } catch {
            showToast(error.localizedDescription)
        }
        pushingMovieId = nil
    }

    private func triggerScrape() async {
        let targetSource = selectedSource ?? sources.first?.id
        guard let targetSource else {
            showToast("请先在网页端创建自定义采集源")
            return
        }
        scraping = true
        scrapeProgress = nil
        // 采集接口阻塞，只能轮询进度快照并实时展示“第几页 / 第几条”
        let poll = Task {
            while !Task.isCancelled {
                if let snapshot = try? await api.fetchScrapeProgress() {
                    scrapeProgress = snapshot
                }
                try? await Task.sleep(nanoseconds: 800_000_000)
            }
        }
        do {
            let res = try await api.runScrape(sourceId: targetSource)
            let failed = res.detailFailedCount ?? 0
            let noMagnet = res.noMagnetSkipped ?? 0
            let tombstone = res.tombstoneSkipped ?? 0
            let extra = failed > 0 ? "，\(failed) 部详情抓取失败（可在日志里只重试失败条目）" : ""
            let magnetNote = noMagnet > 0 ? "，\(noMagnet) 部无磁力未入库" : ""
            let tombNote = tombstone > 0 ? "，墓碑跳过 \(tombstone) 部" : ""
            showToast(
                "采集完成：新增 \(res.savedCount) 部，跳过 \(res.skippedCount ?? 0) 部\(tombNote)\(magnetNote)\(extra)"
            )
            await reload(forceRefresh: true)
        } catch {
            showToast(error.localizedDescription)
        }
        poll.cancel()
        scrapeProgress = nil
        scraping = false
    }
}
