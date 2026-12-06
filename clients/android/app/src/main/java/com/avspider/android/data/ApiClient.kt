package com.avspider.android.data

import android.content.Context
import coil.ImageLoader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

class UnauthorizedException(message: String) : Exception(message)

class ApiClient(
    private val store: SecureCredentialStore,
    private val onUnauthorized: () -> Unit
) {
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .addInterceptor { chain ->
            val token = store.token
            val builder = chain.request().newBuilder()
            if (token.isNotEmpty()) {
                builder.header("Authorization", "Bearer $token")
            }
            val resp = chain.proceed(builder.build())
            if (resp.code == 401 && !chain.request().url.encodedPath.endsWith("/api/auth/login")) {
                store.clearSession()
                onUnauthorized()
            }
            resp
        }
        .build()

    fun createImageLoader(context: Context): ImageLoader = ImageLoader.Builder(context)
        .okHttpClient(httpClient)
        .build()

    fun coverUrl(movieId: Long): String = "${store.serverUrl}/api/movies/$movieId/cover"

    suspend fun login(serverUrl: String, username: String, password: String): Unit =
        withContext(Dispatchers.IO) {
            val base = serverUrl.trim().trimEnd('/')
            require(base.startsWith("http://") || base.startsWith("https://")) {
                "服务端地址必须以 http:// 或 https:// 开头"
            }
            val bodyJson = JSONObject()
                .put("username", username.trim())
                .put("password", password)
                .toString()
            val req = Request.Builder()
                .url("$base/api/auth/login")
                .post(bodyJson.toRequestBody(jsonMediaType))
                .build()
            httpClient.newCall(req).execute().use { resp ->
                val raw = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    val detail = runCatching { JSONObject(raw).optString("detail") }.getOrNull()
                    throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "登录失败 (${resp.code})")
                }
                val data = JSONObject(raw)
                store.serverUrl = base
                store.token = data.getString("token")
                store.username = username.trim()
            }
        }

    suspend fun logout(): Unit = withContext(Dispatchers.IO) {
        runCatching {
            val req = Request.Builder()
                .url("${store.serverUrl}/api/auth/logout")
                .post("{}".toRequestBody(jsonMediaType))
                .build()
            httpClient.newCall(req).execute().close()
        }
        store.clearSession()
    }

    suspend fun getSources(): List<SourceItem> = withContext(Dispatchers.IO) {
        val obj = getJson("/api/sources")
        val arr = obj.optJSONArray("items") ?: JSONArray()
        buildList {
            for (i in 0 until arr.length()) {
                val it = arr.getJSONObject(i)
                add(SourceItem(it.getString("id"), it.getString("name")))
            }
        }
    }

    suspend fun listMovies(sourceId: String?, keyword: String?, viewed: String = "all"): List<MovieSummary> =
        withContext(Dispatchers.IO) {
            val params = buildList {
                if (!sourceId.isNullOrBlank()) add("sourceId=${URLEncoder.encode(sourceId, "UTF-8")}")
                if (!keyword.isNullOrBlank()) add("keyword=${URLEncoder.encode(keyword, "UTF-8")}")
                if (viewed != "all") add("viewed=$viewed")
                add("page=1")
                add("size=50")
            }.joinToString("&")
            val obj = getJson("/api/movies?$params")
            val arr = obj.optJSONArray("items") ?: JSONArray()
            buildList {
                for (i in 0 until arr.length()) {
                    add(parseMovieSummary(arr.getJSONObject(i)))
                }
            }
        }

    suspend fun getMovieDetail(movieId: Long): MovieDetail = withContext(Dispatchers.IO) {
        val obj = getJson("/api/movies/$movieId")
        val summary = parseMovieSummary(obj)
        val arr = obj.optJSONArray("magnets") ?: JSONArray()
        val magnets = buildList {
            for (i in 0 until arr.length()) {
                val m = arr.getJSONObject(i)
                add(
                    MagnetItem(
                        id = m.getLong("id"),
                        movieId = m.getLong("movieId"),
                        infoHash = m.getString("infoHash"),
                        magnetUri = m.getString("magnetUri"),
                        fileName = m.optString("fileName"),
                        sizeText = m.optString("sizeText"),
                        sizeBytes = m.optLong("sizeBytes"),
                        pushedCount = m.optInt("pushedCount"),
                        isRecommended = m.optBoolean("isRecommended", false)
                    )
                )
            }
        }
        MovieDetail(summary, magnets)
    }

    suspend fun pushDownload(movieId: Long, magnetId: Long? = null): DownloadTaskItem =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().put("movieId", movieId)
            if (magnetId != null) payload.put("magnetId", magnetId)
            val req = Request.Builder()
                .url("${store.serverUrl}/api/downloads/push")
                .post(payload.toString().toRequestBody(jsonMediaType))
                .build()
            httpClient.newCall(req).execute().use { resp ->
                val raw = resp.body?.string().orEmpty()
                if (resp.code == 401) throw UnauthorizedException("登录已过期")
                if (!resp.isSuccessful) {
                    val detail = runCatching { JSONObject(raw).optString("detail") }.getOrNull()
                    throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "推送失败 (${resp.code})")
                }
                parseTask(JSONObject(raw))
            }
        }

    suspend fun getDownloadHistory(): List<DownloadTaskItem> = withContext(Dispatchers.IO) {
        val obj = getJson("/api/downloads/history?page=1&size=50")
        val arr = obj.optJSONArray("items") ?: JSONArray()
        buildList {
            for (i in 0 until arr.length()) {
                add(parseTask(arr.getJSONObject(i)))
            }
        }
    }

    private fun getJson(path: String): JSONObject {
        val req = Request.Builder()
            .url("${store.serverUrl}$path")
            .get()
            .build()
        httpClient.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (resp.code == 401) throw UnauthorizedException("登录已过期")
            if (!resp.isSuccessful) {
                val detail = runCatching { JSONObject(raw).optString("detail") }.getOrNull()
                throw IllegalStateException(detail?.takeIf { it.isNotBlank() } ?: "请求失败 (${resp.code})")
            }
            return JSONObject(raw)
        }
    }

    private fun parseMovieSummary(obj: JSONObject): MovieSummary {
        val tagsArr = obj.optJSONArray("tags") ?: JSONArray()
        val tags = buildList {
            for (i in 0 until tagsArr.length()) add(tagsArr.optString(i))
        }
        val actorsArr = obj.optJSONArray("actors") ?: JSONArray()
        val actors = buildList {
            for (i in 0 until actorsArr.length()) add(actorsArr.optString(i))
        }
        return MovieSummary(
            id = obj.getLong("id"),
            sourceId = obj.getString("sourceId"),
            externalId = obj.getString("externalId"),
            title = obj.getString("title"),
            code = obj.optString("code"),
            releaseDate = obj.optString("releaseDate"),
            duration = obj.optString("duration"),
            studio = obj.optString("studio"),
            rating = obj.optString("rating"),
            ratingScore = obj.optDouble("ratingScore", 0.0),
            actors = actors,
            detailUrl = obj.optString("detailUrl"),
            coverUrl = obj.optString("coverUrl"),
            hasLocalCover = obj.optBoolean("hasLocalCover"),
            hasMagnet = obj.optBoolean("hasMagnet", obj.optInt("magnetCount", 0) > 0),
            isViewed = obj.optBoolean("isViewed", false),
            tags = tags,
            downloadStatus = obj.optString("downloadStatus", "not_downloaded"),
            magnetCount = obj.optInt("magnetCount", 0)
        )
    }

    private fun parseTask(obj: JSONObject): DownloadTaskItem = DownloadTaskItem(
        id = obj.getString("id"),
        movieId = obj.getLong("movieId"),
        movieTitle = obj.optString("movieTitle"),
        infoHash = obj.optString("infoHash"),
        downloaderId = obj.optString("downloaderId"),
        status = obj.optString("status"),
        message = obj.optString("message"),
        updatedAt = obj.optString("updatedAt")
    )
}
