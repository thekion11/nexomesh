package dev.nexomesh.app.device

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.BatteryManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import android.view.KeyEvent
import androidx.core.app.NotificationCompat
import dev.nexomesh.app.R
import dev.nexomesh.protocol.Battery
import java.net.Inet4Address
import java.net.NetworkInterface

/** Todo lo que el nodo Android hace con el hardware del teléfono. */
class DeviceBridge(private val ctx: Context) {
    private val audio = ctx.getSystemService(AudioManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var player: MediaPlayer? = null

    companion object {
        const val CH_SERVICE = "mesh"
        const val CH_WATCH = "watch"
        const val CH_INFO = "info"
        val MEDIA_ACTIONS = setOf("play_pause", "next", "prev", "stop", "vol_up", "vol_down", "mute")
    }

    fun createChannels() {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CH_SERVICE, "Servicio de malla", NotificationManager.IMPORTANCE_MIN))
        // Importancia ALTA: Mi Fitness / Zepp Life solo reenvían al reloj las notificaciones visibles
        nm.createNotificationChannel(NotificationChannel(CH_WATCH, "Avisos para el reloj", NotificationManager.IMPORTANCE_HIGH))
        nm.createNotificationChannel(NotificationChannel(CH_INFO, "Avisos de NexoMesh", NotificationManager.IMPORTANCE_DEFAULT))
    }

    // ---------- Audio Bluetooth (JBL) ----------
    /** Salidas de audio Bluetooth conectadas AHORA (no requiere permiso BLUETOOTH_CONNECT). */
    fun connectedBtAudio(): List<String> {
        val bt = mutableSetOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP)
        if (Build.VERSION.SDK_INT >= 31) { bt += AudioDeviceInfo.TYPE_BLE_HEADSET; bt += AudioDeviceInfo.TYPE_BLE_SPEAKER }
        return audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
            .filter { it.type in bt }.map { it.productName.toString() }.filter { it.isNotBlank() }.distinct()
    }

    fun battery(): Battery? {
        val i = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED)) ?: return null
        val level = i.getIntExtra(BatteryManager.EXTRA_LEVEL, -1); val scale = i.getIntExtra(BatteryManager.EXTRA_SCALE, 100)
        if (level < 0) return null
        return Battery(level * 100 / scale, i.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0)
    }

    // ---------- Control multimedia ----------
    fun mediaKey(action: String, steps: Int = 1) {
        require(action in MEDIA_ACTIONS) { "acción desconocida: $action" }
        val n = steps.coerceIn(1, 25)
        when (action) {
            "vol_up" -> repeat(n) { audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI) }
            "vol_down" -> repeat(n) { audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI) }
            "mute" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI)
            else -> {
                val code = mapOf("play_pause" to KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE, "next" to KeyEvent.KEYCODE_MEDIA_NEXT,
                    "prev" to KeyEvent.KEYCODE_MEDIA_PREVIOUS, "stop" to KeyEvent.KEYCODE_MEDIA_STOP).getValue(action)
                // Llega a la sesión multimedia activa (Spotify, YouTube Music...) sin permisos especiales
                audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
                audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
            }
        }
    }

    fun setVolume(level: Int): Int {
        val max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        audio.setStreamVolume(AudioManager.STREAM_MUSIC, (level.coerceIn(0, 100) * max + 50) / 100, AudioManager.FLAG_SHOW_UI)
        return level.coerceIn(0, 100)
    }

    fun volumePct(): Int = audio.getStreamVolume(AudioManager.STREAM_MUSIC) * 100 / audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)

    // ---------- Reproductor (media.play: stream HTTP del nodo propietario) ----------
    fun play(url: String) {
        require(url.startsWith("http://") || url.startsWith("https://")) { "solo URLs http(s)" }
        main.post {
            player?.release()
            player = MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                setDataSource(url)
                setOnPreparedListener { it.start() }
                setOnCompletionListener { it.release(); if (player === it) player = null }
                prepareAsync()
            }
        }
    }

    fun stop() = main.post { player?.release(); player = null }

    // ---------- Portapapeles ----------
    fun clipboard(text: String, clearAfterS: Int) {
        main.post {
            val cm = ctx.getSystemService(ClipboardManager::class.java)
            val clip = ClipData.newPlainText("NexoMesh", text)
            // Oculta el contenido en la vista previa del portapapeles de Android 13+
            clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
            cm.setPrimaryClip(clip)
            if (clearAfterS > 0) main.postDelayed({ runCatching { cm.clearPrimaryClip() } }, clearAfterS * 1000L)
        }
    }

    // ---------- Notificaciones ----------
    private var notifId = 100
    fun notify(title: String, body: String, forWatch: Boolean) {
        val n = NotificationCompat.Builder(ctx, if (forWatch) CH_WATCH else CH_INFO)
            .setSmallIcon(R.drawable.ic_stat_nexo).setContentTitle(title.take(120)).setContentText(body.take(500))
            .setStyle(NotificationCompat.BigTextStyle().bigText(body.take(500)))
            .setPriority(if (forWatch) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_DEFAULT)
            .setAutoCancel(true).build()
        ctx.getSystemService(NotificationManager::class.java).notify(notifId++, n)
    }

    // ---------- Red ----------
    data class Iface(val name: String, val ip: String, val broadcast: String?, val tailscale: Boolean)

    fun ipv4(): List<Iface> = runCatching {
        NetworkInterface.getNetworkInterfaces().toList().filter { it.isUp && !it.isLoopback }.flatMap { ni ->
            ni.interfaceAddresses.mapNotNull { ia ->
                val a = ia.address as? Inet4Address ?: return@mapNotNull null
                val ip = a.hostAddress ?: return@mapNotNull null
                if (ip.startsWith("169.254.")) return@mapNotNull null
                val parts = ip.split(".").map { it.toInt() }
                val ts = parts[0] == 100 && parts[1] in 64..127
                Iface(ni.name, ip, ia.broadcast?.hostAddress, ts)
            }
        }
    }.getOrDefault(emptyList())
}
