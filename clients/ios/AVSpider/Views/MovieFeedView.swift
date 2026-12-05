import SwiftUI
import UIKit

struct AuthCoverView: View {
    @EnvironmentObject var api: APIClient
    let movieId: Int
    @State private var image: UIImage?

    var body: some View {
        ZStack {
            Color.secondary.opacity(0.15)
            if let image {
                Image(uiImage: image)
                    .resizable()
                    .scaledToFill()
            } else {
                Image(systemName: "film")
                    .foregroundStyle(.secondary)
            }
        }
        .clipped()
        .task(id: movieId) {
            if let data = try? await api.fetchCoverData(movieId: movieId),
               let img = UIImage(data: data) {
                image = img
            }
        }
    }
}

struct MovieFeedView: View {
    @EnvironmentObject var api: APIClient

    @State private var sources: [SourceItem] = []
    @State private var selectedSource: String?
    @State private var keyword = ""
    @State private var movies: [MovieSummary] = []
    @State private var toastMessage: String?

    private let columns = [GridItem(.adaptive(minimum: 155), spacing: 12)]

    var body: some View {
        NavigationStack {
            VStack(spacing: 8) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        Button("全部来源") { selectedSource = nil }
                            .buttonStyle(.borderedProminent)
                            .tint(selectedSource == nil ? .blue : .gray)
                        ForEach(sources) { src in
                            Button(src.name) { selectedSource = src.id }
                                .buttonStyle(.borderedProminent)
                                .tint(selectedSource == src.id ? .blue : .gray)
                        }
                    }
                    .padding(.horizontal)
                }

                if let toastMessage {
                    Text(toastMessage)
                        .font(.footnote)
                        .padding(8)
                        .frame(maxWidth: .infinity)
                        .background(Color.blue.opacity(0.15))
                        .cornerRadius(8)
                        .padding(.horizontal)
                }

                ScrollView {
                    LazyVGrid(columns: columns, spacing: 14) {
                        ForEach(movies) { movie in
                            VStack(alignment: .leading, spacing: 6) {
                                NavigationLink(destination: MovieDetailView(movieId: movie.id)) {
                                    VStack(alignment: .leading, spacing: 6) {
                                        AuthCoverView(movieId: movie.id)
                                            .aspectRatio(3.0 / 4.0, contentMode: .fit)
                                            .cornerRadius(10)

                                        Text(movie.title)
                                            .font(.subheadline.weight(.semibold))
                                            .lineLimit(2)
                                            .foregroundStyle(.primary)

                                        Text("\(movie.sourceId) · \(statusDisplayName(movie.downloadStatus))")
                                            .font(.caption)
                                            .foregroundStyle(.blue)
                                    }
                                }

                                Button {
                                    Task { await quickDownload(movieId: movie.id) }
                                } label: {
                                    Label("一键下载", systemImage: "arrow.down.circle.fill")
                                        .font(.caption.weight(.medium))
                                        .frame(maxWidth: .infinity)
                                }
                                .buttonStyle(.borderedProminent)
                                .disabled(movie.magnetCount == 0)
                            }
                            .padding(8)
                            .background(Color(.secondarySystemBackground))
                            .cornerRadius(12)
                        }
                    }
                    .padding()
                }
            }
            .navigationTitle("AVSpider 影片库")
            .searchable(text: $keyword, prompt: "搜索片名 / 番号 / 标签")
            .onSubmit(of: .search) { Task { await reload() } }
            .onChange(of: selectedSource) { _ in Task { await reload() } }
            .toolbar {
                ToolbarItemGroup(placement: .topBarTrailing) {
                    NavigationLink(destination: DownloadHistoryView()) {
                        Image(systemName: "clock.arrow.circlepath")
                    }
                    Button {
                        Task { await api.logout() }
                    } label: {
                        Image(systemName: "rectangle.portrait.and.arrow.right")
                    }
                }
            }
            .task { await reload() }
            .refreshable { await reload() }
        }
    }

    private func reload() async {
        do {
            if sources.isEmpty {
                sources = try await api.fetchSources()
            }
            movies = try await api.fetchMovies(sourceId: selectedSource, keyword: keyword)
        } catch {
            toastMessage = error.localizedDescription
        }
    }

    private func quickDownload(movieId: Int) async {
        do {
            let task = try await api.pushDownload(movieId: movieId)
            toastMessage = "\(statusDisplayName(task.status)): \(task.message)"
            await reload()
        } catch {
            toastMessage = error.localizedDescription
        }
    }
}
