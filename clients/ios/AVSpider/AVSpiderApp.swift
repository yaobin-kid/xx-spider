import SwiftUI

@main
struct AVSpiderApp: App {
    @StateObject private var api = APIClient()

    var body: some Scene {
        WindowGroup {
            if api.isAuthenticated {
                MovieFeedView()
                    .environmentObject(api)
            } else {
                LoginView()
                    .environmentObject(api)
            }
        }
    }
}
