package com.mewgenics.sync.sync

import android.content.Context
import android.os.Build

class SyncPrefs(context: Context) {
    private val prefs = context.getSharedPreferences("mewgenics_sync_prefs", Context.MODE_PRIVATE)

    var serverUrl: String
        get() = (prefs.getString("server_url", null) ?: DEFAULT_SERVER_URL).trim().trimEnd('/').ifEmpty { DEFAULT_SERVER_URL }
        set(value) = prefs.edit().putString("server_url", value.trim().trimEnd('/').ifEmpty { DEFAULT_SERVER_URL }).apply()

    var token: String
        get() = (prefs.getString("token", "") ?: "").trim()
        set(value) = prefs.edit().putString("token", value.trim()).apply()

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

    var lastSyncedBundleSha256: String
        get() = prefs.getString("last_synced_bundle_sha256", "") ?: ""
        set(value) = prefs.edit().putString("last_synced_bundle_sha256", value).apply()

    var lastSyncAtMs: Long
        get() = prefs.getLong("last_sync_at_ms", 0L)
        set(value) = prefs.edit().putLong("last_sync_at_ms", value).apply()

    fun isConfigured(): Boolean = serverUrl.isNotBlank() && token.isNotBlank()

    companion object {
        const val DEFAULT_SERVER_URL = "https://mewgenics-sync.vercel.app"
        const val DEFAULT_PACKAGE = "ch.plum.mewgenics"
        const val DEFAULT_BASE_DIR = "/storage/emulated/0/Android/data/ch.plum.mewgenics"
    }
}
