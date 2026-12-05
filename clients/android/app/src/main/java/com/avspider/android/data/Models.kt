package com.avspider.android.data

data class SourceItem(
    val id: String,
    val name: String
)

data class MagnetItem(
    val id: Long,
    val movieId: Long,
    val infoHash: String,
    val magnetUri: String,
    val fileName: String,
    val sizeText: String,
    val sizeBytes: Long,
    val pushedCount: Int
)

data class MovieSummary(
    val id: Long,
    val sourceId: String,
    val externalId: String,
    val title: String,
    val detailUrl: String,
    val coverUrl: String,
    val hasLocalCover: Boolean,
    val hasLocalDetail: Boolean,
    val tags: List<String>,
    val downloadStatus: String,
    val magnetCount: Int
)

data class MovieDetail(
    val summary: MovieSummary,
    val magnets: List<MagnetItem>
)

data class DownloadTaskItem(
    val id: String,
    val movieId: Long,
    val movieTitle: String,
    val infoHash: String,
    val downloaderId: String,
    val status: String,
    val message: String,
    val updatedAt: String
)

fun statusDisplayName(status: String): String = when (status) {
    "not_downloaded" -> "未下载"
    "pushing" -> "推送中"
    "queued" -> "已入队"
    "downloading" -> "下载中"
    "completed" -> "已完成"
    "duplicate" -> "重复"
    "failed" -> "失败"
    else -> status
}
