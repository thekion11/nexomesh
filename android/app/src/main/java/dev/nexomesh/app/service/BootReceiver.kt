package dev.nexomesh.app.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** Arranca el nodo al encender el teléfono o tras actualizar la app. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            val p = ctx.getSharedPreferences("nexomesh", Context.MODE_PRIVATE)
            if (p.getBoolean("autostart", true)) runCatching { MeshService.start(ctx) }
        }
    }
}
