import SwiftUI

@main
struct AVSpiderApp: App {
    @StateObject private var api = APIClient()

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
        }
    }
}
