package com.mewgenics.sync

import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.os.LocaleListCompat
import com.mewgenics.sync.databinding.ActivitySettingsBinding
import com.mewgenics.sync.sync.SyncPrefs

class SettingsActivity : AppCompatActivity() {

    private lateinit var binding: ActivitySettingsBinding
    private lateinit var prefs: SyncPrefs
    private var selectedPreset: String = SyncPrefs.PRESET_GLOBAL
    private var selectedCustomLang: String = "ru"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivitySettingsBinding.inflate(layoutInflater)
        setContentView(binding.root)

        prefs = SyncPrefs(this)
        selectedPreset = prefs.serverPreset
        selectedCustomLang = prefs.customLanguage

        when (selectedPreset) {
            SyncPrefs.PRESET_RU -> binding.presetToggleGroup.check(R.id.settingsPresetRu)
            SyncPrefs.PRESET_CUSTOM -> binding.presetToggleGroup.check(R.id.settingsPresetCustom)
            else -> binding.presetToggleGroup.check(R.id.settingsPresetGlobal)
        }
        binding.customLangToggleGroup.check(
            if (selectedCustomLang == "en") R.id.btnLangEn else R.id.btnLangRu
        )

        binding.presetToggleGroup.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            selectedPreset = when (checkedId) {
                R.id.settingsPresetRu -> SyncPrefs.PRESET_RU
                R.id.settingsPresetCustom -> SyncPrefs.PRESET_CUSTOM
                else -> SyncPrefs.PRESET_GLOBAL
            }
            updateServerFieldsUi()
        }

        binding.customLangToggleGroup.addOnButtonCheckedListener { _, checkedId, isChecked ->
            if (!isChecked) return@addOnButtonCheckedListener
            selectedCustomLang = if (checkedId == R.id.btnLangEn) "en" else "ru"
        }

        binding.deviceNameInput.setText(prefs.deviceName)
        binding.packageInput.setText(prefs.gamePackage)
        binding.baseDirInput.setText(prefs.baseDataDir)
        binding.autoLaunchSwitch.isChecked = prefs.autoLaunch
        updateServerFieldsUi()

        binding.saveBtn.setOnClickListener {
            prefs.serverPreset = selectedPreset
            prefs.customLanguage = selectedCustomLang
            val enteredUrl = binding.serverUrlInput.text?.toString()?.trim()?.trimEnd('/') ?: ""
            when (selectedPreset) {
                SyncPrefs.PRESET_RU -> if (SyncPrefs.YANDEX_SERVER_URL.isEmpty()) prefs.yandexServerUrl = enteredUrl
                SyncPrefs.PRESET_CUSTOM -> prefs.customServerUrl = enteredUrl
                else -> {}
            }
            prefs.token = binding.tokenInput.text?.toString() ?: ""
            prefs.deviceName = binding.deviceNameInput.text?.toString() ?: ""
            prefs.gamePackage = binding.packageInput.text?.toString() ?: SyncPrefs.DEFAULT_PACKAGE
            prefs.baseDataDir = binding.baseDirInput.text?.toString() ?: SyncPrefs.DEFAULT_BASE_DIR
            prefs.autoLaunch = binding.autoLaunchSwitch.isChecked

            AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(prefs.languageCode))
            Toast.makeText(this, R.string.settings_saved, Toast.LENGTH_SHORT).show()
            finish()
        }

        binding.cancelBtn.setOnClickListener { finish() }
    }

    private fun updateServerFieldsUi() {
        val oldPreset = prefs.serverPreset
        prefs.serverPreset = selectedPreset
        val curToken = prefs.token
        prefs.serverPreset = oldPreset

        binding.tokenInput.setText(curToken)
        when (selectedPreset) {
            SyncPrefs.PRESET_GLOBAL -> {
                binding.serverUrlInput.setText(SyncPrefs.GLOBAL_SERVER_URL)
                binding.serverUrlInput.isEnabled = false
                binding.customLangToggleGroup.isEnabled = false
            }
            SyncPrefs.PRESET_RU -> {
                binding.serverUrlInput.setText(prefs.yandexServerUrl.ifEmpty { SyncPrefs.YANDEX_SERVER_URL })
                binding.serverUrlInput.isEnabled = SyncPrefs.YANDEX_SERVER_URL.isEmpty()
                binding.customLangToggleGroup.isEnabled = false
            }
            else -> {
                binding.serverUrlInput.setText(prefs.customServerUrl)
                binding.serverUrlInput.isEnabled = true
                binding.customLangToggleGroup.isEnabled = true
            }
        }
    }
}
