import SwiftUI
import UIKit

/// Native iOS 16+ wrapping tag layout for actors and category tags.
struct FlowLayout: Layout {
    var spacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        // proposal.width 可能为 nil/infinity（例如放在 ScrollView 内），
        // 直接使用 .infinity 会让整个页面布局异常，这里回退到安全宽度。
        let fallbackWidth: CGFloat = 320
        let maxWidth: CGFloat
        if let width = proposal.width, width.isFinite, width > 0 {
            maxWidth = width
        } else {
            maxWidth = fallbackWidth
        }
        var curX: CGFloat = 0
        var curY: CGFloat = 0
        var rowHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(ProposedViewSize(width: maxWidth, height: nil))
            if curX + size.width > maxWidth, curX > 0 {
                curX = 0
                curY += rowHeight + spacing
                rowHeight = 0
            }
            curX += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
        return CGSize(width: maxWidth, height: curY + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var curX = bounds.minX
        var curY = bounds.minY
        var rowHeight: CGFloat = 0
        let maxWidth = max(bounds.width, 1)

        for subview in subviews {
            let size = subview.sizeThatFits(ProposedViewSize(width: maxWidth, height: nil))
            if curX + size.width > bounds.maxX, curX > bounds.minX {
                curX = bounds.minX
                curY += rowHeight + spacing
                rowHeight = 0
            }
            subview.place(
                at: CGPoint(x: curX, y: curY),
                proposal: ProposedViewSize(width: size.width, height: size.height)
            )
            curX += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}

/// 全屏封面查看器：支持双指缩放、拖动查看细节、双击还原/放大。
struct ZoomableCoverView: View {
    let image: UIImage
    /// 左右滑动回调（未放大时生效），用于全屏查看时切换上一张/下一张
    var onSwipeLeft: (() -> Void)? = nil
    var onSwipeRight: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss

    @State private var scale: CGFloat = 1
    @State private var baseScale: CGFloat = 1
    @State private var offset: CGSize = .zero
    @State private var baseOffset: CGSize = .zero

    private let maxScale: CGFloat = 5

    var body: some View {
        GeometryReader { geo in
            let fitted = fittedSize(in: geo.size)
            ZStack {
                Color.black.ignoresSafeArea()
                    // 点击图片以外的黑色区域直接关闭
                    .onTapGesture { dismiss() }

                Image(uiImage: image)
                    .resizable()
                    .scaledToFit()
                    .scaleEffect(scale)
                    .offset(offset)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .contentShape(Rectangle())
            // 手势挂在整个屏幕上：图片留白处、黑边区域也能滑动翻页
            .gesture(magnificationGesture(in: geo.size, fitted: fitted))
            .simultaneousGesture(dragGesture(in: geo.size, fitted: fitted))
            .onTapGesture(count: 2) { toggleZoom() }
        }
        .background(Color.black.ignoresSafeArea())
        .overlay(alignment: .topTrailing) {
            Button {
                dismiss()
            } label: {
                Image(systemName: "xmark.circle.fill")
                    .font(.system(size: 30))
                    .foregroundStyle(.white.opacity(0.85))
                    .padding(16)
            }
        }
        .statusBarHidden(true)
    }

    private func fittedSize(in container: CGSize) -> CGSize {
        guard image.size.width > 0, image.size.height > 0,
              container.width > 0, container.height > 0 else {
            return container
        }
        let imageAspect = image.size.width / image.size.height
        let containerAspect = container.width / container.height
        if imageAspect > containerAspect {
            return CGSize(width: container.width, height: container.width / imageAspect)
        }
        return CGSize(width: container.height * imageAspect, height: container.height)
    }

    private func clamp(_ proposed: CGSize, in container: CGSize, fitted: CGSize) -> CGSize {
        let maxX = max((fitted.width * scale - container.width) / 2, 0)
        let maxY = max((fitted.height * scale - container.height) / 2, 0)
        return CGSize(
            width: min(max(proposed.width, -maxX), maxX),
            height: min(max(proposed.height, -maxY), maxY)
        )
    }

    private func magnificationGesture(in container: CGSize, fitted: CGSize) -> some Gesture {
        MagnificationGesture()
            .onChanged { value in
                scale = min(max(baseScale * value, 1), maxScale)
                offset = clamp(offset, in: container, fitted: fitted)
            }
            .onEnded { _ in
                baseScale = scale
                if scale <= 1.02 {
                    scale = 1
                    baseScale = 1
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.8)) {
                        offset = .zero
                    }
                    baseOffset = .zero
                }
            }
    }

    private func dragGesture(in container: CGSize, fitted: CGSize) -> some Gesture {
        DragGesture()
            .onChanged { value in
                if scale > 1.02 {
                    let proposed = CGSize(
                        width: baseOffset.width + value.translation.width,
                        height: baseOffset.height + value.translation.height
                    )
                    offset = clamp(proposed, in: container, fitted: fitted)
                } else {
                    // 未放大时：左右完全跟手，向下跟手用于关闭
                    offset = CGSize(
                        width: value.translation.width,
                        height: max(value.translation.height, 0)
                    )
                }
            }
            .onEnded { value in
                if scale > 1.02 {
                    baseOffset = offset
                    return
                }
                let dx = value.translation.width
                let dy = value.translation.height
                let predictedX = value.predictedEndTranslation.width
                // 未放大时：左右滑动切换剧照（含甩动判定），向下拖动关闭
                if abs(dx) >= abs(dy) {
                    if dx < -50 || predictedX < -120 {
                        onSwipeLeft?()
                    } else if dx > 50 || predictedX > 120 {
                        onSwipeRight?()
                    }
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.85)) {
                        offset = .zero
                    }
                    return
                }
                let draggedDown = dy > 100 || value.predictedEndTranslation.height > 220
                if draggedDown, dy > 0 {
                    dismiss()
                } else {
                    withAnimation(.spring(response: 0.3, dampingFraction: 0.85)) {
                        offset = .zero
                    }
                }
            }
    }

    private func toggleZoom() {
        withAnimation(.spring(response: 0.32, dampingFraction: 0.85)) {
            if scale > 1.05 {
                scale = 1
                baseScale = 1
                offset = .zero
                baseOffset = .zero
            } else {
                scale = 2.5
                baseScale = 2.5
                offset = .zero
                baseOffset = .zero
            }
        }
    }
}

