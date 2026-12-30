package com.mewgenics.sync

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.widget.EditText
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.ContextCompat
import androidx.core.os.LocaleListCompat
import androidx.lifecycle.lifecycleScope
import com.mewgenics.sync.databinding.ActivityMainBinding
import com.mewgenics.sync.service.GameMonitorService
import com.mewgenics.sync.shizuku.ShizukuManager
import com.mewgenics.sync.sync.CloudMeta
import com.mewgenics.sync.sync.ConflictException
import com.mewgenics.sync.sync.LocalSnapshot
import com.mewgenics.sync.sync.PreLaunchAction
import com.mewgenics.sync.sync.SyncEngine
import com.mewgenics.sync.sync.SyncHash
import com.mewgenics.sync.sync.SyncPrefs
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import rikka.shizuku.Shizuku
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.coroutines.resume

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var prefs: SyncPrefs
    private lateinit var shizukuManager: ShizukuManager
    private lateinit var syncEngine: SyncEngine

    private var autoLaunchAttempted = false
    private var busy = false
    private var ignoreToggle = false

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { /* optional */ }

    private val shizukuPermissionListener = Shizuku.OnRequestPermissionResultListener { _, grantResult ->
        runOnUiThread {
            updateShizukuUi()
            if (grantResult == PackageManager.PERMISSION_GRANTED) {
                log(getString(R.string.shizuku_granted_log))
                refreshStatus()
            } else {
                log(getString(R.string.shizuku_denied_log))
            }
        }
    }

    private val shizukuBinderListener = Shizuku.OnBinderReceivedListener {
        runOnUiThread {
            updateShizukuUi()
            refreshStatus()
        }
    }

    private val shizukuBinderDeadListener = Shizuku.OnBinderDeadListener {
        runOnUiThread { updateShizukuUi() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        prefs = SyncPrefs(this)
        applyAppLocale(prefs.languageCode)
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        shizukuManager = ShizukuManager(this)
        syncEngine = SyncEngine(this, prefs)

        Shizuku.addRequestPermissionResultListener(shizukuPermissionListener)
        Shizuku.addBinderReceivedListenerSticky(shizukuBinderListener)
        Shizuku.addBinderDeadListener(shizukuBinderDeadListener)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED
            ) {
                notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }

        syncToggleFromPrefs()
        binding.serverToggleGroup.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked || ignoreToggle) return@addOnButtonCheckedListener
            val targetPreset = when (checkedId) {
                R.id.btnPresetRu -> SyncPrefs.PRESET_RU
                R.id.btnPresetGlobal -> SyncPrefs.PRESET_GLOBAL
                else -> return@addOnButtonCheckedListener
            }
            if (prefs.serverPreset != targetPreset) {
                prefs.serverPreset = targetPreset
                val changedLocale = applyAppLocale(prefs.languageCode)
                if (!changedLocale) {
                    refreshStatus()
                }
            }
        }

        binding.playBtn.setOnClickListener { onPlayClicked() }
        binding.pullBtn.setOnClickListener { onPullClicked() }
        binding.pushBtn.setOnClickListener { onPushClicked() }
        binding.pairBtn.setOnClickListener { onPairClicked() }
        binding.settingsBtn.setOnClickListener {
            startActivity(Intent(this, SettingsActivity::class.java))
        }
        binding.shizukuBtn.setOnClickListener { onShizukuActionClicked() }
        binding.refreshBtn.setOnClickListener { refreshStatus() }

        updateShizukuUi()
        refreshStatus()
    }

    override fun onResume() {
        super.onResume()
        applyAppLocale(prefs.languageCode)
        syncToggleFromPrefs()
        updateShizukuUi()
        if (!autoLaunchAttempted && prefs.autoLaunch && prefs.isConfigured() && shizukuManager.hasPermission()) {
            autoLaunchAttempted = true
            onPlayClicked()
        }
    }

    override fun onDestroy() {
        Shizuku.removeRequestPermissionResultListener(shizukuPermissionListener)
        Shizuku.removeBinderReceivedListener(shizukuBinderListener)
        Shizuku.removeBinderDeadListener(shizukuBinderDeadListener)
        shizukuManager.unbind()
        super.onDestroy()
    }

    private fun applyAppLocale(langCode: String): Boolean {
        val current = AppCompatDelegate.getApplicationLocales().toLanguageTags()
        if (current == langCode) return false
        AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(langCode))
        return true
    }

    private fun syncToggleFromPrefs() {
        ignoreToggle = true
        when (prefs.serverPreset) {
            SyncPrefs.PRESET_RU -> binding.serverToggleGroup.check(R.id.btnPresetRu)
            SyncPrefs.PRESET_GLOBAL -> binding.serverToggleGroup.check(R.id.btnPresetGlobal)
            else -> binding.serverToggleGroup.clearChecked()
        }
        ignoreToggle = false
    }

    private fun updateShizukuUi() {
        when {
            !shizukuManager.isShizukuRunning() -> {
                binding.shizukuStatus.text = getString(R.string.shizuku_not_running)
                binding.shizukuBtn.text = getString(R.string.btn_open_shizuku)
                binding.shizukuBtn.isEnabled = true
            }
            !shizukuManager.hasPermission() -> {
                binding.shizukuStatus.text = getString(R.string.shizuku_need_perm)
                binding.shizukuBtn.text = getString(R.string.btn_grant_shizuku)
                binding.shizukuBtn.isEnabled = true
            }
            else -> {
                binding.shizukuStatus.text = getString(R.string.shizuku_connected)
                binding.shizukuBtn.text = getString(R.string.btn_ready)
                binding.shizukuBtn.isEnabled = false
            }
        }
    }

    private fun onShizukuActionClicked() {
        if (!shizukuManager.isShizukuRunning()) {
            val launch = packageManager.getLaunchIntentForPackage("moe.shizuku.privileged.api")
            if (launch != null) {
                startActivity(launch)
            } else {
                log(getString(R.string.shizuku_not_installed))
            }
        } else if (!shizukuManager.hasPermission()) {
            shizukuManager.requestPermission()
        }
    }

    private fun ensureServerConfiguredUi(): Boolean {
        if (prefs.isServerConfigured()) return true
        val msgRes = if (prefs.serverPreset == SyncPrefs.PRESET_RU) {
            R.string.status_yandex_not_set
        } else {
            R.string.status_server_not_set
        }
        binding.statusText.text = getString(msgRes)
        binding.cloudInfo.text = getString(R.string.cloud_unchecked)
        return false
    }

    private suspend fun ensureToken(): Boolean {
        if (!ensureServerConfiguredUi()) return false
        if (prefs.token.isNotBlank()) return true
        binding.statusText.text = getString(R.string.status_creating_profile)
        return try {
            syncEngine.registerAccount()
            log(getString(R.string.log_profile_created))
            true
        } catch (t: Throwable) {
            binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
            log(getString(R.string.log_error_fmt, t.message ?: ""))
            false
        }
    }

    private fun onPairClicked() {
        if (!ensureServerConfiguredUi()) return
        AlertDialog.Builder(this)
            .setTitle(R.string.pair_dialog_title)
            .setMessage(R.string.pair_dialog_msg)
            .setPositiveButton(R.string.pair_enter_code_btn) { _, _ -> showClaimCodeDialog() }
            .setNeutralButton(R.string.pair_show_code_btn) { _, _ -> showCreateCodeDialog() }
            .setNegativeButton(R.string.btn_cancel, null)
            .show()
    }

    private fun showClaimCodeDialog() {
        val input = EditText(this).apply {
            hint = getString(R.string.pair_claim_hint)
            inputType = InputType.TYPE_CLASS_NUMBER
            setPadding(48, 32, 48, 24)
        }
        AlertDialog.Builder(this)
            .setTitle(R.string.pair_claim_title)
            .setView(input)
            .setPositiveButton(R.string.btn_pair) { _, _ ->
                val raw = input.text?.toString() ?: ""
                lifecycleScope.launch {
                    try {
                        binding.statusText.text = getString(R.string.status_linking)
                        syncEngine.claimPairCode(raw)
                        log(getString(R.string.log_paired))
                        Toast.makeText(this@MainActivity, R.string.pair_claim_ok, Toast.LENGTH_SHORT).show()
                        refreshAfterAction()
                    } catch (t: Throwable) {
                        binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                        log(getString(R.string.log_pair_error_fmt, t.message ?: ""))
                    }
                }
            }
            .setNegativeButton(R.string.btn_cancel, null)
            .show()
    }

    private fun showCreateCodeDialog() {
        lifecycleScope.launch {
            if (!ensureToken()) return@launch
            try {
                binding.statusText.text = getString(R.string.status_generating_code)
                val (code, _) = syncEngine.createPairCode()
                val formatted = if (code.length == 6) "${code.substring(0, 3)} ${code.substring(3)}" else code
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("pair_code", code))
                binding.statusText.text = getString(R.string.status_code_copied)
                AlertDialog.Builder(this@MainActivity)
                    .setTitle(R.string.pair_create_title)
                    .setMessage(getString(R.string.pair_create_msg, formatted))
                    .setPositiveButton(R.string.btn_ok, null)
                    .show()
            } catch (t: Throwable) {
                binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                log(getString(R.string.log_error_fmt, t.message ?: ""))
            }
        }
    }

    private fun refreshStatus() {
        if (busy) return
        setBusy(true)
        lifecycleScope.launch {
            try {
                if (shizukuManager.hasPermission()) {
                    val svc = shizukuManager.ensureConnected(8000L)
                    if (svc != null) {
                        val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                        val names = local.files.keys.sorted().joinToString(", ").ifEmpty { getString(R.string.local_no_files) }
                        binding.localInfo.text = getString(R.string.local_info_fmt, names, local.savesDir, local.bundleSha256.take(10))
                    }
                }
                if (ensureToken()) {
                    binding.statusText.text = getString(R.string.status_checking_cloud)
                    val meta = syncEngine.getMeta()
                    if (meta.exists) {
                        binding.cloudInfo.text = getString(
                            R.string.cloud_info_fmt,
                            meta.device,
                            syncEngine.formatTimestamp(meta.updatedAtMs),
                            meta.bundleSha256.take(10)
                        )
                        binding.statusText.text = getString(R.string.status_connected)
                    } else {
                        binding.cloudInfo.text = getString(R.string.cloud_empty)
                        binding.statusText.text = getString(R.string.status_empty_cloud)
                    }
                }
            } catch (t: Throwable) {
                binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                log(getString(R.string.log_error_fmt, t.message ?: ""))
            } finally {
                setBusy(false)
            }
        }
    }

    private fun onPullClicked() {
        if (!ensureShizukuReady()) return
        setBusy(true)
        lifecycleScope.launch {
            try {
                if (!ensureToken()) return@launch
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException(getString(R.string.err_shizuku_connect))
                val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                binding.statusText.text = getString(R.string.status_downloading)
                log(getString(R.string.log_pull_start))
                val updated = syncEngine.performPull(svc, local.savesDir)
                log(getString(R.string.log_pull_done, updated.bundleSha256.take(10)))
                binding.statusText.text = getString(R.string.status_downloaded)
                refreshAfterAction()
            } catch (t: Throwable) {
                binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                log(getString(R.string.log_error_fmt, t.message ?: ""))
            } finally {
                setBusy(false)
            }
        }
    }

    private fun onPushClicked() {
        if (!ensureShizukuReady()) return
        setBusy(true)
        lifecycleScope.launch {
            try {
                if (!ensureToken()) return@launch
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException(getString(R.string.err_shizuku_connect))
                val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                binding.statusText.text = getString(R.string.status_uploading)
                log(getString(R.string.log_push_start))
                val (pushed, _) = syncEngine.performPush(svc, local.savesDir, force = true)
                log(getString(R.string.log_push_done, pushed.bundleSha256.take(10)))
                binding.statusText.text = getString(R.string.status_uploaded)
                refreshAfterAction()
            } catch (t: Throwable) {
                binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                log(getString(R.string.log_error_fmt, t.message ?: ""))
            } finally {
                setBusy(false)
            }
        }
    }

    private fun onPlayClicked() {
        if (!ensureShizukuReady()) return
        setBusy(true)
        lifecycleScope.launch {
            try {
                if (!ensureToken()) return@launch
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException(getString(R.string.err_shizuku_connect))
                binding.statusText.text = getString(R.string.status_sync_before_play)
                log(getString(R.string.log_checking))

                val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                val cloud = syncEngine.getMeta()
                val action = SyncHash.decidePreLaunchAction(local, cloud, prefs.lastSyncedBundleSha256)

                var preSha = local.bundleSha256
                var skipAutoUpload = false

                when (action) {
                    PreLaunchAction.NOOP -> {
                        if (cloud.exists && local.files.isNotEmpty()) {
                            prefs.lastSyncedBundleSha256 = local.bundleSha256
                        }
                        log(getString(R.string.log_already_synced))
                    }
                    PreLaunchAction.DOWNLOAD -> {
                        log(getString(R.string.log_downloading_fresh))
                        val updated = syncEngine.performPull(svc, local.savesDir, cloud)
                        preSha = updated.bundleSha256
                        log(getString(R.string.log_downloaded_ok))
                    }
                    PreLaunchAction.UPLOAD -> {
                        log(getString(R.string.log_uploading_local))
                        try {
                            val expected = if (cloud.exists) cloud.bundleSha256 else null
                            val (pushed, _) = syncEngine.performPush(svc, local.savesDir, expectedSha256 = expected)
                            preSha = pushed.bundleSha256
                            log(getString(R.string.log_uploaded_local))
                        } catch (ce: ConflictException) {
                            val choice = showConflictDialog(local, ce.serverMeta)
                            val pair = applyConflictChoice(svc, local, ce.serverMeta, choice)
                            preSha = pair.first
                            skipAutoUpload = pair.second
                        }
                    }
                    PreLaunchAction.CONFLICT -> {
                        val choice = showConflictDialog(local, cloud)
                        val pair = applyConflictChoice(svc, local, cloud, choice)
                        preSha = pair.first
                        skipAutoUpload = pair.second
                    }
                }

                GameMonitorService.start(this@MainActivity, local.savesDir, preSha, skipAutoUpload)

                binding.statusText.text = getString(R.string.status_launching)
                log(getString(R.string.log_launching_pkg, prefs.gamePackage))
                val intent = packageManager.getLaunchIntentForPackage(prefs.gamePackage)
                if (intent != null) {
                    startActivity(intent)
                } else {
                    val ok = withContext(Dispatchers.IO) { svc.launchPackage(prefs.gamePackage) }
                    if (!ok) throw IllegalStateException(getString(R.string.err_launch_pkg, prefs.gamePackage))
                }
            } catch (t: Throwable) {
                binding.statusText.text = getString(R.string.status_error_fmt, t.message ?: "")
                log(getString(R.string.log_error_fmt, t.message ?: ""))
            } finally {
                setBusy(false)
            }
        }
    }

    private suspend fun applyConflictChoice(
        svc: com.mewgenics.sync.ISaveFileService,
        local: LocalSnapshot,
        cloud: CloudMeta,
        choice: String,
    ): Pair<String, Boolean> {
        return when (choice) {
            "download" -> {
                log(getString(R.string.log_downloading_cloud))
                val updated = syncEngine.performPull(svc, local.savesDir, cloud)
                updated.bundleSha256 to false
            }
            "upload" -> {
                log(getString(R.string.log_uploading_overwrite))
                val (pushed, _) = syncEngine.performPush(svc, local.savesDir, force = true)
                pushed.bundleSha256 to false
            }
            else -> {
                log(getString(R.string.log_launch_skip))
                local.bundleSha256 to true
            }
        }
    }

    private suspend fun showConflictDialog(local: LocalSnapshot, cloud: CloudMeta): String =
        suspendCancellableCoroutine { cont ->
            val localFiles = local.files.keys.sorted().joinToString(", ").ifEmpty { getString(R.string.no_files) }
            val cloudFiles = cloud.files.keys.sorted().joinToString(", ").ifEmpty { getString(R.string.no_files) }
            val message = getString(
                R.string.conflict_msg_fmt,
                syncEngine.formatTimestamp(local.latestMtimeMs()),
                localFiles,
                local.bundleSha256.take(10),
                cloud.device,
                syncEngine.formatTimestamp(cloud.updatedAtMs),
                cloudFiles,
                cloud.bundleSha256.take(10),
            )

            AlertDialog.Builder(this)
                .setTitle(R.string.conflict_title)
                .setMessage(message)
                .setCancelable(false)
                .setPositiveButton(R.string.conflict_download) { _, _ ->
                    if (cont.isActive) cont.resume("download")
                }
                .setNeutralButton(R.string.conflict_upload) { _, _ ->
                    if (cont.isActive) cont.resume("upload")
                }
                .setNegativeButton(R.string.conflict_skip) { _, _ ->
                    if (cont.isActive) cont.resume("skip")
                }
                .show()
        }

    private fun refreshAfterAction() {
        busy = false
        refreshStatus()
    }

    private fun ensureShizukuReady(): Boolean {
        if (!shizukuManager.isShizukuRunning()) {
            log(getString(R.string.shizuku_start_first))
            binding.statusText.text = getString(R.string.shizuku_not_running)
            return false
        }
        if (!shizukuManager.hasPermission()) {
            shizukuManager.requestPermission()
            return false
        }
        return true
    }

    private fun setBusy(isBusy: Boolean) {
        busy = isBusy
        binding.playBtn.isEnabled = !isBusy
        binding.pullBtn.isEnabled = !isBusy
        binding.pushBtn.isEnabled = !isBusy
        binding.refreshBtn.isEnabled = !isBusy
    }

    private fun log(text: String) {
        val stamp = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        val prev = binding.logText.text?.toString() ?: ""
        val next = if (prev.isEmpty()) "[$stamp] $text" else "$prev\n[$stamp] $text"
        binding.logText.text = next
    }
}
