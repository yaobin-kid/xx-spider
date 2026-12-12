import SwiftUI

/// 设置页：服务器地址、当前账号、清缓存、退出登录，以及采集源管理入口。
struct SettingsView: View {
    @EnvironmentObject var api: APIClient
    @Environment(\.dismiss) private var dismiss

    @State private var serverUrl = ""
    @State private var banner: String?
    @State private var showLogoutConfirm = false
    @State private var showClearConfirm = false
    @State private var showLogs = false

    var body: some View {
        NavigationStack {
            Form {
                Section("服务器地址") {
                    TextField("https://nas.example.com", text: $serverUrl)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                    Button("保存服务器地址") { saveServerUrl() }
                        .disabled(serverUrl.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    if serverUrl != api.currentServerUrl {
                        Text("修改后会清空本地缓存，下次请求指向新地址。")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }

                Section("采集") {
                    NavigationLink("采集源管理") {
                        CustomSourcesView()
                    }
                    Button("查看采集日志") { showLogs = true }
                }

                Section("缓存") {
                    Button("清除本地缓存") { showClearConfirm = true }
                }

                Section("账号") {
                    HStack {
                        Text("当前账号")
                        Spacer()
                        Text(api.currentUsername.isEmpty ? "-" : api.currentUsername)
                            .foregroundStyle(.secondary)
                    }
                    Button("退出登录", role: .destructive) { showLogoutConfirm = true }
                }

                Section {
                    Text("采集规则在网页端配置，iOS 端只做查看与启停。")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("完成") { dismiss() }
                }
            }
            .overlay(alignment: .top) {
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
            .confirmationDialog("确定退出登录？", isPresented: $showLogoutConfirm, titleVisibility: .visible) {
                Button("退出登录", role: .destructive) {
                    Task { await api.logout() }
                }
                Button("取消", role: .cancel) {}
            }
            .confirmationDialog(
                "清除本地缓存？",
                isPresented: $showClearConfirm,
                titleVisibility: .visible
            ) {
                Button("清除缓存", role: .destructive) { clearCaches() }
                Button("取消", role: .cancel) {}
            } message: {
                Text("会清掉已缓存的列表数据与封面图片，下次进入重新加载。")
            }
            .onAppear {
                if serverUrl.isEmpty {
                    serverUrl = api.currentServerUrl
                }
            }
            .sheet(isPresented: $showLogs) {
                ScrapeLogsView()
                    .environmentObject(api)
            }
        }
    }

    private func saveServerUrl() {
        let clean = serverUrl.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            try api.updateServerUrl(clean)
            serverUrl = api.currentServerUrl
            flash("服务器地址已保存")
        } catch {
            flash(error.localizedDescription)
        }
    }

    private func clearCaches() {
        api.clearCaches()
        flash("本地缓存已清除")
    }

    private func flash(_ message: String) {
        banner = message
        Task {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            banner = nil
        }
    }
}