/// 详情页轮播中的单张剧照，按需加载并写入共享缓存。
private struct DetailGalleryPage: View {
    @EnvironmentObject var api: APIClient
    let movieId: Int
    let index: Int
    let onLoaded: (UIImage) -> Void

    @State private var image: UIImage?

    var body: some View {
        // 用 Color 作为布局基准、图片放进 overlay：
        // overlay 不参与父视图尺寸计算，图片再大也不会撑宽页面导致整体变形。
        Color(white: 0.08)
            .overlay {
                if let image {
                    Image(uiImage: image)
                        .resizable()
                        .scaledToFill()
                } else {
                    ProgressView()
                        .tint(.white)
                }
            }
            .clipped()
            .task(id: index) {
            if let cached = CoverImageCache.shared.galleryImage(movieId: movieId, index: index) {
                image = cached
                onLoaded(cached)
                return
            }
            if let fetched = try? await api.fetchMovieImage(movieId: movieId, index: index) {
                image = fetched
                onLoaded(fetched)
            }
        }
    }
}

enum DetailImageViewerTarget: Identifiable, Equatable {
    case cover
    case gallery(Int)

    var id: String {
        switch self {
        case .cover: return "cover"
        case .gallery(let index): return "gallery-\(index)"
        }
    }
}

/// 全屏大图查看器：先展示已缓存的图片，未命中时自行加载并显示进度。
/// 从剧照进入时支持左右滑动切换，第一张/最后一张自动停住。
private struct DetailImageViewerScreen: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss
    let movieId: Int
    let target: DetailImageViewerTarget
    let galleryCount: Int
    let initialImage: UIImage?

    @State private var index: Int
    @State private var images: [Int: UIImage] = [:]
    @State private var failed = false

    private let coverKey = -1

    init(movieId: Int, target: DetailImageViewerTarget, galleryCount: Int, initialImage: UIImage?) {
        self.movieId = movieId
        self.target = target
        self.galleryCount = galleryCount
        self.initialImage = initialImage
        if case .gallery(let start) = target {
            _index = State(initialValue: start)
        } else {
            _index = State(initialValue: 0)
        }
    }

    private var isGallery: Bool {
        if case .gallery = target { return true }
        return false
    }

    private var currentImage: UIImage? {
        images[isGallery ? index : coverKey]
    }

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if let image = currentImage {
                ZoomableCoverView(
                    image: image,
                    onSwipeLeft: isGallery ? { move(by: 1) } : nil,
                    onSwipeRight: isGallery ? { move(by: -1) } : nil
                )
                .id(isGallery ? index : coverKey)
            } else if failed {
                VStack(spacing: 10) {
                    Image(systemName: "photo.badge.exclamationmark")
                        .font(.largeTitle)
                    Text("图片加载失败")
                        .font(.footnote)
                }
                .foregroundStyle(.white.opacity(0.8))
            } else {
                // 序号切换后新图未到之前只显示加载态，避免把上一张图当成当前页
                ProgressView("正在加载大图...")
                    .tint(.white)
                    .foregroundStyle(.white)
            }
        }
        .overlay(alignment: .topTrailing) {
            if currentImage == nil {
                Button {
                    dismiss()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 30))
                        .foregroundStyle(.white.opacity(0.85))
                        .padding(16)
                }
            }
        }
        .overlay(alignment: .top) {
            if isGallery, galleryCount > 1 {
                Text("\(index + 1) / \(galleryCount)")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(.white.opacity(0.85))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 4)
                    .background(.black.opacity(0.35), in: Capsule())
                    .padding(.top, 12)
            }
        }
        .task(id: loadKey) { await load() }
    }

    private var loadKey: String {
        isGallery ? "gallery-\(index)" : "cover"
    }

    private func move(by delta: Int) {
        guard isGallery else { return }
        let next = index + delta
        guard next >= 0, next < galleryCount else { return }
        failed = false
        withAnimation(.easeInOut(duration: 0.18)) {
            index = next
        }
    }

    private func load() async {
        let key = isGallery ? index : coverKey
        if images[key] != nil {
            prefetchNeighbors()
            return
        }
        if isGallery, index == currentStartIndex, let initialImage {
            images[key] = initialImage
        } else if !isGallery, let initialImage {
            images[key] = initialImage
        } else if isGallery {
            if let cached = CoverImageCache.shared.galleryImage(movieId: movieId, index: index) {
                images[key] = cached
            } else if let fetched = try? await api.fetchMovieImage(movieId: movieId, index: index) {
                images[key] = fetched
            }
        } else {
            if let cached = CoverImageCache.shared.image(for: movieId) {
                images[key] = cached
            } else if let fetched = try? await api.fetchCoverImage(movieId: movieId) {
                images[key] = fetched
            }
        }
        if images[key] != nil {
            prefetchNeighbors()
        } else if !Task.isCancelled {
            // 快速翻页时旧任务会被取消，别把它误判成“加载失败”
            failed = true
        }
    }

    /// 预取前后各一张，滑动时基本不需要等待
    private func prefetchNeighbors() {
        guard isGallery else { return }
        for delta in [1, -1] {
            let target = index + delta
            guard target >= 0, target < galleryCount, images[target] == nil else { continue }
            Task { @MainActor in
                if let cached = CoverImageCache.shared.galleryImage(movieId: movieId, index: target) {
                    images[target] = cached
                } else if let fetched = try? await api.fetchMovieImage(movieId: movieId, index: target) {
                    images[target] = fetched
                }
            }
        }
    }

    private var currentStartIndex: Int? {
        if case .gallery(let start) = target { return start }
        return nil
    }
}

