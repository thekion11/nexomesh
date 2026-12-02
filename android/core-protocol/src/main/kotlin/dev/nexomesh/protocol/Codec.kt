package dev.nexomesh.protocol

import kotlinx.serialization.json.*
import java.security.MessageDigest
import java.util.Base64

/** Base64 URL-safe sin relleno (igual que util.b64e/b64d de Python). */
fun b64e(b: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(b)
fun b64d(s: String): ByteArray = Base64.getUrlDecoder().decode(s.trimEnd('='))

fun sha256(b: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(b)
fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }
fun sha256Hex(b: ByteArray): String = sha256(b).hex()

fun nowMs(): Long = System.currentTimeMillis()

/**
 * JSON canónico idéntico a `json.dumps(obj, sort_keys=True, separators=(",",":"), ensure_ascii=False)`.
 * Solo admite enteros (el protocolo no usa números en coma flotante en campos firmados).
 */
object Canonical {
    fun encode(e: JsonElement): ByteArray = StringBuilder().also { write(e, it) }.toString().toByteArray(Charsets.UTF_8)

    private fun write(e: JsonElement, sb: StringBuilder) {
        when (e) {
            is JsonNull -> sb.append("null")
            is JsonObject -> {
                sb.append('{')
                e.keys.sortedWith(::codePointCompare).forEachIndexed { i, k ->
                    if (i > 0) sb.append(',')
                    str(k, sb); sb.append(':'); write(e.getValue(k), sb)
                }
                sb.append('}')
            }
            is JsonArray -> {
                sb.append('[')
                e.forEachIndexed { i, v -> if (i > 0) sb.append(','); write(v, sb) }
                sb.append(']')
            }
            is JsonPrimitive -> when {
                e.isString -> str(e.content, sb)
                e.booleanOrNull != null -> sb.append(if (e.boolean) "true" else "false")
                e.longOrNull != null -> sb.append(e.long)
                else -> throw IllegalArgumentException("número no entero en JSON canónico: ${e.content}")
            }
        }
    }

    private fun codePointCompare(a: String, b: String): Int {
        var i = 0; var j = 0
        while (i < a.length && j < b.length) {
            val ca = a.codePointAt(i); val cb = b.codePointAt(j)
            if (ca != cb) return ca.compareTo(cb)
            i += Character.charCount(ca); j += Character.charCount(cb)
        }
        return (a.length - i).compareTo(b.length - j)
    }

    private fun str(s: String, sb: StringBuilder) {
        sb.append('"')
        for (c in s) {
            when (c) {
                '"' -> sb.append("\\\""); '\\' -> sb.append("\\\\")
                '\n' -> sb.append("\\n"); '\r' -> sb.append("\\r"); '\t' -> sb.append("\\t")
                '\b' -> sb.append("\\b"); '\u000C' -> sb.append("\\f")
                else -> if (c < ' ') sb.append("\\u%04x".format(c.code)) else sb.append(c)
            }
        }
        sb.append('"')
    }
}

fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
fun JsonObject.long(k: String): Long? = (this[k] as? JsonPrimitive)?.longOrNull
fun JsonObject.obj(k: String): JsonObject? = this[k] as? JsonObject
fun JsonObject.arr(k: String): JsonArray? = this[k] as? JsonArray
