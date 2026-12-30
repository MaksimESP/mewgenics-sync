package com.mewgenics.sync.sync

import android.content.Context
import android.os.Build
import java.util.Locale

class SyncPrefs(context: Context) {
    private val prefs = context.getSharedPreferences("mewgenics_sync_prefs", Context.MODE_PRIVATE)

    init {
        migrateLegacyPrefsIfNeeded()
    }

    private fun migrateLegacyPrefsIfNeeded() {
        if (prefs.contains("server_preset")) return
        val hasLegacy = prefs.contains("server_url") || prefs.contains("token") || prefs.contains("last_synced_bundle_sha256")
        if (!hasLegacy) {
            val defaultPreset = if (Locale.getDefault().language.equals("ru", ignoreCase = true)) PRESET_RU else PRESET_GLOBAL
            prefs.edit().putString("server_preset", defaultPreset).apply()
            return
        }
        val legacyUrl = (prefs.getString("server_url", null) ?: GLOBAL_SERVER_URL).trim().trimEnd('/')
        val legacyToken = (prefs.getString("token", "") ?: "").trim()
        val legacySha = prefs.getString("last_synced_bundle_sha256", "") ?: ""

        val detectedPreset = when {
            legacyUrl.isEmpty() || legacyUrl == GLOBAL_SERVER_URL || legacyUrl.contains("vercel.app") -> PRESET_GLOBAL
            legacyUrl.contains("apigw.yandexcloud.net") -> PRESET_RU
            else -> PRESET_CUSTOM
        }

        val editor = prefs.edit().putString("server_preset", detectedPreset)
        if (detectedPreset == PRESET_RU && legacyUrl.isNotEmpty()) {
            editor.putString("yandex_server_url", legacyUrl)
        } else if (detectedPreset == PRESET_CUSTOM && legacyUrl.isNotEmpty()) {
            editor.putString("custom_server_url", legacyUrl)
        }
        if (legacyToken.isNotEmpty()) {
            editor.putString("token_$detectedPreset", legacyToken)
        }
        if (legacySha.isNotEmpty()) {
            editor.putString("last_sha_$detectedPreset", legacySha)
        }
        editor.apply()
    }

    var serverPreset: String
        get() {
            val v = prefs.getString("server_preset", PRESET_GLOBAL) ?: PRESET_GLOBAL
            return if (v == PRESET_RU || v == PRESET_GLOBAL || v == PRESET_CUSTOM) v else PRESET_GLOBAL
        }
        set(value) {
            val clean = if (value == PRESET_RU || value == PRESET_GLOBAL || value == PRESET_CUSTOM) value else PRESET_GLOBAL
            prefs.edit().putString("server_preset", clean).apply()
        }

    var yandexServerUrl: String
        get() = (prefs.getString("yandex_server_url", "") ?: "").trim().trimEnd('/')
        set(value) = prefs.edit().putString("yandex_server_url", value.trim().trimEnd('/')).apply()

    var customServerUrl: String
        get() = (prefs.getString("custom_server_url", "") ?: "").trim().trimEnd('/')
        set(value) = prefs.edit().putString("custom_server_url", value.trim().trimEnd('/')).apply()

    var customLanguage: String
        get() = if (prefs.getString("custom_language", "ru") == "en") "en" else "ru"
        set(value) = prefs.edit().putString("custom_language", if (value == "en") "en" else "ru").apply()

    val languageCode: String
        get() = when (serverPreset) {
            PRESET_RU -> "ru"
            PRESET_GLOBAL -> "en"
            else -> customLanguage
        }

    var serverUrl: String
        get() = when (serverPreset) {
            PRESET_RU -> yandexServerUrl.ifEmpty { YANDEX_SERVER_URL }
            PRESET_CUSTOM -> customServerUrl
            else -> GLOBAL_SERVER_URL
        }
        set(value) {
            val clean = value.trim().trimEnd('/')
            when (serverPreset) {
                PRESET_RU -> if (YANDEX_SERVER_URL.isEmpty()) yandexServerUrl = clean
                PRESET_CUSTOM -> customServerUrl = clean
                else -> {}
            }
        }

    var token: String
        get() = (prefs.getString("token_$serverPreset", "") ?: "").trim()
        set(value) = prefs.edit().putString("token_$serverPreset", value.trim()).apply()

    var lastSyncedBundleSha256: String
        get() = prefs.getString("last_sha_$serverPreset", "") ?: ""
        set(value) = prefs.edit().putString("last_sha_$serverPreset", value).apply()

    var deviceName: String
        get() = (prefs.getString("device_name", null) ?: "Android (${Build.MODEL})").trim()
        set(value) = prefs.edit().putString("device_name", value.trim().ifEmpty { "Android" }).apply()

    var gamePackage: String
        get() = (prefs.getString("game_package", DEFAULT_PACKAGE) ?: DEFAULT_PACKAGE).trim()
        set(value) = prefs.edit().putString("game_package", value.trim().ifEmpty { DEFAULT_PACKAGE }).apply()

    var baseDataDir: String
        get() = (prefs.getString("base_data_dir", DEFAULT_BASE_DIR) ?: DEFAULT_BASE_DIR).trim()
        set(value) = prefs.edit().putString("base_data_dir", value.trim().ifEmpty { DEFAULT_BASE_DIR }).apply()

    var autoLaunch: Boolean
        get() = prefs.getBoolean("auto_launch", false)
        set(value) = prefs.edit().putBoolean("auto_launch", value).apply()

    var lastSyncAtMs: Long
        get() = prefs.getLong("last_sync_at_ms_$serverPreset", 0L)
        set(value) = prefs.edit().putLong("last_sync_at_ms_$serverPreset", value).apply()

    fun isServerConfigured(): Boolean = serverUrl.isNotBlank()

    fun isConfigured(): Boolean = serverUrl.isNotBlank() && token.isNotBlank()

    companion object {
        const val PRESET_RU = "ru"
        const val PRESET_GLOBAL = "global"
        const val PRESET_CUSTOM = "custom"

        const val GLOBAL_SERVER_URL = "https://mewgenics-sync.vercel.app"
        const val YANDEX_SERVER_URL = "https://d5dh2ghaacbbgbdso33o.sive1a5y.apigw.yandexcloud.net"
        const val DEFAULT_SERVER_URL = GLOBAL_SERVER_URL

        const val DEFAULT_PACKAGE = "ch.plum.mewgenics"
        const val DEFAULT_BASE_DIR = "/storage/emulated/0/Android/data/ch.plum.mewgenics"
    }
}