struct MovieDetailView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss
    let movieId: Int
    var onUpdated: (() -> Void)? = nil
    /// 点击相似影片时的打开方式；由外部传入“替换当前页”的实现，避免详情层层嵌套
    var onOpenSimilar: ((Int) -> Void)? = nil

    @State private var detail: MovieDetail?
    @State private var coverImage: UIImage?
    @State private var sourceName = ""
    @State private var similar: [SimilarMovie] = []
    @State private var viewerTarget: DetailImageViewerTarget?
    @State private var showDeleteConfirm = false
    @State private var deleting = false
    @State private var galleryPage = 0
    @State private var galleryLoaded: [Int: UIImage] = [:]
    @State private var pushingMagnetId: Int?
    @State private var pushingBest = false
    @State private var feedbackMessage: String?

    var body: some View {
        ZStack(alignment: .top) {
            Color(red: 0.04, green: 0.05, blue: 0.08).ignoresSafeArea()

            if let detail {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        heroHeader(detail: detail)

                        VStack(alignment: .leading, spacing: 16) {
                            titleAndBadges(detail: detail)
                            metadataGrid(detail: detail)

                            if !detail.actors.isEmpty {
                                sectionBlock(title: "演员") {
                                    FlowLayout(spacing: 8) {
                                        ForEach(detail.actors, id: \.self) { actor in
                                            Text(actor)
                                                .font(.caption.weight(.medium))
                                                .padding(.horizontal, 11)
                                                .padding(.vertical, 6)
                                                .background(Color.purple.opacity(0.22))
                                                .foregroundStyle(Color(red: 0.82, green: 0.74, blue: 1.0))
                                                .clipShape(Capsule())
                                        }
                                    }
                                }
                            }

                            if !detail.tags.isEmpty {
                                sectionBlock(title: "类别") {
                                    FlowLayout(spacing: 8) {
                                        ForEach(detail.tags, id: \.self) { tag in
                                            Text(tag)
                                                .font(.caption)
                                                .padding(.horizontal, 10)
                                                .padding(.vertical, 5)
                                                .background(Color.white.opacity(0.08))
                                                .foregroundStyle(.secondary)
                                                .clipShape(Capsule())
                                        }
                                    }
                                }
                            }

                            actionButtons(detail: detail)
                            magnetsSection(detail: detail)
                            similarSection
                        }
                        .padding(.horizontal, 16)
                        .padding(.bottom, 36)
                        .contentShape(Rectangle())
                        // 内容区任意位置右滑即可返回，不用再从左边缘拉
                        .simultaneousGesture(
                            DragGesture(minimumDistance: 40)
                                .onEnded { value in
                                    guard value.translation.width > 90,
                                          abs(value.translation.height) < 80 else { return }
                                    dismiss()
                                }
                        )
                    }
                }
            } else {
                ProgressView("加载影片详情...")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }

            if let feedbackMessage {
                Text(feedbackMessage)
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
        .navigationTitle(detail?.title.isEmpty == false ? detail!.title : "影片详情")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button(role: .destructive) {
                    showDeleteConfirm = true
                } label: {
                    Image(systemName: "trash")
                }
                .disabled(deleting || detail == nil)
            }
        }
        .alert("删除这部影片？", isPresented: $showDeleteConfirm) {
            Button("删除", role: .destructive) {
                Task { await deleteCurrentMovie() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("本地封面、剧照、详情和下载记录会一并删除，下载器中的任务不受影响。")
        }
        // 用 id 驱动：点击相似影片时是“替换当前详情”，视图可能被复用，需要按新 id 重新加载
        .task(id: movieId) { await loadDetail() }
        .fullScreenCover(item: $viewerTarget) { target in
            DetailImageViewerScreen(
                movieId: movieId,
                target: target,
                galleryCount: detail?.imageCount ?? 0,
                initialImage: initialImage(for: target)
            )
        }
    }

    private func heroHeader(detail: MovieDetail) -> some View {
        let imageCount = detail.imageCount ?? 0
        return ZStack(alignment: .bottom) {
            Color(white: 0.1)
                .frame(height: 300)
                .overlay {
                    if let backdrop = coverImage ?? galleryLoaded[galleryPage] {
                        Image(uiImage: backdrop)
                            .resizable()
                            .scaledToFill()
                    }
                }
                .clipped()
                .blur(radius: 22)
                .overlay(Color.black.opacity(0.45))

            LinearGradient(
                colors: [.clear, Color(red: 0.04, green: 0.05, blue: 0.08)],
                startPoint: .top,
                endPoint: .bottom
            )
            .frame(height: 300)

            if imageCount > 0 {
                TabView(selection: $galleryPage) {
                    ForEach(0..<imageCount, id: \.self) { idx in
                        DetailGalleryPage(movieId: movieId, index: idx) { img in
                            galleryLoaded[idx] = img
                        }
                        .tag(idx)
                        .onTapGesture {
                            viewerTarget = .gallery(idx)
                        }
                    }
                }
                .tabViewStyle(.page(indexDisplayMode: .always))
                .frame(maxWidth: .infinity)
                .frame(height: 300)
            } else {
                Color(white: 0.14)
                    .overlay {
                        if let coverImage {
                            Image(uiImage: coverImage)
                                .resizable()
                                .scaledToFill()
                        } else {
                            Image(systemName: "film")
                                .font(.largeTitle)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .frame(height: 300)
                    .clipped()
                    .contentShape(Rectangle())
                    .onTapGesture {
                        viewerTarget = .cover
                    }
            }
        }
        .frame(maxWidth: .infinity)
        .frame(height: 300)
        .clipped()
        .overlay(alignment: .bottomTrailing) {
            if imageCount > 0 || coverImage != nil {
                Image(systemName: "arrow.up.left.and.arrow.down.right")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.85))
                    .padding(7)
                    .background(.ultraThinMaterial)
                    .clipShape(Circle())
                    .padding(.trailing, 12)
                    .padding(.bottom, 16)
                    .allowsHitTesting(false)
            }
        }
    }

    private func titleAndBadges(detail: MovieDetail) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(detail.title)
                .font(.title3.bold())
                .foregroundStyle(.white)

            HStack(spacing: 8) {
                Button {
                    let codeVal = detail.code.isEmpty ? detail.externalId : detail.code
                    UIPasteboard.general.string = codeVal
                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                    showToast("已复制番号：\(codeVal)")
                } label: {
                    HStack(spacing: 4) {
                        Text(detail.code.isEmpty ? detail.externalId : detail.code)
                            .font(.caption.monospaced().bold())
                            .lineLimit(1)
                        Image(systemName: "doc.on.doc")
                            .font(.system(size: 10))
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(Color.blue.opacity(0.2))
                    .foregroundStyle(.blue)
                    .clipShape(Capsule())
                }

                if detail.isNew == true {
                    Text("NEW")
                        .font(.caption2.bold())
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(Color.pink.opacity(0.9))
                        .foregroundStyle(.white)
                        .clipShape(Capsule())
                }

                if detail.ratingScore > 0 {
                    HStack(spacing: 3) {
                        Image(systemName: "star.fill").foregroundStyle(.yellow)
                        Text(detail.rating.isEmpty ? String(format: "%.2f", detail.ratingScore) : detail.rating)
                    }
                    .font(.caption.weight(.medium))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(Color.yellow.opacity(0.14))
                    .foregroundStyle(.yellow)
                    .clipShape(Capsule())
                }

                StatusBadge(status: detail.downloadStatus)
            }
        }
    }

    private func metadataGrid(detail: MovieDetail) -> some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 10), GridItem(.flexible(), spacing: 10)], spacing: 10) {
            infoCell(label: "番号", value: detail.code.isEmpty ? detail.externalId : detail.code)
            infoCell(label: "日期", value: detail.releaseDate.isEmpty ? "-" : detail.releaseDate)
            infoCell(label: "时长", value: detail.duration.isEmpty ? "-" : detail.duration)
            infoCell(label: "片商", value: detail.studio.isEmpty ? "-" : detail.studio)
            infoCell(label: "数据来源", value: sourceName.isEmpty ? detail.sourceId : sourceName)
            infoCell(label: "入库时间", value: formattedDateTime(detail.createdAt))
        }
    }

    private func formattedDateTime(_ iso: String?) -> String {
        guard let iso, !iso.isEmpty else { return "-" }
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let date = withFraction.date(from: iso) ?? ISO8601DateFormatter().date(from: iso)
        guard let date else {
            return String(iso.prefix(16)).replacingOccurrences(of: "T", with: " ")
        }
        let out = DateFormatter()
        out.locale = Locale(identifier: "zh_CN")
        out.timeZone = .current
        out.dateFormat = "yyyy-MM-dd HH:mm"
        return out.string(from: date)
    }

    private func infoCell(label: String, value: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label)
                .font(.caption2)
                .foregroundStyle(.secondary)
            Text(value)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.white)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(11)
        .background(Color.white.opacity(0.06))
        .cornerRadius(10)
    }

    private func sectionBlock<Content: View>(title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            content()
        }
    }

    private func actionButtons(detail: MovieDetail) -> some View {
        let recommended = detail.magnets.first(where: { $0.isRecommended }) ?? detail.magnets.first
        return VStack(spacing: 10) {
            Button {
                Task { await push(magnetId: nil) }
            } label: {
                HStack(spacing: 8) {
                    if pushingBest {
                        ProgressView().tint(.white)
                    } else {
                        Image(systemName: "bolt.fill")
                    }
                    VStack(alignment: .leading, spacing: 1) {
                        Text("一键推送最优磁力")
                            .font(.subheadline.bold())
                        if let rec = recommended {
                            Text("将推送：\(rec.sizeText.isEmpty ? rec.fileName : "\(rec.sizeText) · \(rec.fileName)")")
                                .font(.caption2)
                                .opacity(0.85)
                                .lineLimit(1)
                        }
                    }
                    Spacer()
                }
                .padding(.horizontal, 14)
                .padding(.vertical, 12)
                .background(detail.magnets.isEmpty ? Color.gray.opacity(0.35) : Color.blue)
                .foregroundStyle(.white)
                .cornerRadius(12)
            }
            .disabled(detail.magnets.isEmpty || pushingBest)

            if let url = URL(string: detail.detailUrl), !detail.detailUrl.isEmpty {
                Link(destination: url) {
                    HStack {
                        Image(systemName: "safari")
                        Text("打开原始详情页面")
                        Spacer()
                        Image(systemName: "arrow.up.right")
                            .font(.caption)
                    }
                    .font(.subheadline.weight(.medium))
                    .padding(.horizontal, 14)
                    .padding(.vertical, 11)
                    .background(Color.white.opacity(0.07))
                    .foregroundStyle(.white)
                    .cornerRadius(12)
                }
            }
        }
    }

    /// 相关推荐：按番号、标题、演员、标签多维度匹配；每行 3 条，超出往下排列。
    @ViewBuilder
    private var similarSection: some View {
        if !similar.isEmpty {
            sectionBlock(title: "相关推荐（\(similar.count)）") {
                LazyVGrid(
                    columns: Array(repeating: GridItem(.flexible(), spacing: 12), count: 3),
                    alignment: .leading,
                    spacing: 14
                ) {
                    ForEach(similar) { movie in
                        if let onOpenSimilar {
                            // 由外部用“替换当前详情”的方式打开，避免相关推荐层层嵌套
                            Button {
                                onOpenSimilar(movie.id)
                            } label: {
                                SimilarMovieCard(movie: movie)
                            }
                            .buttonStyle(.plain)
                        } else {
                            NavigationLink(value: movie.id) {
                                SimilarMovieCard(movie: movie)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                .padding(.top, 2)
            }
        }
    }

    private func magnetsSection(detail: MovieDetail) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("全部磁力链接 (\(detail.magnets.count))")
                .font(.headline)
                .foregroundStyle(.white)
                .padding(.top, 4)

            if detail.magnets.isEmpty {
                Text("该影片暂无磁力链接")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                    .padding(14)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(Color.white.opacity(0.05))
                    .cornerRadius(12)
            } else {
                ForEach(detail.magnets) { magnet in
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 6) {
                            if magnet.isRecommended {
                                Label("一键默认最优", systemImage: "star.fill")
                                    .font(.caption2.bold())
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background(Color.orange.opacity(0.22))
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
                                    .font(.caption.monospacedDigit().bold())
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background(Color.blue.opacity(0.18))
                                    .foregroundStyle(.blue)
                                    .clipShape(Capsule())
                            }
                        }

                        Text(magnet.fileName.isEmpty ? magnet.infoHash : magnet.fileName)
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(.white)
                            .lineLimit(2)
                            .truncationMode(.middle)

                        Text(magnet.magnetUri)
                            .font(.caption2.monospaced())
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .frame(maxWidth: .infinity, alignment: .leading)

                        HStack(spacing: 10) {
                            Button {
                                UIPasteboard.general.string = magnet.magnetUri
                                UIImpactFeedbackGenerator(style: .light).impactOccurred()
                                showToast("已复制磁力链接")
                            } label: {
                                Label("复制", systemImage: "doc.on.doc")
                                    .font(.caption.weight(.medium))
                            }
                            .buttonStyle(.bordered)

                            Spacer()

                            Button {
                                Task { await push(magnetId: magnet.id) }
                            } label: {
                                HStack(spacing: 4) {
                                    if pushingMagnetId == magnet.id {
                                        ProgressView().controlSize(.small).tint(.white)
                                    } else {
                                        Image(systemName: "arrow.down.circle.fill")
                                    }
                                    Text("推送此链")
                                }
                                .font(.caption.weight(.semibold))
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(pushingMagnetId != nil)
                        }
                    }
                    .padding(12)
                    .background(magnet.isRecommended ? Color.orange.opacity(0.07) : Color.white.opacity(0.05))
                    .overlay(
                        RoundedRectangle(cornerRadius: 12)
                            .stroke(
                                magnet.isRecommended ? Color.orange.opacity(0.55) : Color.white.opacity(0.08),
                                lineWidth: 1
                            )
                    )
                    .cornerRadius(12)
                }
            }
        }
    }

    private func showToast(_ msg: String) {
        withAnimation { feedbackMessage = msg }
        Task {
            try? await Task.sleep(nanoseconds: 2_800_000_000)
            withAnimation {
                if feedbackMessage == msg { feedbackMessage = nil }
            }
        }
    }

    private func initialImage(for target: DetailImageViewerTarget) -> UIImage? {
        switch target {
        case .cover:
            return coverImage
        case .gallery(let index):
            return galleryLoaded[index]
        }
    }

    private func loadDetail() async {
        // 点击相似影片时是替换当前详情页，先清空上一部的数据，避免闪现旧内容
        detail = nil
        coverImage = nil
        similar = []
        sourceName = ""
        do {
            async let detailTask = api.fetchMovieDetail(id: movieId, markViewed: true)
            async let coverTask = api.fetchCoverImage(movieId: movieId)
            async let sourcesTask = api.fetchSources()
            async let similarTask = api.fetchSimilarMovies(movieId: movieId)
            let fetchedDetail = try await detailTask
            detail = fetchedDetail
            coverImage = try? await coverTask
            let sources = (try? await sourcesTask) ?? []
            sourceName = sources.first(where: { $0.id == fetchedDetail.sourceId })?.name
                ?? fetchedDetail.sourceId
            similar = (try? await similarTask) ?? []
            galleryPage = 0
            galleryLoaded = [:]
            viewerTarget = nil
            onUpdated?()
        } catch {
            showToast(error.localizedDescription)
        }
    }

    private func deleteCurrentMovie() async {
        deleting = true
        defer { deleting = false }
        do {
            try await api.deleteMovie(id: movieId)
            ResponseCache.shared.clearAll()
            onUpdated?()
            dismiss()
        } catch {
            showToast(error.localizedDescription)
        }
    }

    private func push(magnetId: Int?) async {
        if magnetId == nil { pushingBest = true } else { pushingMagnetId = magnetId }
        do {
            let task = try await api.pushDownload(movieId: movieId, magnetId: magnetId)
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            showToast("\(statusDisplayName(task.status)): \(task.message)")
            detail = try await api.fetchMovieDetail(id: movieId, markViewed: false, forceRefresh: true)
            onUpdated?()
        } catch {
            showToast(error.localizedDescription)
        }
        pushingBest = false
        pushingMagnetId = nil
    }
}

