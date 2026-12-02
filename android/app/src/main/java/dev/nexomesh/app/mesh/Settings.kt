package dev.nexomesh.app.mesh

import android.content.Context
import android.os.Build

/** Preferencias del usuario (no secretas). */
class Settings(ctx: Context) {
    private val p = ctx.getSharedPreferences("nexomesh", Context.MODE_PRIVATE)

    var nodeName: String
        get() = p.getString("name", null) ?: "${Build.MANUFACTURER.replaceFirstChar { it.uppercase() }} ${Build.MODEL}"
        set(v) = p.edit().putString("name", v.take(40)).apply()
    /** Patrones de audífonos BT, p.ej. "JBL". Cada uno genera la capacidad audio.bt:<patrón>. */
    var btPatterns: List<String>
        get() = (p.getString("bt", "JBL") ?: "JBL").split(",").map { it.trim() }.filter { it.isNotEmpty() }
        set(v) = p.edit().putString("bt", v.joinToString(",")).apply()
    /** Si este teléfono es el vinculado al reloj Xiaomi (Mi Fitness / Zepp Life). */
    var watchLinked: Boolean
        get() = p.getBoolean("watch", false)
        set(v) = p.edit().putBoolean("watch", v).apply()
    var staticPeers: List<String>
        get() = (p.getString("peers", "") ?: "").split(",").map { it.trim() }.filter { it.isNotEmpty() }
        set(v) = p.edit().putString("peers", v.joinToString(",")).apply()
    var clipboardClearS: Int
        get() = p.getInt("clip", 30)
        set(v) = p.edit().putInt("clip", v).apply()
}
