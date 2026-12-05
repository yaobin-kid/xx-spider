import SwiftUI

struct DownloadHistoryView: View {
    @EnvironmentObject var api: APIClient
    @State private var items: [DownloadTask] = []
    @State private var errorMessage: String?

    var body: some View {
        List {
            if let errorMessage {
                Text(errorMessage).foregroundStyle(.red)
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
        .task {
            do {
                items = try await api.fetchDownloadHistory()
            } catch {
                errorMessage = error.localizedDescription
            }
        }
    }
}
