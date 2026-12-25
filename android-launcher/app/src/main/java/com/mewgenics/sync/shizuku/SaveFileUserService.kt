package com.mewgenics.sync.shizuku

import com.mewgenics.sync.ISaveFileService
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedReader
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStreamReader
import java.security.MessageDigest
import kotlin.system.exitProcess

/**
 * Runs inside the Shizuku privileged process (shell UID 2000 or root UID 0).
 * Has direct read/write access to /storage/emulated/0/Android/data/ch.plum.mewgenics.
 * Never returns large file bytes over Binder — copies via stagingDir instead.
 */
class SaveFileUserService : ISaveFileService.Stub() {

    private val skipDirs = setOf("backups", "cache", "logs", "code_cache", "no_backup")

    override fun findSavesDir(baseDir: String?): String {
        if (baseDir.isNullOrBlank()) return ""
        val root = File(baseDir)
        if (!root.exists() || !root.isDirectory) return ""

        // BFS to find directory directly containing *.sav files first
        val queue = ArrayDeque<Pair<File, Int>>()
        queue.add(root to 0)
        var fallbackSavesDir: String? = null

        while (queue.isNotEmpty()) {
            val (dir, depth) = queue.removeFirst()
            if (depth > 8) continue
            val children = dir.listFiles() ?: continue

            val hasSav = children.any { it.isFile && it.name.lowercase().endsWith(".sav") }
            if (hasSav) {
                return dir.absolutePath
            }
            if (fallbackSavesDir == null && dir.name.equals("saves", ignoreCase = true)) {
                fallbackSavesDir = dir.absolutePath
            }
            for (child in children.sortedBy { it.name }) {
                if (child.isDirectory && child.name.lowercase() !in skipDirs) {
                    queue.add(child to depth + 1)
                }
            }
        }
        return fallbackSavesDir ?: ""
    }

    override fun listSavFilesJson(savesDir: String?): String {
        val result = JSONArray()
        if (savesDir.isNullOrBlank()) return result.toString()
        val dir = File(savesDir)
        if (!dir.exists() || !dir.isDirectory) return result.toString()

        val files = dir.listFiles()
            ?.filter { it.isFile && it.name.lowercase().endsWith(".sav") }
            ?.sortedBy { it.name }
            ?: emptyList()

        for (file in files) {
            val obj = JSONObject()
            obj.put("name", file.name)
            obj.put("size", file.length())
            obj.put("mtimeMs", file.lastModified())
            obj.put("sha256", sha256File(file))
            result.put(obj)
        }
        return result.toString()
    }

    override fun copySavesToStaging(savesDir: String?, stagingDir: String?): Boolean {
        if (savesDir.isNullOrBlank() || stagingDir.isNullOrBlank()) return false
        return try {
            val srcDir = File(savesDir)
            if (!srcDir.exists() || !srcDir.isDirectory) return false
            val dstDir = File(stagingDir)
            if (dstDir.exists()) {
                dstDir.listFiles()?.forEach { it.deleteRecursively() }
            } else {
                dstDir.mkdirs()
            }

            val savFiles = srcDir.listFiles()
                ?.filter { it.isFile && it.name.lowercase().endsWith(".sav") }
                ?: return false

            for (src in savFiles) {
                val dst = File(dstDir, src.name)
                copyFileBytes(src, dst)
                dst.setLastModified(src.lastModified())
            }
            true
        } catch (_: Throwable) {
            false
        }
    }

    override fun copyStagingToSaves(stagingDir: String?, savesDir: String?): Boolean {
        if (stagingDir.isNullOrBlank() || savesDir.isNullOrBlank()) return false
        return try {
            val srcDir = File(stagingDir)
            if (!srcDir.exists() || !srcDir.isDirectory) return false
            val dstDir = File(savesDir)
            if (!dstDir.exists() && !dstDir.mkdirs()) return false

            val savFiles = srcDir.listFiles()
                ?.filter { it.isFile && it.name.lowercase().endsWith(".sav") }
                ?: return false
            if (savFiles.isEmpty()) return false

            for (src in savFiles) {
                val tmp = File(dstDir, ".${src.name}.sync_tmp")
                val target = File(dstDir, src.name)
                copyFileBytes(src, tmp)
                if (!tmp.renameTo(target)) {
                    // Fallback if renameTo across/over existing fails
                    copyFileBytes(src, target)
                    tmp.delete()
                }
                // Remove stale SQLite WAL/SHM/journal files after replacing DB
                for (suffix in listOf("-wal", "-shm", "-journal")) {
                    val journal = File(dstDir, "${src.name}$suffix")
                    if (journal.exists()) journal.delete()
                }
            }
            true
        } catch (_: Throwable) {
            false
        }
    }

    override fun isPackageRunning(packageName: String?): Boolean {
        if (packageName.isNullOrBlank()) return false
        val out = execCommand("pidof", packageName)
        return out.trim().isNotEmpty()
    }

    override fun isPackageInForeground(packageName: String?): Boolean {
        if (packageName.isNullOrBlank()) return false
        val out = execCommand("dumpsys", "activity", "activities")
        for (line in out.lineSequence()) {
            if (line.contains("topResumedActivity") || line.contains("mResumedActivity") || line.contains("ResumedActivity")) {
                if (line.contains(packageName)) {
                    return true
                }
            }
        }
        return false
    }

    override fun launchPackage(packageName: String?): Boolean {
        if (packageName.isNullOrBlank()) return false
        return try {
            val out = execCommand("monkey", "-p", packageName, "-c", "android.intent.category.LAUNCHER", "1")
            !out.contains("No activities found")
        } catch (_: Throwable) {
            false
        }
    }

    override fun destroy() {
        exitProcess(0)
    }

    private fun copyFileBytes(src: File, dst: File) {
        FileInputStream(src).use { input ->
            FileOutputStream(dst, false).use { output ->
                val buf = ByteArray(65536)
                while (true) {
                    val read = input.read(buf)
                    if (read <= 0) break
                    output.write(buf, 0, read)
                }
                output.fd.sync()
            }
        }
    }

    private fun sha256File(file: File): String {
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

    private fun execCommand(vararg cmd: String): String {
        return try {
            val proc = ProcessBuilder(*cmd).redirectErrorStream(true).start()
            val text = BufferedReader(InputStreamReader(proc.inputStream)).use { it.readText() }
            proc.waitFor()
            text
        } catch (_: Throwable) {
            ""
        }
    }
}
