package com.mewgenics.sync.sync

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.util.Base64
import com.mewgenics.sync.ISaveFileService
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.ResponseBody
import okhttp3.ResponseBody.Companion.toResponseBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.zip.Deflater
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream

class SyncEngine(
    private val context: Context,
    private val prefs: SyncPrefs,
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .build()

    private val sqliteHeader = "SQLite format 3\u0000".toByteArray(Charsets.US_ASCII)
    private val directUploadLimitBytes = 1_700_000
    private val maxZipBytes = 25 * 1024 * 1024

    fun getStagingDir(subName: String): File {
        val base = context.externalCacheDir ?: context.cacheDir
        val dir = File(base, "staging/$subName")
        if (!dir.exists()) dir.mkdirs()
        return dir
    }

    private fun clearDir(dir: File) {
        if (dir.exists()) {
            dir.listFiles()?.forEach { it.deleteRecursively() }
        } else {
            dir.mkdirs()
        }
    }

    fun formatTimestamp(ms: Long): String {
        if (ms <= 0L) return "—"
        return SimpleDateFormat("dd.MM.yyyy HH:mm:ss", Locale.getDefault()).format(Date(ms))
    }

    private fun msg(ru: String, en: String): String = if (prefs.languageCode == "ru") ru else en

    suspend fun registerAccount(): String = withContext(Dispatchers.IO) {
        if (!prefs.isServerConfigured()) {
            throw SyncException(msg("URL сервера не задан", "Server URL is not configured"))
        }
        val req = Request.Builder()
            .url("${prefs.serverUrl}/api/auth/register")
            .post(ByteArray(0).toRequestBody(null))
            .build()

        executeWithRetry(req) { body, code ->
            val text = body.string()
            if (code !in 200..299) {
                throw SyncException(msg("Не удалось создать профиль: HTTP $code", "Registration failed: HTTP $code"))
            }
            val obj = JSONObject(text)
            val token = obj.optString("token", "").trim()
            if (token.isEmpty()) {
                throw SyncException(msg("Сервер не вернул токен", "Server did not return a token"))
            }
            prefs.token = token
            token
        }
    }

    suspend fun createPairCode(): Pair<String, Int> = withContext(Dispatchers.IO) {
        ensureConfigured()
        val req = Request.Builder()
            .url("${prefs.serverUrl}/api/pair/create")
            .header("Authorization", "Bearer ${prefs.token}")
            .post(ByteArray(0).toRequestBody(null))
            .build()

        executeWithRetry(req) { body, code ->
            val text = body.string()
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code !in 200..299) throw SyncException(msg("Ошибка создания кода: HTTP $code", "Pair code error: HTTP $code"))
            val obj = JSONObject(text)
            val pairCode = obj.optString("code", "").trim()
            val ttl = obj.optInt("expiresInSec", 600)
            pairCode to ttl
        }
    }

    suspend fun claimPairCode(rawCode: String): String = withContext(Dispatchers.IO) {
        if (!prefs.isServerConfigured()) {
            throw SyncException(msg("URL сервера не задан", "Server URL is not configured"))
        }
        val cleaned = rawCode.replace(Regex("[\\s-]+"), "").trim()
        if (!cleaned.matches(Regex("^\\d{6}$"))) {
            throw SyncException(msg("Введите 6-значный код", "Enter a 6-digit code"))
        }
        val payload = JSONObject().put("code", cleaned).toString()
        val req = Request.Builder()
            .url("${prefs.serverUrl}/api/pair/claim")
            .post(payload.toRequestBody("application/json".toMediaType()))
            .build()

        executeWithRetry(req) { body, code ->
            val text = body.string()
            if (code == 404) throw SyncException(msg("Код не найден или уже истёк", "Code not found or expired"))
            if (code !in 200..299) throw SyncException(msg("Ошибка привязки: HTTP $code", "Pairing failed: HTTP $code"))
            val token = JSONObject(text).optString("token", "").trim()
            if (token.isEmpty()) throw SyncException(msg("Сервер не вернул токен", "Server did not return a token"))
            prefs.token = token
            prefs.lastSyncedBundleSha256 = ""
            token
        }
    }

    suspend fun getMeta(): CloudMeta = withContext(Dispatchers.IO) {
        ensureConfigured()
        val req = Request.Builder()
            .url("${prefs.serverUrl}/api/meta")
            .header("Authorization", "Bearer ${prefs.token}")
            .header("Cache-Control", "no-store")
            .get()
            .build()

        executeWithRetry(req) { body, code ->
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code !in 200..299) throw SyncException(msg("Ошибка сервера: HTTP $code", "Server error: HTTP $code"))
            parseMetaJson(body.string())
        }
    }

    suspend fun downloadZip(): ByteArray = withContext(Dispatchers.IO) {
        ensureConfigured()
        val req = Request.Builder()
            .url("${prefs.serverUrl}/api/saves")
            .header("Authorization", "Bearer ${prefs.token}")
            .header("Cache-Control", "no-store")
            .get()
            .build()

        executeWithRetry(req) { body, code ->
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code == 404) throw SyncException(msg("В облаке нет сохранений (404)", "No saves in cloud (404)"))
            if (code !in 200..299) throw SyncException(msg("Ошибка скачивания: HTTP $code", "Download error: HTTP $code"))
            body.bytes()
        }
    }

    private fun tryUploadPresigned(
        zipBytes: ByteArray,
        snapshot: LocalSnapshot,
        expectedSha256: String?,
        force: Boolean,
    ): CloudMeta? {
        val urlReqBody = JSONObject()
            .put("size", zipBytes.size)
            .put("force", force)
        if (!expectedSha256.isNullOrBlank()) {
            urlReqBody.put("expectedSha256", expectedSha256)
        }
        val urlReq = Request.Builder()
            .url("${prefs.serverUrl}/api/saves/upload-url")
            .header("Authorization", "Bearer ${prefs.token}")
            .post(urlReqBody.toString().toRequestBody("application/json".toMediaType()))
            .build()

        val uploadUrl = executeWithRetry(urlReq) { body, code ->
            val text = body.string()
            if (code == 404) return@executeWithRetry null
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code == 409) {
                val serverMeta = try {
                    parseMetaJson(JSONObject(text).getJSONObject("serverMeta").toString())
                } catch (_: Throwable) {
                    CloudMeta(exists = false)
                }
                throw ConflictException(msg("Конфликт версий в облаке", "Cloud version conflict"), serverMeta)
            }
            if (code !in 200..299) {
                throw SyncException(msg("Ошибка получения uploadUrl: HTTP $code $text", "Upload URL error: HTTP $code $text"))
            }
            JSONObject(text).optString("uploadUrl", "").trim().ifEmpty {
                throw SyncException(msg("Сервер не вернул uploadUrl", "Server did not return uploadUrl"))
            }
        } ?: return null

        // Direct PUT to S3 presigned URL without Authorization header
        val s3PutReq = Request.Builder()
            .url(uploadUrl)
            .header("Content-Type", "application/zip")
            .put(zipBytes.toRequestBody("application/zip".toMediaType()))
            .build()
        client.newCall(s3PutReq).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw SyncException(msg("Ошибка прямой загрузки в хранилище: HTTP ${resp.code}", "Direct storage upload failed: HTTP ${resp.code}"))
            }
        }

        val filesJson = JSONObject()
        for ((name, info) in snapshot.files) {
            filesJson.put(
                name,
                JSONObject()
                    .put("sha256", info.sha256.lowercase())
                    .put("size", info.size)
                    .put("mtimeMs", info.mtimeMs)
            )
        }
        val commitBody = JSONObject()
            .put("device", prefs.deviceName)
            .put("bundleSha256", snapshot.bundleSha256)
            .put("files", filesJson)
            .put("force", force)
        if (!expectedSha256.isNullOrBlank()) {
            commitBody.put("expectedSha256", expectedSha256)
        }
        val commitReq = Request.Builder()
            .url("${prefs.serverUrl}/api/saves/commit")
            .header("Authorization", "Bearer ${prefs.token}")
            .post(commitBody.toString().toRequestBody("application/json".toMediaType()))
            .build()

        return executeWithRetry(commitReq) { body, code ->
            val text = body.string()
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code == 409) {
                val serverMeta = try {
                    parseMetaJson(JSONObject(text).getJSONObject("serverMeta").toString())
                } catch (_: Throwable) {
                    CloudMeta(exists = false)
                }
                throw ConflictException(msg("Конфликт версий в облаке", "Cloud version conflict"), serverMeta)
            }
            if (code !in 200..299) {
                throw SyncException(msg("Ошибка фиксации загрузки: HTTP $code $text", "Commit error: HTTP $code $text"))
            }
            parseMetaJson(text)
        }
    }

    suspend fun uploadZip(
        zipBytes: ByteArray,
        snapshot: LocalSnapshot,
        expectedSha256: String? = null,
        force: Boolean = false,
    ): CloudMeta = withContext(Dispatchers.IO) {
        ensureConfigured()
        if (zipBytes.size > maxZipBytes) {
            throw SyncException(
                msg(
                    "Архив сейвов превышает лимит 25 МБ (${zipBytes.size} байт)",
                    "Save archive exceeds the 25 MB limit (${zipBytes.size} bytes)"
                )
            )
        }

        if (zipBytes.size > directUploadLimitBytes) {
            val presigned = tryUploadPresigned(zipBytes, snapshot, expectedSha256, force)
            if (presigned != null) return@withContext presigned
        }

        val filesJson = JSONObject()
        for ((name, info) in snapshot.files) {
            val obj = JSONObject()
            obj.put("sha256", info.sha256.lowercase())
            obj.put("size", info.size)
            obj.put("mtimeMs", info.mtimeMs)
            filesJson.put(name, obj)
        }
        val filesMetaB64 = Base64.encodeToString(
            filesJson.toString().toByteArray(Charsets.UTF_8),
            Base64.NO_WRAP
        )
        val encodedDevice = URLEncoder.encode(prefs.deviceName, "UTF-8").replace("+", "%20")

        val builder = Request.Builder()
            .url("${prefs.serverUrl}/api/saves")
            .header("Authorization", "Bearer ${prefs.token}")
            .header("Content-Type", "application/zip")
            .header("X-Device-Name", encodedDevice)
            .header("X-Bundle-Sha256", snapshot.bundleSha256)
            .header("X-Files-Meta", filesMetaB64)
            .put(zipBytes.toRequestBody("application/zip".toMediaType()))

        if (!expectedSha256.isNullOrBlank()) {
            builder.header("X-Expected-Sha256", expectedSha256)
        }
        if (force) {
            builder.header("X-Force", "true")
        }

        val directRes = executeWithRetry(builder.build()) { body, code ->
            val text = body.string()
            if (code == 413) return@executeWithRetry null
            if (code == 401) throw SyncException(msg("Неверный токен доступа (401)", "Invalid access token (401)"))
            if (code == 409) {
                val serverMeta = try {
                    val obj = JSONObject(text)
                    parseMetaJson(obj.getJSONObject("serverMeta").toString())
                } catch (_: Throwable) {
                    CloudMeta(exists = false)
                }
                throw ConflictException(msg("Конфликт версий в облаке", "Cloud version conflict"), serverMeta)
            }
            if (code !in 200..299) throw SyncException(msg("Ошибка загрузки: HTTP $code $text", "Upload error: HTTP $code $text"))
            parseMetaJson(text)
        }

        if (directRes != null) return@withContext directRes
        tryUploadPresigned(zipBytes, snapshot, expectedSha256, force)
            ?: throw SyncException(
                msg(
                    "Сервер отклонил большой файл (413) и не поддерживает presigned upload",
                    "Server rejected large archive (413) and does not support presigned upload"
                )
            )
    }

    fun scanLocalViaShizuku(service: ISaveFileService): LocalSnapshot {
        val baseDir = prefs.baseDataDir
        var savesDir = service.findSavesDir(baseDir) ?: ""
        if (savesDir.isEmpty()) {
            savesDir = "$baseDir/saves"
        }
        val raw = service.listSavFilesJson(savesDir) ?: "[]"
        val arr = JSONArray(raw)
        val files = linkedMapOf<String, SaveFileInfo>()
        for (i in 0 until arr.length()) {
            val obj = arr.getJSONObject(i)
            val name = obj.getString("name")
            files[name] = SaveFileInfo(
                name = name,
                sha256 = obj.getString("sha256").lowercase(),
                size = obj.getLong("size"),
                mtimeMs = obj.getLong("mtimeMs"),
            )
        }
        val bundleSha = SyncHash.computeBundleSha256(files)
        return LocalSnapshot(savesDir = savesDir, files = files, bundleSha256 = bundleSha)
    }

    suspend fun performPull(
        service: ISaveFileService,
        savesDir: String,
        cloudMeta: CloudMeta? = null,
    ): LocalSnapshot = withContext(Dispatchers.IO) {
        val meta = cloudMeta ?: getMeta()
        if (!meta.exists) throw SyncException(msg("В облаке пока нет сохранений", "No saves in cloud yet"))

        val zipBytes = downloadZip()
        val staging = getStagingDir("pull")
        clearDir(staging)

        val extracted = mutableListOf<File>()
        ZipInputStream(ByteArrayInputStream(zipBytes)).use { zis ->
            while (true) {
                val entry: ZipEntry = zis.nextEntry ?: break
                if (entry.isDirectory) continue
                val cleanName = entry.name.replace("\\", "/")
                if (cleanName.contains("/") || cleanName.contains("..")) {
                    throw SyncException(msg("Недопустимый путь в архиве: ${entry.name}", "Invalid archive path: ${entry.name}"))
                }
                if (!cleanName.lowercase().endsWith(".sav")) continue

                val outFile = File(staging, cleanName)
                FileOutputStream(outFile).use { fos ->
                    zis.copyTo(fos)
                }
                extracted.add(outFile)
                zis.closeEntry()
            }
        }

        if (extracted.isEmpty()) {
            throw SyncException(msg("В скачанном архиве нет файлов *.sav", "Archive contains no *.sav files"))
        }

        for (f in extracted) {
            val (ok, reason) = validateSqliteFile(f)
            if (!ok) {
                clearDir(staging)
                throw SyncException(msg("Скачанный сейв повреждён: $reason", "Downloaded save is corrupted: $reason"))
            }
        }

        val copied = service.copyStagingToSaves(staging.absolutePath, savesDir)
        clearDir(staging)
        if (!copied) {
            throw SyncException(
                msg(
                    "Не удалось записать сохранения в $savesDir через Shizuku",
                    "Failed to write saves to $savesDir via Shizuku"
                )
            )
        }

        val updated = scanLocalViaShizuku(service)
        prefs.lastSyncedBundleSha256 = updated.bundleSha256
        prefs.lastSyncAtMs = System.currentTimeMillis()
        updated
    }

    suspend fun performPush(
        service: ISaveFileService,
        savesDir: String,
        expectedSha256: String? = null,
        force: Boolean = false,
    ): Pair<LocalSnapshot, CloudMeta> = withContext(Dispatchers.IO) {
        val staging = getStagingDir("push")
        clearDir(staging)

        val copied = service.copySavesToStaging(savesDir, staging.absolutePath)
        if (!copied) {
            clearDir(staging)
            throw SyncException(
                msg(
                    "Не удалось скопировать сохранения из $savesDir через Shizuku",
                    "Failed to copy saves from $savesDir via Shizuku"
                )
            )
        }

        val savFiles = staging.listFiles()
            ?.filter { it.isFile && it.name.lowercase().endsWith(".sav") }
            ?.sortedBy { it.name }
            ?: emptyList()

        if (savFiles.isEmpty()) {
            clearDir(staging)
            throw SyncException(msg("В папке сохранений нет файлов *.sav", "No *.sav files in saves folder"))
        }

        val filesMap = linkedMapOf<String, SaveFileInfo>()
        for (f in savFiles) {
            val (ok, reason) = validateSqliteFile(f)
            if (!ok) {
                clearDir(staging)
                throw SyncException(msg("Проверка целостности не пройдена: $reason", "Integrity check failed: $reason"))
            }
            filesMap[f.name] = SaveFileInfo(
                name = f.name,
                sha256 = SyncHash.sha256File(f),
                size = f.length(),
                mtimeMs = f.lastModified(),
            )
        }

        val snapshot = LocalSnapshot(
            savesDir = savesDir,
            files = filesMap,
            bundleSha256 = SyncHash.computeBundleSha256(filesMap),
        )

        val baos = ByteArrayOutputStream()
        ZipOutputStream(baos).use { zos ->
            zos.setLevel(Deflater.DEFAULT_COMPRESSION)
            for (f in savFiles) {
                val entry = ZipEntry(f.name)
                zos.putNextEntry(entry)
                FileInputStream(f).use { fis -> fis.copyTo(zos) }
                zos.closeEntry()
            }
        }
        val zipBytes = baos.toByteArray()
        clearDir(staging)

        val serverMeta = uploadZip(zipBytes, snapshot, expectedSha256, force)
        prefs.lastSyncedBundleSha256 = snapshot.bundleSha256
        prefs.lastSyncAtMs = System.currentTimeMillis()
        snapshot to serverMeta
    }

    fun validateSqliteFile(file: File): Pair<Boolean, String> {
        if (!file.exists() || !file.isFile) return false to msg("Файл не найден: ${file.name}", "File not found: ${file.name}")
        if (file.length() < 100L) return false to msg("Файл слишком мал: ${file.name}", "File is too small: ${file.name}")

        val header = ByteArray(16)
        FileInputStream(file).use { fis ->
            val read = fis.read(header)
            if (read != 16 || !header.contentEquals(sqliteHeader)) {
                return false to msg("Неверный заголовок SQLite 3: ${file.name}", "Invalid SQLite 3 header: ${file.name}")
            }
        }

        return try {
            val db = SQLiteDatabase.openDatabase(
                file.absolutePath,
                null,
                SQLiteDatabase.OPEN_READONLY or SQLiteDatabase.NO_LOCALIZED_COLLATORS
            )
            try {
                db.rawQuery("PRAGMA quick_check", null).use { cursor ->
                    if (cursor.moveToFirst()) {
                        val res = cursor.getString(0) ?: ""
                        if (res.equals("ok", ignoreCase = true)) {
                            true to "ok"
                        } else {
                            false to "PRAGMA quick_check=$res (${file.name})"
                        }
                    } else {
                        false to msg("Пустой ответ quick_check (${file.name})", "Empty quick_check response (${file.name})")
                    }
                }
            } finally {
                db.close()
            }
        } catch (t: Throwable) {
            false to msg("Ошибка SQLite ${file.name}: ${t.message}", "SQLite error ${file.name}: ${t.message}")
        }
    }

    private fun parseMetaJson(raw: String): CloudMeta {
        val obj = JSONObject(raw)
        val exists = obj.optBoolean("exists", false)
        if (!exists) return CloudMeta(exists = false)
        val filesObj = obj.optJSONObject("files") ?: JSONObject()
        val files = linkedMapOf<String, SaveFileInfo>()
        val keys = filesObj.keys()
        while (keys.hasNext()) {
            val name = keys.next()
            val f = filesObj.getJSONObject(name)
            files[name] = SaveFileInfo(
                name = name,
                sha256 = f.optString("sha256", "").lowercase(),
                size = f.optLong("size", 0L),
                mtimeMs = f.optLong("mtimeMs", 0L),
            )
        }
        return CloudMeta(
            exists = true,
            updatedAt = obj.optString("updatedAt", ""),
            updatedAtMs = obj.optLong("updatedAtMs", 0L),
            device = obj.optString("device", "Unknown"),
            bundleSha256 = obj.optString("bundleSha256", "").lowercase(),
            files = files,
        )
    }

    private fun ensureConfigured() {
        if (!prefs.isConfigured()) {
            throw SyncException(msg("Не указан URL сервера или токен профиля", "Server URL or profile token is missing"))
        }
    }

    private fun <T> executeWithRetry(
        request: Request,
        handler: (ResponseBody, Int) -> T,
    ): T {
        var lastErr: Throwable? = null
        for (attempt in 0..2) {
            try {
                client.newCall(request).execute().use { resp ->
                    if (resp.code in listOf(502, 503, 504) && attempt < 2) {
                        Thread.sleep(700L * (attempt + 1))
                        return@use
                    }
                    return handler(resp.body ?: "".toResponseBody(null), resp.code)
                }
            } catch (e: SyncException) {
                throw e
            } catch (e: ConflictException) {
                throw e
            } catch (t: Throwable) {
                lastErr = t
                if (attempt < 2) {
                    Thread.sleep(700L * (attempt + 1))
                } else {
                    throw SyncException(msg("Ошибка сети: ${t.message}", "Network error: ${t.message}"), t)
                }
            }
        }
        throw SyncException(msg("Ошибка сети: ${lastErr?.message}", "Network error: ${lastErr?.message}"), lastErr)
    }
}
