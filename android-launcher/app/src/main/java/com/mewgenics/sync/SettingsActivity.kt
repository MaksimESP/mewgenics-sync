package com.mewgenics.sync

import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.mewgenics.sync.databinding.ActivitySettingsBinding
import com.mewgenics.sync.sync.SyncPrefs

class SettingsActivity : AppCompatActivity() {

    private lateinit var binding: ActivitySettingsBinding
    private lateinit var prefs: SyncPrefs

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivitySettingsBinding.inflate(layoutInflater)
        setContentView(binding.root)

        prefs = SyncPrefs(this)

        binding.serverUrlInput.setText(prefs.serverUrl)
        binding.tokenInput.setText(prefs.token)
        binding.deviceNameInput.setText(prefs.deviceName)
        binding.packageInput.setText(prefs.gamePackage)
        binding.baseDirInput.setText(prefs.baseDataDir)
        binding.autoLaunchSwitch.isChecked = prefs.autoLaunch

        binding.saveBtn.setOnClickListener {
            prefs.serverUrl = binding.serverUrlInput.text?.toString() ?: ""
            prefs.token = binding.tokenInput.text?.toString() ?: ""
            prefs.deviceName = binding.deviceNameInput.text?.toString() ?: ""
            prefs.gamePackage = binding.packageInput.text?.toString() ?: SyncPrefs.DEFAULT_PACKAGE
            prefs.baseDataDir = binding.baseDirInput.text?.toString() ?: SyncPrefs.DEFAULT_BASE_DIR
            prefs.autoLaunch = binding.autoLaunchSwitch.isChecked
            Toast.makeText(this, "Настройки сохранены", Toast.LENGTH_SHORT).show()
            finish()
        }

        binding.cancelBtn.setOnClickListener { finish() }
    }
}