/// 相关推荐小卡片：封面 + 番号 + 标题，左上角标注匹配方式。
private struct SimilarMovieCard: View {
    @EnvironmentObject var api: APIClient
    let movie: SimilarMovie

    @State private var image: UIImage?

    private var matchLabel: String {
        switch movie.matchType {
        case "code": return "同番号"
        case "actor": return "同演员"
        case "tag": return "同标签"
        default: return "标题相似"
        }
    }

    private var matchColor: Color {
        switch movie.matchType {
        case "code": return .blue
        case "actor": return .purple
        case "tag": return .teal
        default: return .orange
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            // 固定封面高度并按列宽裁切，避免原图尺寸不同把三列布局撑乱
            RoundedRectangle(cornerRadius: 8)
                .fill(Color.white.opacity(0.06))
                .frame(maxWidth: .infinity)
                .frame(height: 150)
                .overlay {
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
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(alignment: .topLeading) {
                    Text(matchLabel)
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(.white)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 3)
                        .background(matchColor)
                        .clipShape(Capsule())
                        .padding(6)
                }

            Text(movie.code.isEmpty ? movie.title : movie.code)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.white)
                .lineLimit(1)

            Text(movie.title)
                .font(.caption2)
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .multilineTextAlignment(.leading)
        }
        .padding(7)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.white.opacity(0.05))
        .clipShape(RoundedRectangle(cornerRadius: 12))
        .overlay(
            RoundedRectangle(cornerRadius: 12)
                .stroke(Color.white.opacity(0.08), lineWidth: 1)
        )
        .task(id: movie.id) {
            if let cached = CoverImageCache.shared.image(for: movie.id) {
                image = cached
                return
            }
            image = try? await api.fetchCoverImage(movieId: movie.id)
        }
    }
}
