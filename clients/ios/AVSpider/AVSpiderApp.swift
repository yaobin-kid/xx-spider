import SwiftUI

@main
struct AVSpiderApp: App {
    @StateObject private var api = APIClient()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            Group {
                if api.isAuthenticated {
                    MovieFeedView()
                        .environmentObject(api)
                } else {
                    LoginView()
                        .environmentObject(api)
                }
            }
            .preferredColorScheme(.dark)
            .overlay {
                // 进入后台/应用切换器时盖住内容，避免快照暴露隐私
                if scenePhase != .active {
                    PrivacyShieldView()
                        .transition(.opacity)
                }
            }
            .animation(.easeInOut(duration: 0.15), value: scenePhase)
        }
    }
}

/// 后台隐私遮罩：毛玻璃 + 图标，同时阻止误触。
private struct PrivacyShieldView: View {
    var body: some View {
        ZStack {
            Rectangle()
                .fill(.thickMaterial)
                .ignoresSafeArea()

            Color.black.opacity(0.45)
                .ignoresSafeArea()

            VStack(spacing: 14) {
                Image(systemName: "lock.shield.fill")
                    .font(.system(size: 48, weight: .semibold))
                    .foregroundStyle(.white.opacity(0.92))
                Text("AVSpider 已保护隐私")
                    .font(.headline)
                    .foregroundStyle(.white.opacity(0.9))
            }
        }
        .contentShape(Rectangle())
        .allowsHitTesting(true)
    }
}
