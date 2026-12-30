package com.mewgenics.sync.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.content.res.Configuration
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.mewgenics.sync.MainActivity
import com.mewgenics.sync.R
import com.mewgenics.sync.shizuku.ShizukuManager
import com.mewgenics.sync.sync.ConflictException
import com.mewgenics.sync.sync.SyncEngine
import com.mewgenics.sync.sync.SyncPrefs
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.util.Locale

class GameMonitorService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private lateinit var prefs: SyncPrefs
    private lateinit var shizukuManager: ShizukuManager
    private lateinit var syncEngine: SyncEngine
    private var monitorJob: Job? = null

    private var savesDir: String = ""
    private var lastUploadedSha: String = ""
    private var skipAutoUpload: Boolean = false

    private fun locCtx(): Context {
        val cfg = Configuration(resources.configuration)
        cfg.setLocale(Locale.forLanguageTag(prefs.languageCode))
        return createConfigurationContext(cfg)
    }

    private fun str(resId: Int, vararg args: Any): String =
        if (args.isEmpty()) locCtx().getString(resId) else locCtx().getString(resId, *args)

    override fun onCreate() {
        super.onCreate()
        prefs = SyncPrefs(this)
        shizukuManager = ShizukuManager(this)
        syncEngine = SyncEngine(this, prefs)
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopMonitoring()
                return START_NOT_STICKY
            }
            ACTION_UPLOAD_NOW -> {
                scope.launch {
                    uploadIfChanged(force = true, reason = str(R.string.reason_manual))
                }
                return START_STICKY
            }
        }

        savesDir = intent?.getStringExtra(EXTRA_SAVES_DIR) ?: ""
        lastUploadedSha = intent?.getStringExtra(EXTRA_PRE_SHA) ?: prefs.lastSyncedBundleSha256
        skipAutoUpload = intent?.getBooleanExtra(EXTRA_SKIP_AUTO_UPLOAD, false) ?: false

        val notification = buildNotification(str(R.string.notif_tracking, prefs.gamePackage))
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_ID, notification)
        }

        startLoop()
        return START_STICKY
    }

    private fun startLoop() {
        monitorJob?.cancel()
        monitorJob = scope.launch {
            var sawRunning = false
            var launchWaitCycles = 0
            val pkg = prefs.gamePackage
            val exitReason = str(R.string.reason_exit)
            val bgReason = str(R.string.reason_background)

            while (isActive) {
                delay(3000L)
                val svc = shizukuManager.ensureConnected(5000L) ?: continue
                if (savesDir.isEmpty()) {
                    savesDir = svc.findSavesDir(prefs.baseDataDir) ?: ""
                }

                val running = svc.isPackageRunning(pkg)
                if (running) {
                    sawRunning = true
                    val inForeground = svc.isPackageInForeground(pkg)
                    if (!inForeground && !skipAutoUpload && savesDir.isNotEmpty()) {
                        delay(2000L)
                        uploadIfChanged(force = false, reason = bgReason)
                    }
                } else if (sawRunning) {
                    updateNotification(str(R.string.notif_game_closed_checking))
                    delay(1500L)
                    if (!skipAutoUpload) {
                        uploadIfChanged(force = false, reason = exitReason)
                    } else {
                        postFinalNotification(str(R.string.notif_game_closed_skipped))
                    }
                    stopMonitoring()
                    return@launch
                } else {
                    launchWaitCycles++
                    if (launchWaitCycles > 20) {
                        stopMonitoring()
                        return@launch
                    }
                }
            }
        }
    }

    private suspend fun uploadIfChanged(force: Boolean, reason: String) {
        val isExit = reason == str(R.string.reason_exit)
        val svc = shizukuManager.ensureConnected(8000L)
        if (svc == null) {
            updateNotification(str(R.string.notif_shizuku_unavailable))
            return
        }
        try {
            val snap = syncEngine.scanLocalViaShizuku(svc)
            if (savesDir.isEmpty()) savesDir = snap.savesDir
            if (snap.files.isEmpty()) return

            if (!force && snap.bundleSha256 == lastUploadedSha) {
                if (isExit) {
                    postFinalNotification(str(R.string.notif_unchanged))
                }
                return
            }

            updateNotification(str(R.string.notif_verifying_upload, reason))
            val expected = lastUploadedSha.ifBlank { null }
            val (pushedSnap, _) = syncEngine.performPush(
                svc,
                savesDir,
                expectedSha256 = if (force) null else expected,
                force = force,
            )
            lastUploadedSha = pushedSnap.bundleSha256
            val msg = str(R.string.notif_uploaded_reason, reason)
            if (isExit) {
                postFinalNotification(msg)
            } else {
                updateNotification(msg)
            }
        } catch (_: ConflictException) {
            postFinalNotification(str(R.string.notif_conflict))
        } catch (t: Throwable) {
            val msg = str(R.string.notif_upload_error, t.message ?: "")
            if (isExit) {
                postFinalNotification(msg)
            } else {
                updateNotification(msg)
            }
        }
    }

    private fun stopMonitoring() {
        monitorJob?.cancel()
        shizukuManager.unbind()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        monitorJob?.cancel()
        scope.cancel()
        shizukuManager.unbind()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            val ch = NotificationChannel(
                CHANNEL_ID,
                str(R.string.notif_channel_name),
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = str(R.string.notif_channel_desc)
            }
            nm.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val uploadIntent = PendingIntent.getService(
            this, 1,
            Intent(this, GameMonitorService::class.java).apply { action = ACTION_UPLOAD_NOW },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = PendingIntent.getService(
            this, 2,
            Intent(this, GameMonitorService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_sync_notif)
            .setContentTitle(str(R.string.app_name))
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(openIntent)
            .addAction(0, str(R.string.notif_action_upload), uploadIntent)
            .addAction(0, str(R.string.notif_action_stop), stopIntent)
            .build()
    }

    private fun updateNotification(text: String) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIF_ID, buildNotification(text))
    }

    private fun postFinalNotification(text: String) {
        val openIntent = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val nm = getSystemService(NotificationManager::class.java)
        val notif = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_sync_notif)
            .setContentTitle(str(R.string.app_name))
            .setContentText(text)
            .setAutoCancel(true)
            .setContentIntent(openIntent)
            .build()
        nm.notify(FINAL_NOTIF_ID, notif)
    }

    companion object {
        private const val CHANNEL_ID = "mewgenics_sync_monitor"
        private const val NOTIF_ID = 101
        private const val FINAL_NOTIF_ID = 102
        const val ACTION_STOP = "com.mewgenics.sync.ACTION_STOP"
        const val ACTION_UPLOAD_NOW = "com.mewgenics.sync.ACTION_UPLOAD_NOW"
        const val EXTRA_SAVES_DIR = "extra_saves_dir"
        const val EXTRA_PRE_SHA = "extra_pre_sha"
        const val EXTRA_SKIP_AUTO_UPLOAD = "extra_skip_auto_upload"

        fun start(context: Context, savesDir: String, preSha: String, skipAutoUpload: Boolean) {
            val intent = Intent(context, GameMonitorService::class.java).apply {
                putExtra(EXTRA_SAVES_DIR, savesDir)
                putExtra(EXTRA_PRE_SHA, preSha)
                putExtra(EXTRA_SKIP_AUTO_UPLOAD, skipAutoUpload)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }
}
