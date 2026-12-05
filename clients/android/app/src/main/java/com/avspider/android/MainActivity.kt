package com.avspider.android

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.*
import com.avspider.android.data.ApiClient
import com.avspider.android.data.SecureCredentialStore
import com.avspider.android.ui.DownloadHistoryScreen
import com.avspider.android.ui.MovieDetailScreen
import com.avspider.android.ui.MovieFeedScreen
import com.avspider.android.ui.ServerLoginScreen

private sealed interface Route {
    data object Login : Route
    data object Feed : Route
    data class Detail(val movieId: Long) : Route
    data object History : Route
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val store = SecureCredentialStore(applicationContext)
        val initialRoute: Route =
            if (store.serverUrl.isNotBlank() && store.token.isNotBlank()) Route.Feed else Route.Login

        setContent {
            var route by remember { mutableStateOf(initialRoute) }
            val api = remember {
                ApiClient(store) {
                    runOnUiThread { route = Route.Login }
                }
            }
            val imageLoader = remember { api.createImageLoader(applicationContext) }

            MaterialTheme(colorScheme = darkColorScheme()) {
                when (val r = route) {
                    Route.Login -> ServerLoginScreen(
                        store = store,
                        api = api,
                        onLoginSuccess = { route = Route.Feed }
                    )
                    Route.Feed -> MovieFeedScreen(
                        api = api,
                        imageLoader = imageLoader,
                        onOpenDetail = { id -> route = Route.Detail(id) },
                        onOpenHistory = { route = Route.History },
                        onLogout = { route = Route.Login }
                    )
                    is Route.Detail -> MovieDetailScreen(
                        movieId = r.movieId,
                        api = api,
                        imageLoader = imageLoader,
                        onBack = { route = Route.Feed }
                    )
                    Route.History -> DownloadHistoryScreen(
                        api = api,
                        onBack = { route = Route.Feed }
                    )
                }
            }
        }
    }
}
