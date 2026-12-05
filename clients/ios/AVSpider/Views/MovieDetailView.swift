import SwiftUI
import UIKit
import WebKit

struct OfflineHTMLWebView: UIViewRepresentable {
    let html: String

    func makeUIView(context: Context) -> WKWebView {
        WKWebView()
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        webView.loadHTMLString(html, baseURL: nil)
    }
}

struct MovieDetailView: View {
    @EnvironmentObject var api: APIClient
    let movieId: Int

    @State private var detail: MovieDetail?
    @State private var detailHtml: String?
    @State private var showSnapshot = false
    @State private var feedbackMessage: String?

    var body: some View {
        ScrollView {
            if let detail {
                VStack(alignment: .leading, spacing: 14) {
                    AuthCoverView(movieId: movieId)
                        .frame(height: 280)
                        .cornerRadius(12)

                    Text(detail.title)
                        .font(.title3.weight(.bold))

                    Text("来源: \(detail.sourceId) · ID: \(detail.externalId) · 状态: \(statusDisplayName(detail.downloadStatus))")
                        .font(.caption)
                        .foregroundStyle(.secondary)

                    if let feedbackMessage {
                        Text(feedbackMessage)
                            .font(.footnote)
                            .padding(8)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.blue.opacity(0.15))
                            .cornerRadius(8)
                    }

                    HStack {
                        Button("一键推送最优磁力") {
                            Task { await push(magnetId: nil) }
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(detail.magnets.isEmpty)

                        Button(showSnapshot ? "收起详情页快照" : "查看本地详情快照") {
                            Task { await toggleSnapshot() }
                        }
                        .buttonStyle(.bordered)
                    }

                    if showSnapshot, let detailHtml {
                        OfflineHTMLWebView(html: detailHtml)
                            .frame(height: 360)
                            .cornerRadius(10)
                    }

                    Text("磁力链接 (\(detail.magnets.count))")
                        .font(.headline)

                    ForEach(detail.magnets) { magnet in
                        HStack {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(magnet.fileName.isEmpty ? magnet.infoHash : magnet.fileName)
                                    .font(.subheadline.weight(.medium))
                                Text("\(magnet.sizeText) · 已推送 \(magnet.pushedCount) 次")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                Text(magnet.magnetUri)
                                    .font(.caption2)
                                    .lineLimit(1)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button("推送") {
                                Task { await push(magnetId: magnet.id) }
                            }
                            .buttonStyle(.bordered)
                        }
                        .padding(10)
                        .background(Color(.secondarySystemBackground))
                        .cornerRadius(10)
                    }
                }
                .padding()
            } else {
                ProgressView("加载影片详情...")
                    .padding(.top, 60)
            }
        }
        .navigationTitle("影片详情")
        .navigationBarTitleDisplayMode(.inline)
        .task { await loadDetail() }
    }

    private func loadDetail() async {
        do {
            detail = try await api.fetchMovieDetail(id: movieId)
        } catch {
            feedbackMessage = error.localizedDescription
        }
    }

    private func push(magnetId: Int?) async {
        do {
            let task = try await api.pushDownload(movieId: movieId, magnetId: magnetId)
            feedbackMessage = "\(statusDisplayName(task.status)): \(task.message)"
            await loadDetail()
        } catch {
            feedbackMessage = error.localizedDescription
        }
    }

    private func toggleSnapshot() async {
        if detailHtml == nil {
            do {
                detailHtml = try await api.fetchDetailHTML(movieId: movieId)
                showSnapshot = true
            } catch {
                feedbackMessage = error.localizedDescription
            }
        } else {
            showSnapshot.toggle()
        }
    }
}
