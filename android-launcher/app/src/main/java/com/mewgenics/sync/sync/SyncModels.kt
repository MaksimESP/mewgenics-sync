package com.mewgenics.sync.sync

import java.io.File
import java.io.FileInputStream
import java.security.MessageDigest

data class SaveFileInfo(
    val name: String,
    val sha256: String,
    val size: Long,
    val mtimeMs: Long,
)

data class CloudMeta(
    val exists: Boolean,
    val updatedAt: String = "",
    val updatedAtMs: Long = 0L,
    val device: String = "",
    val bundleSha256: String = "",
    val files: Map<String, SaveFileInfo> = emptyMap(),
)

data class LocalSnapshot(
    val savesDir: String,
    val files: Map<String, SaveFileInfo>,
    val bundleSha256: String,
) {
    fun latestMtimeMs(): Long = files.values.maxOfOrNull { it.mtimeMs } ?: 0L
}

enum class PreLaunchAction {
    UPLOAD,
    DOWNLOAD,
    NOOP,
    CONFLICT,
}

class SyncException(message: String, cause: Throwable? = null) : Exception(message, cause)

class ConflictException(message: String, val serverMeta: CloudMeta) : Exception(message)

object SyncHash {
    fun sha256Bytes(bytes: ByteArray): String {
        val md = MessageDigest.getInstance("SHA-256")
        return md.digest(bytes).joinToString("") { "%02x".format(it) }
    }

    fun sha256File(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { input ->
            val buf = ByteArray(65536)
            while (true) {
                val read = input.read(buf)
                if (read <= 0) break
                md.update(buf, 0, read)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    /**
     * Canonical bundle hash identical across Server, PC, and Android:
     * SHA-256 of UTF-8 string `"${name}:${sha256Lower}\n"` sorted lexicographically by filename.
     */
    fun computeBundleSha256(files: Map<String, SaveFileInfo>): String {
        if (files.isEmpty()) return sha256Bytes(ByteArray(0))
        val sb = StringBuilder()
        for (name in files.keys.sorted()) {
            val sha = files[name]!!.sha256.lowercase()
            sb.append(name).append(':').append(sha).append('\n')
        }
        return sha256Bytes(sb.toString().toByteArray(Charsets.UTF_8))
    }

    fun decidePreLaunchAction(
        local: LocalSnapshot,
        cloud: CloudMeta,
        lastSyncedSha: String,
    ): PreLaunchAction {
        val hasLocal = local.files.isNotEmpty()
        if (!cloud.exists) {
            return if (hasLocal) PreLaunchAction.UPLOAD else PreLaunchAction.NOOP
        }
        if (!hasLocal) {
            return PreLaunchAction.DOWNLOAD
        }
        if (cloud.bundleSha256 == local.bundleSha256) {
            return PreLaunchAction.NOOP
        }
        if (lastSyncedSha.isNotEmpty() && local.bundleSha256 == lastSyncedSha) {
            return PreLaunchAction.DOWNLOAD
        }
        if (lastSyncedSha.isNotEmpty() && cloud.bundleSha256 == lastSyncedSha) {
            return PreLaunchAction.UPLOAD
        }
        return PreLaunchAction.CONFLICT
    }
}
