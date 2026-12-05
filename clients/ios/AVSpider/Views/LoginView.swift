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
        NavigationStack {
            Form {
                Section("服务端连接") {
                    TextField("http(s)://IP或域名:端口", text: $serverUrl)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()

                    if !savedServers.isEmpty {
                        ScrollView(.horizontal, showsIndicators: false) {
                            HStack {
                                ForEach(savedServers, id: \.self) { url in
                                    Button(url) { serverUrl = url }
                                        .buttonStyle(.bordered)
                                        .font(.caption)
                                }
                            }
                        }
                    }
                }

                Section("账号鉴权") {
                    TextField("账号", text: $username)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField("密码", text: $password)
                }

                if let errorMessage {
                    Section {
                        Text(errorMessage)
                            .foregroundStyle(.red)
                            .font(.footnote)
                    }
                }

                Section {
                    Button {
                        Task { await performLogin() }
                    } label: {
                        HStack {
                            Spacer()
                            Text(loading ? "登录中..." : "连接并登录")
                                .fontWeight(.semibold)
                            Spacer()
                        }
                    }
                    .disabled(loading || serverUrl.isEmpty || username.isEmpty || password.isEmpty)
                }
            }
            .navigationTitle("AVSpider 登录")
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
