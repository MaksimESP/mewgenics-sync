package com.mewgenics.sync.shizuku

import android.content.ComponentName
import android.content.Context
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.os.IBinder
import com.mewgenics.sync.BuildConfig
import com.mewgenics.sync.ISaveFileService
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import rikka.shizuku.Shizuku
import kotlin.coroutines.resume

class ShizukuManager(private val context: Context) {

    @Volatile
    private var service: ISaveFileService? = null

    @Volatile
    private var isBound = false

    private val waitCallbacks = mutableListOf<(ISaveFileService?) -> Unit>()

    private val userServiceArgs: Shizuku.UserServiceArgs by lazy {
        Shizuku.UserServiceArgs(ComponentName(context, SaveFileUserService::class.java))
            .daemon(false)
            .processNameSuffix("shizuku_fs")
            .debuggable(BuildConfig.DEBUG)
            .version(BuildConfig.VERSION_CODE)
    }

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            if (binder != null && binder.pingBinder()) {
                service = ISaveFileService.Stub.asInterface(binder)
                isBound = true
                notifyWaiters(service)
            } else {
                service = null
                isBound = false
                notifyWaiters(null)
            }
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            service = null
            isBound = false
        }
    }

    private fun notifyWaiters(svc: ISaveFileService?) {
        val copy: List<(ISaveFileService?) -> Unit>
        synchronized(waitCallbacks) {
            copy = waitCallbacks.toList()
            waitCallbacks.clear()
        }
        copy.forEach { it(svc) }
    }

    fun isShizukuRunning(): Boolean {
        return try {
            Shizuku.pingBinder()
        } catch (_: Throwable) {
            false
        }
    }

    fun hasPermission(): Boolean {
        if (!isShizukuRunning()) return false
        return try {
            Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED
        } catch (_: Throwable) {
            false
        }
    }

    fun requestPermission(requestCode: Int = 1001) {
        if (!isShizukuRunning()) return
        try {
            if (Shizuku.checkSelfPermission() != PackageManager.PERMISSION_GRANTED) {
                Shizuku.requestPermission(requestCode)
            }
        } catch (_: Throwable) {
        }
    }

    suspend fun ensureConnected(timeoutMs: Long = 10_000L): ISaveFileService? {
        if (!hasPermission()) return null
        val existing = service
        if (existing != null && existing.asBinder().pingBinder()) {
            return existing
        }

        return withTimeoutOrNull(timeoutMs) {
            suspendCancellableCoroutine { cont ->
                synchronized(waitCallbacks) {
                    val cur = service
                    if (cur != null && cur.asBinder().pingBinder()) {
                        cont.resume(cur)
                        return@suspendCancellableCoroutine
                    }
                    waitCallbacks.add { svc ->
                        if (cont.isActive) cont.resume(svc)
                    }
                }
                try {
                    Shizuku.bindUserService(userServiceArgs, connection)
                } catch (_: Throwable) {
                    notifyWaiters(null)
                }
            }
        }
    }

    fun unbind() {
        try {
            if (isBound) {
                Shizuku.unbindUserService(userServiceArgs, connection, true)
            }
        } catch (_: Throwable) {
        } finally {
            service = null
            isBound = false
        }
    }
}
