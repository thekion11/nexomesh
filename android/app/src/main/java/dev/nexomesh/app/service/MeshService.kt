package dev.nexomesh.app.service

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import dev.nexomesh.app.NexoApp
import dev.nexomesh.app.R
import dev.nexomesh.app.device.DeviceBridge
import dev.nexomesh.app.ui.MainActivity

/**
 * Servicio en primer plano: mantiene vivo el nodo (UDP + HTTP) con la pantalla apagada.
 * El MulticastLock es imprescindible: sin él Android descarta los broadcasts entrantes.
 */
class MeshService : Service() {
    private var mcast: WifiManager.MulticastLock? = null
    private var wifi: WifiManager.WifiLock? = null

    companion object {
        fun start(ctx: Context) = ContextCompat.startForegroundService(ctx, Intent(ctx, MeshService::class.java))
        fun stop(ctx: Context) = ctx.stopService(Intent(ctx, MeshService::class.java))
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val type = if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE else 0
        ServiceCompat.startForeground(this, 1, notification(), type)
        val wm = applicationContext.getSystemService(WifiManager::class.java)
        if (mcast == null) mcast = wm.createMulticastLock("nexomesh").apply { setReferenceCounted(false); acquire() }
        @Suppress("DEPRECATION")
        if (wifi == null) wifi = wm.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "nexomesh").apply { setReferenceCounted(false); acquire() }
        runCatching { (application as NexoApp).node.start() }
            .onFailure { android.util.Log.e("NexoMesh", "no se pudo iniciar el nodo", it) }
        return START_STICKY
    }

    private fun notification(): Notification {
        val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return NotificationCompat.Builder(this, DeviceBridge.CH_SERVICE)
            .setSmallIcon(R.drawable.ic_stat_nexo).setContentTitle("NexoMesh activo")
            .setContentText("Este teléfono es un nodo de tu malla").setOngoing(true).setContentIntent(pi)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE).build()
    }

    override fun onDestroy() {
        (application as NexoApp).node.stop()
        runCatching { mcast?.release() }; runCatching { wifi?.release() }
        super.onDestroy()
    }
}
