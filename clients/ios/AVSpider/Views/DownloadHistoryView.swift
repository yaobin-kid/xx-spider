import SwiftUI

struct DownloadHistoryView: View {
    @EnvironmentObject var api: APIClient
    @State private var items: [DownloadTask] = []
    @State private var errorMessage: String?
    @State private var showClearConfirm = false
    @State private var message: String?

    var body: some View {
        List {
            if let errorMessage {
                Text(errorMessage).foregroundStyle(.red)
            }
            if let message {
                Text(message).font(.caption).foregroundStyle(.secondary)
            }
            ForEach(items) { task in
                VStack(alignment: .leading, spacing: 4) {
                    Text(task.movieTitle.isEmpty ? "影片 #\(task.movieId)" : task.movieTitle)
                        .font(.subheadline.weight(.semibold))
                    Text("\(statusDisplayName(task.status)) · \(task.downloaderId)")
                        .font(.caption)
                        .foregroundStyle(.blue)
                    Text(task.message)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
        }
        .navigationTitle("下载推送记录")
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("清除失败") { showClearConfirm = true }
                    .disabled(!items.contains { $0.status == "failed" })
            }
        }
        .confirmationDialog("确定清除所有失败的下载记录吗？", isPresented: $showClearConfirm, titleVisibility: .visible) {
            Button("清除", role: .destructive) {
                Task { await clearFailed() }
            }
        }
        .task {
            await reload()
        }
    }

    private func reload() async {
        do {
            items = try await api.fetchDownloadHistory()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func clearFailed() async {
        do {
            let deleted = try await api.clearFailedDownloads()
            message = "已清除 \(deleted) 条失败记录"
            await reload()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}
