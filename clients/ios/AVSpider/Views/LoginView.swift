import SwiftUI

struct LoginView: View {
    @EnvironmentObject var api: APIClient

    @State private var serverUrl = KeychainStore.shared.serverUrl.isEmpty
        ? "http://192.168.1.10:8000"
        : KeychainStore.shared.serverUrl
    @State private var username = KeychainStore.shared.username.isEmpty
        ? "admin"
        : KeychainStore.shared.username
    @State private var password = ""
    @State private var loading = false
    @State private var errorMessage: String?

    private let savedServers = KeychainStore.shared.savedServers

    var body: some View {
        ZStack {
            LinearGradient(
                colors: [Color(red: 0.05, green: 0.08, blue: 0.16), Color(red: 0.03, green: 0.04, blue: 0.07)],
                startPoint: .topLeading,
                endPoint: .bottomTrailing
            )
            .ignoresSafeArea()

            ScrollView {
                VStack(spacing: 24) {
                    VStack(spacing: 8) {
                        ZStack {
                            Circle()
                                .fill(Color.blue.opacity(0.18))
                                .frame(width: 68, height: 68)
                            Image(systemName: "film.stack.fill")
                                .font(.system(size: 30))
                                .foregroundStyle(.blue)
                        }
                        Text("AVSpider")
                            .font(.largeTitle.bold())
                            .foregroundStyle(.white)
                        Text("私有影视聚合与一键推送下载")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    .padding(.top, 42)

                    VStack(alignment: .leading, spacing: 16) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text("服务端地址")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            TextField("http(s)://IP或域名:端口", text: $serverUrl)
                                .keyboardType(.URL)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .padding(12)
                                .background(Color.white.opacity(0.06))
                                .cornerRadius(10)
                        }

                        if !savedServers.isEmpty {
                            ScrollView(.horizontal, showsIndicators: false) {
                                HStack(spacing: 8) {
                                    ForEach(savedServers, id: \.self) { url in
                                        Button {
                                            serverUrl = url
                                        } label: {
                                            Text(url)
                                                .font(.caption2)
                                                .padding(.horizontal, 10)
                                                .padding(.vertical, 5)
                                                .background(Color.blue.opacity(0.16))
                                                .foregroundStyle(.blue)
                                                .clipShape(Capsule())
                                        }
                                    }
                                }
                            }
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("账号")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            TextField("输入账号", text: $username)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .padding(12)
                                .background(Color.white.opacity(0.06))
                                .cornerRadius(10)
                        }

                        VStack(alignment: .leading, spacing: 6) {
                            Text("密码")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(.secondary)
                            SecureField("输入密码", text: $password)
                                .padding(12)
                                .background(Color.white.opacity(0.06))
                                .cornerRadius(10)
                        }

                        if let errorMessage {
                            HStack(spacing: 6) {
                                Image(systemName: "exclamationmark.triangle.fill")
                                Text(errorMessage)
                            }
                            .font(.footnote)
                            .foregroundStyle(.red)
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(Color.red.opacity(0.12))
                            .cornerRadius(8)
                        }

                        Button {
                            Task { await performLogin() }
                        } label: {
                            HStack {
                                if loading {
                                    ProgressView().tint(.white)
                                }
                                Text(loading ? "正在连接..." : "连接并登录")
                                    .fontWeight(.semibold)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 13)
                            .background(
                                (loading || serverUrl.isEmpty || username.isEmpty || password.isEmpty)
                                    ? Color.blue.opacity(0.4)
                                    : Color.blue
                            )
                            .foregroundStyle(.white)
                            .cornerRadius(12)
                        }
                        .disabled(loading || serverUrl.isEmpty || username.isEmpty || password.isEmpty)
                        .padding(.top, 4)
                    }
                    .padding(20)
                    .background(Color.white.opacity(0.05))
                    .overlay(
                        RoundedRectangle(cornerRadius: 18)
                            .stroke(Color.white.opacity(0.08), lineWidth: 1)
                    )
                    .cornerRadius(18)
                    .padding(.horizontal, 20)
                }
            }
        }
    }

    private func performLogin() async {
        loading = true
        errorMessage = nil
        do {
            try await api.login(serverUrl: serverUrl, username: username, password: password)
            password = ""
        } catch {
            errorMessage = error.localizedDescription
        }
        loading = false
    }
}
