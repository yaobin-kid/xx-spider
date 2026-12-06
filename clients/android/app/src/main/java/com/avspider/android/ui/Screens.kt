package com.avspider.android.ui

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.ExitToApp
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil.ImageLoader
import coil.compose.AsyncImage
import com.avspider.android.data.*
import kotlinx.coroutines.launch

@Composable
fun ServerLoginScreen(
    store: SecureCredentialStore,
    api: ApiClient,
    onLoginSuccess: () -> Unit
) {
    val scope = rememberCoroutineScope()
    var serverUrl by remember { mutableStateOf(store.serverUrl.ifEmpty { "http://192.168.1.10:8000" }) }
    var username by remember { mutableStateOf(store.username.ifEmpty { "admin" }) }
    var password by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }
    val savedServers = remember { store.getSavedServers() }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.Center
    ) {
        Text("AVSpider 移动端", style = MaterialTheme.typography.headlineMedium)
        Spacer(Modifier.height(6.dp))
        Text(
            "请先配置私有服务端地址并完成账号鉴权",
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Spacer(Modifier.height(20.dp))

        if (savedServers.isNotEmpty()) {
            Text("常用服务器：", style = MaterialTheme.typography.labelMedium)
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                savedServers.forEach { url ->
                    AssistChip(onClick = { serverUrl = url }, label = { Text(url) })
                }
            }
        }

        OutlinedTextField(
            value = serverUrl,
            onValueChange = { serverUrl = it },
            label = { Text("服务端地址 (http/https + 端口)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = username,
            onValueChange = { username = it },
            label = { Text("账号") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth()
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("密码") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth()
        )

        if (errorMsg != null) {
            Spacer(Modifier.height(10.dp))
            Text(errorMsg!!, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        }

        Spacer(Modifier.height(20.dp))
        Button(
            onClick = {
                scope.launch {
                    loading = true
                    errorMsg = null
                    runCatching { api.login(serverUrl, username, password) }
                        .onSuccess { onLoginSuccess() }
                        .onFailure { errorMsg = it.message ?: "登录失败" }
                    loading = false
                }
            },
            enabled = !loading && serverUrl.isNotBlank() && username.isNotBlank() && password.isNotBlank(),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(if (loading) "登录中..." else "连接并登录")
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MovieFeedScreen(
    api: ApiClient,
    imageLoader: ImageLoader,
    onOpenDetail: (Long) -> Unit,
    onOpenHistory: () -> Unit,
    onLogout: () -> Unit
) {
    val scope = rememberCoroutineScope()
    val snackbarHostState = remember { SnackbarHostState() }
    var sources by remember { mutableStateOf<List<SourceItem>>(emptyList()) }
    var selectedSource by remember { mutableStateOf<String?>(null) }
    var viewedFilter by remember { mutableStateOf("all") }
    var keyword by remember { mutableStateOf("") }
    var movies by remember { mutableStateOf<List<MovieSummary>>(emptyList()) }
    var loading by remember { mutableStateOf(false) }

    fun reload() {
        scope.launch {
            loading = true
            runCatching {
                if (sources.isEmpty()) sources = api.getSources()
                movies = api.listMovies(selectedSource, keyword, viewedFilter)
            }.onFailure {
                snackbarHostState.showSnackbar(it.message ?: "加载失败")
            }
            loading = false
        }
    }

    LaunchedEffect(selectedSource, viewedFilter) { reload() }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            TopAppBar(
                title = { Text("AVSpider 影片库") },
                actions = {
                    IconButton(onClick = { reload() }) {
                        Icon(Icons.Default.Refresh, contentDescription = "刷新")
                    }
                    IconButton(onClick = onOpenHistory) {
                        Icon(Icons.Default.History, contentDescription = "下载记录")
                    }
                    IconButton(onClick = {
                        scope.launch {
                            api.logout()
                            onLogout()
                        }
                    }) {
                        Icon(Icons.AutoMirrored.Filled.ExitToApp, contentDescription = "退出登录")
                    }
                }
            )
        }
    ) { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(horizontal = 12.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                OutlinedTextField(
                    value = keyword,
                    onValueChange = { keyword = it },
                    placeholder = { Text("搜索片名 / 番号 / 演员 / 标签") },
                    singleLine = true,
                    modifier = Modifier.weight(1f)
                )
                FilledTonalIconButton(onClick = { reload() }) {
                    Icon(Icons.Default.Search, contentDescription = "搜索")
                }
            }

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .padding(vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                FilterChip(selected = viewedFilter == "all", onClick = { viewedFilter = "all" }, label = { Text("全部") })
                FilterChip(selected = viewedFilter == "unviewed", onClick = { viewedFilter = "unviewed" }, label = { Text("未看") })
                FilterChip(selected = viewedFilter == "viewed", onClick = { viewedFilter = "viewed" }, label = { Text("已看") })
                FilterChip(selected = selectedSource == null, onClick = { selectedSource = null }, label = { Text("全部源") })
                sources.forEach { src ->
                    FilterChip(
                        selected = selectedSource == src.id,
                        onClick = { selectedSource = src.id },
                        label = { Text(src.name) }
                    )
                }
            }

            if (loading) {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
            }

            LazyVerticalGrid(
                columns = GridCells.Adaptive(160.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                contentPadding = PaddingValues(bottom = 24.dp),
                modifier = Modifier.fillMaxSize()
            ) {
                items(movies, key = { it.id }) { movie ->
                    Card(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onOpenDetail(movie.id) }
                    ) {
                        Column {
                            AsyncImage(
                                model = api.coverUrl(movie.id),
                                imageLoader = imageLoader,
                                contentDescription = movie.title,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .aspectRatio(0.72f)
                            )
                            Column(modifier = Modifier.padding(10.dp)) {
                                Row(
                                    modifier = Modifier.fillMaxWidth(),
                                    horizontalArrangement = Arrangement.SpaceBetween
                                ) {
                                    Text(
                                        movie.code.ifBlank { movie.externalId },
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.primary
                                    )
                                    if (movie.ratingScore > 0) {
                                        Text(
                                            "★ ${String.format("%.2f", movie.ratingScore)}",
                                            style = MaterialTheme.typography.labelSmall
                                        )
                                    }
                                }
                                Spacer(Modifier.height(4.dp))
                                Text(
                                    movie.title,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis,
                                    style = MaterialTheme.typography.titleSmall
                                )
                                Spacer(Modifier.height(3.dp))
                                Text(
                                    (if (movie.actors.isNotEmpty()) movie.actors.joinToString(" / ") else "未知演员") +
                                        (if (movie.isViewed) " · 已看" else ""),
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant
                                )
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    "${if (movie.hasMagnet) "含磁力(${movie.magnetCount})" else "无磁力"} · ${statusDisplayName(movie.downloadStatus)}",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.secondary
                                )
                                Spacer(Modifier.height(8.dp))
                                Button(
                                    onClick = {
                                        scope.launch {
                                            runCatching { api.pushDownload(movie.id) }
                                                .onSuccess { task ->
                                                    snackbarHostState.showSnackbar("${statusDisplayName(task.status)}: ${task.message}")
                                                    reload()
                                                }
                                                .onFailure {
                                                    snackbarHostState.showSnackbar(it.message ?: "推送失败")
                                                }
                                        }
                                    },
                                    enabled = movie.hasMagnet,
                                    contentPadding = PaddingValues(vertical = 6.dp, horizontal = 8.dp),
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Icon(Icons.Default.Download, contentDescription = null, modifier = Modifier.size(16.dp))
                                    Spacer(Modifier.width(4.dp))
                                    Text(if (movie.magnetCount > 1) "一键最优" else "一键下载", style = MaterialTheme.typography.labelMedium)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MovieDetailScreen(
    movieId: Long,
    api: ApiClient,
    imageLoader: ImageLoader,
    onBack: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val snackbarHostState = remember { SnackbarHostState() }
    var detail by remember { mutableStateOf<MovieDetail?>(null) }

    LaunchedEffect(movieId) {
        runCatching { api.getMovieDetail(movieId) }
            .onSuccess { detail = it }
            .onFailure { snackbarHostState.showSnackbar(it.message ?: "加载详情失败") }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            TopAppBar(
                title = { Text(detail?.summary?.code?.ifBlank { detail?.summary?.title } ?: "影片详情", maxLines = 1, overflow = TextOverflow.Ellipsis) },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "返回")
                    }
                }
            )
        }
    ) { padding ->
        val d = detail
        if (d == null) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            return@Scaffold
        }

        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            item {
                AsyncImage(
                    model = api.coverUrl(movieId),
                    imageLoader = imageLoader,
                    contentDescription = d.summary.title,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(260.dp)
                )
            }
            item {
                Text(d.summary.title, style = MaterialTheme.typography.titleLarge)
                Spacer(Modifier.height(6.dp))
                Text(
                    "番号: ${d.summary.code.ifBlank { d.summary.externalId }} | 日期: ${d.summary.releaseDate.ifBlank { "-" }} | 时长: ${d.summary.duration.ifBlank { "-" }}",
                    style = MaterialTheme.typography.bodySmall
                )
                Text(
                    "片商: ${d.summary.studio.ifBlank { "-" }} | 评分: ${d.summary.rating.ifBlank { "-" }} | 状态: ${statusDisplayName(d.summary.downloadStatus)}",
                    style = MaterialTheme.typography.bodySmall
                )
                if (d.summary.actors.isNotEmpty()) {
                    Text("演员: ${d.summary.actors.joinToString(", ")}", style = MaterialTheme.typography.bodySmall)
                }
                if (d.summary.tags.isNotEmpty()) {
                    Text("类别: ${d.summary.tags.joinToString(" · ")}", style = MaterialTheme.typography.bodySmall)
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = {
                            scope.launch {
                                runCatching { api.pushDownload(movieId) }
                                    .onSuccess { task ->
                                        snackbarHostState.showSnackbar("${statusDisplayName(task.status)}: ${task.message}")
                                        detail = api.getMovieDetail(movieId)
                                    }
                                    .onFailure { snackbarHostState.showSnackbar(it.message ?: "推送失败") }
                            }
                        },
                        enabled = d.magnets.isNotEmpty()
                    ) {
                        Text("一键推送最优磁力")
                    }
                    if (d.summary.detailUrl.isNotBlank()) {
                        OutlinedButton(onClick = {
                            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(d.summary.detailUrl)))
                        }) {
                            Icon(Icons.AutoMirrored.Filled.OpenInNew, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("打开原始页")
                        }
                    }
                }
            }
            item {
                Text("磁力列表 (${d.magnets.size})", style = MaterialTheme.typography.titleMedium)
            }
            items(d.magnets, key = { it.id }) { magnet ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier.padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            if (magnet.isRecommended) {
                                Text(
                                    "★ 一键默认最优",
                                    color = MaterialTheme.colorScheme.primary,
                                    style = MaterialTheme.typography.labelSmall
                                )
                            }
                            Text(magnet.fileName.ifBlank { magnet.infoHash }, style = MaterialTheme.typography.titleSmall)
                            Text("大小: ${magnet.sizeText.ifBlank { "-" }} | 已推送 ${magnet.pushedCount} 次", style = MaterialTheme.typography.bodySmall)
                            Text(magnet.magnetUri, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.labelSmall)
                        }
                        FilledTonalButton(onClick = {
                            scope.launch {
                                runCatching { api.pushDownload(movieId, magnet.id) }
                                    .onSuccess { task ->
                                        snackbarHostState.showSnackbar("${statusDisplayName(task.status)}: ${task.message}")
                                        detail = api.getMovieDetail(movieId)
                                    }
                                    .onFailure { snackbarHostState.showSnackbar(it.message ?: "推送失败") }
                            }
                        }) {
                            Text("推送")
                        }
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DownloadHistoryScreen(
    api: ApiClient,
    onBack: () -> Unit
) {
    var items by remember { mutableStateOf<List<DownloadTaskItem>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        runCatching { api.getDownloadHistory() }
            .onSuccess { items = it }
            .onFailure { error = it.message }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("下载推送记录") },
                navigationIcon = {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "返回")
                    }
                }
            )
        }
    ) { padding ->
        LazyColumn(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            if (error != null) {
                item { Text(error!!, color = MaterialTheme.colorScheme.error) }
            }
            items(items, key = { it.id }) { task ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(modifier = Modifier.padding(12.dp)) {
                        Text(task.movieTitle.ifBlank { "影片 #${task.movieId}" }, style = MaterialTheme.typography.titleSmall)
                        Text(
                            "${statusDisplayName(task.status)} · ${task.downloaderId}",
                            color = MaterialTheme.colorScheme.primary,
                            style = MaterialTheme.typography.labelMedium
                        )
                        Text(task.message, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
    }
}
