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
import androidx.core.content.ContextCompat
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

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { /* optional */ }

    private val shizukuPermissionListener = Shizuku.OnRequestPermissionResultListener { _, grantResult ->
        runOnUiThread {
            updateShizukuUi()
            if (grantResult == PackageManager.PERMISSION_GRANTED) {
                log("Доступ Shizuku получен")
                refreshStatus()
            } else {
                log("Доступ Shizuku отклонён")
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
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        prefs = SyncPrefs(this)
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

    private fun updateShizukuUi() {
        when {
            !shizukuManager.isShizukuRunning() -> {
                binding.shizukuStatus.text = "Shizuku: не запущен"
                binding.shizukuBtn.text = "Открыть Shizuku"
                binding.shizukuBtn.isEnabled = true
            }
            !shizukuManager.hasPermission() -> {
                binding.shizukuStatus.text = "Shizuku: нужно разрешение"
                binding.shizukuBtn.text = "Выдать доступ"
                binding.shizukuBtn.isEnabled = true
            }
            else -> {
                binding.shizukuStatus.text = "Shizuku: подключён ✓"
                binding.shizukuBtn.text = "Готово"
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
                log("Приложение Shizuku не установлено")
            }
        } else if (!shizukuManager.hasPermission()) {
            shizukuManager.requestPermission()
        }
    }

    private suspend fun ensureToken(): Boolean {
        if (prefs.token.isNotBlank()) return true
        binding.statusText.text = "Создание личного профиля..."
        return try {
            syncEngine.registerAccount()
            log("Создан личный профиль синхронизации — ключи не нужны!")
            true
        } catch (t: Throwable) {
            binding.statusText.text = "Ошибка регистрации: ${t.message}"
            log("ОШИБКА: ${t.message}")
            false
        }
    }

    private fun onPairClicked() {
        AlertDialog.Builder(this)
            .setTitle("Связать с ПК")
            .setMessage("Синхронизация без ввода ключей — выберите действие:")
            .setPositiveButton("Ввести код с ПК") { _, _ -> showClaimCodeDialog() }
            .setNeutralButton("Показать код (для ПК)") { _, _ -> showCreateCodeDialog() }
            .setNegativeButton("Отмена", null)
            .show()
    }

    private fun showClaimCodeDialog() {
        val input = EditText(this).apply {
            hint = "Например: 482 915"
            inputType = InputType.TYPE_CLASS_NUMBER
            setPadding(48, 32, 48, 24)
        }
        AlertDialog.Builder(this)
            .setTitle("Введите 6-значный код с ПК")
            .setView(input)
            .setPositiveButton("Связать") { _, _ ->
                val raw = input.text?.toString() ?: ""
                lifecycleScope.launch {
                    try {
                        binding.statusText.text = "Привязка к ПК..."
                        syncEngine.claimPairCode(raw)
                        log("Телефон успешно связан с облачным профилем!")
                        Toast.makeText(this@MainActivity, "Связано! Готово к синхронизации.", Toast.LENGTH_SHORT).show()
                        refreshAfterAction()
                    } catch (t: Throwable) {
                        binding.statusText.text = "Ошибка: ${t.message}"
                        log("ОШИБКА привязки: ${t.message}")
                    }
                }
            }
            .setNegativeButton("Отмена", null)
            .show()
    }

    private fun showCreateCodeDialog() {
        lifecycleScope.launch {
            if (!ensureToken()) return@launch
            try {
                binding.statusText.text = "Генерация кода..."
                val (code, _) = syncEngine.createPairCode()
                val formatted = if (code.length == 6) "${code.substring(0, 3)} ${code.substring(3)}" else code
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("pair_code", code))
                binding.statusText.text = "Код создан (скопирован)"
                AlertDialog.Builder(this@MainActivity)
                    .setTitle("Код для привязки ПК")
                    .setMessage("Введите на ПК (кнопка «Связать устройство»):\n\n        $formatted\n\nКод скопирован и действует 10 минут.")
                    .setPositiveButton("OK", null)
                    .show()
            } catch (t: Throwable) {
                binding.statusText.text = "Ошибка: ${t.message}"
                log("ОШИБКА: ${t.message}")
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
                        val names = local.files.keys.sorted().joinToString(", ").ifEmpty { "нет *.sav" }
                        binding.localInfo.text =
                            "Локально: $names\nПуть: ${local.savesDir}\nSHA: ${local.bundleSha256.take(10)}…"
                    }
                }
                if (ensureToken()) {
                    binding.statusText.text = "Проверка облака..."
                    val meta = syncEngine.getMeta()
                    if (meta.exists) {
                        binding.cloudInfo.text =
                            "Облако: ${meta.device} • ${syncEngine.formatTimestamp(meta.updatedAtMs)}\nSHA: ${meta.bundleSha256.take(10)}…"
                        binding.statusText.text = "Подключено к облаку"
                    } else {
                        binding.cloudInfo.text = "Облако: пока пусто"
                        binding.statusText.text = "Готово (облако пустое)"
                    }
                }
            } catch (t: Throwable) {
                binding.statusText.text = "Ошибка: ${t.message}"
                log("ОШИБКА: ${t.message}")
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
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException("Не удалось подключиться к Shizuku")
                val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                binding.statusText.text = "Скачивание сейва..."
                log("Скачивание сейва из облака...")
                val updated = syncEngine.performPull(svc, local.savesDir)
                log("Скачано и проверено: ${updated.bundleSha256.take(10)}…")
                binding.statusText.text = "Сохранение скачано"
                refreshAfterAction()
            } catch (t: Throwable) {
                binding.statusText.text = "Ошибка: ${t.message}"
                log("ОШИБКА: ${t.message}")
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
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException("Не удалось подключиться к Shizuku")
                val local = withContext(Dispatchers.IO) { syncEngine.scanLocalViaShizuku(svc) }
                binding.statusText.text = "Загрузка сейва..."
                log("Загрузка сейва в облако...")
                val (pushed, _) = syncEngine.performPush(svc, local.savesDir, force = true)
                log("Загружено: ${pushed.bundleSha256.take(10)}…")
                binding.statusText.text = "Сохранение загружено"
                refreshAfterAction()
            } catch (t: Throwable) {
                binding.statusText.text = "Ошибка: ${t.message}"
                log("ОШИБКА: ${t.message}")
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
                val svc = shizukuManager.ensureConnected() ?: throw IllegalStateException("Не удалось подключиться к Shizuku")
                binding.statusText.text = "Синхронизация перед запуском..."
                log("Проверка локальных и облачных сохранений...")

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
                        log("Сохранения уже синхронизированы")
                    }
                    PreLaunchAction.DOWNLOAD -> {
                        log("Скачивание свежего сохранения из облака...")
                        val updated = syncEngine.performPull(svc, local.savesDir, cloud)
                        preSha = updated.bundleSha256
                        log("Скачано и проверено (SQLite OK)")
                    }
                    PreLaunchAction.UPLOAD -> {
                        log("Загрузка локального сохранения в облако...")
                        try {
                            val expected = if (cloud.exists) cloud.bundleSha256 else null
                            val (pushed, _) = syncEngine.performPush(svc, local.savesDir, expectedSha256 = expected)
                            preSha = pushed.bundleSha256
                            log("Локальный сейв загружен")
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

                binding.statusText.text = "Запуск Mewgenics..."
                log("Запуск ${prefs.gamePackage}...")
                val intent = packageManager.getLaunchIntentForPackage(prefs.gamePackage)
                if (intent != null) {
                    startActivity(intent)
                } else {
                    val ok = withContext(Dispatchers.IO) { svc.launchPackage(prefs.gamePackage) }
                    if (!ok) throw IllegalStateException("Не удалось запустить пакет ${prefs.gamePackage}")
                }
            } catch (t: Throwable) {
                binding.statusText.text = "Ошибка: ${t.message}"
                log("ОШИБКА: ${t.message}")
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
                log("Скачивание облачной версии...")
                val updated = syncEngine.performPull(svc, local.savesDir, cloud)
                updated.bundleSha256 to false
            }
            "upload" -> {
                log("Загрузка локальной версии (перезапись)...")
                val (pushed, _) = syncEngine.performPush(svc, local.savesDir, force = true)
                pushed.bundleSha256 to false
            }
            else -> {
                log("Запуск без синхронизации")
                local.bundleSha256 to true
            }
        }
    }

    private suspend fun showConflictDialog(local: LocalSnapshot, cloud: CloudMeta): String =
        suspendCancellableCoroutine { cont ->
            val localFiles = local.files.keys.sorted().joinToString(", ").ifEmpty { "нет файлов" }
            val cloudFiles = cloud.files.keys.sorted().joinToString(", ").ifEmpty { "нет файлов" }
            val message = buildString {
                appendLine("Локальная и облачная версии отличаются.")
                appendLine()
                appendLine("Локально (телефон):")
                appendLine("  Изменён: ${syncEngine.formatTimestamp(local.latestMtimeMs())}")
                appendLine("  Файлы: $localFiles")
                appendLine("  SHA: ${local.bundleSha256.take(10)}…")
                appendLine()
                appendLine("Облако (${cloud.device}):")
                appendLine("  Обновлён: ${syncEngine.formatTimestamp(cloud.updatedAtMs)}")
                appendLine("  Файлы: $cloudFiles")
                appendLine("  SHA: ${cloud.bundleSha256.take(10)}…")
            }

            AlertDialog.Builder(this)
                .setTitle("Конфликт сохранений")
                .setMessage(message)
                .setCancelable(false)
                .setPositiveButton("Скачать с облака") { _, _ ->
                    if (cont.isActive) cont.resume("download")
                }
                .setNeutralButton("Загрузить локальный") { _, _ ->
                    if (cont.isActive) cont.resume("upload")
                }
                .setNegativeButton("Без синка") { _, _ ->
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
            log("Сначала запустите Shizuku")
            binding.statusText.text = "Shizuku не запущен"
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
