package dev.nexomesh.protocol

import kotlinx.serialization.json.*
import kotlin.math.abs

/** Sobre firmado + cifrado (PROTOCOL.md §2). */
object Envelope {
    const val MAX_SKEW_MS = 60_000L

    fun seal(meshId: String, meshKey: ByteArray, id: Identity, inner: JsonObject,
             ts: Long = nowMs(), nonce: ByteArray = Crypto.random(12)): JsonObject {
        val tkey = Crypto.hkdf(meshKey, Crypto.TRANSPORT_INFO)
        val hdr = buildJsonObject { put("v", 1); put("mesh", meshId); put("from", id.nodeId); put("ts", ts) }
        val ct = Crypto.aesEncrypt(tkey, nonce, Canonical.encode(inner), Canonical.encode(hdr))
        val body = JsonObject(hdr + mapOf("nonce" to JsonPrimitive(b64e(nonce)), "ct" to JsonPrimitive(b64e(ct))))
        return JsonObject(body + ("sig" to JsonPrimitive(b64e(id.sign(Canonical.encode(body))))))
    }

    /** Valida (malla, ventana temporal, miembro, firma, AES-GCM) y devuelve el inner. */
    fun open(env: JsonObject, meshId: String, meshKey: ByteArray, pubkeyOf: (String) -> ByteArray?,
             now: Long = nowMs()): JsonObject {
        try {
            if (env.long("v") != 1L || env.str("mesh") != meshId) throw ProtocolException("malla/versión desconocida")
            val ts = env.long("ts") ?: throw ProtocolException("sin ts")
            if (abs(now - ts) > MAX_SKEW_MS) throw ProtocolException("sobre fuera de ventana temporal")
            val from = env.str("from")!!
            val pub = pubkeyOf(from) ?: throw ProtocolException("emisor no es miembro confiable")
            val body = JsonObject(env.filterKeys { it in setOf("v", "mesh", "from", "ts", "nonce", "ct") })
            if (!Crypto.verify(pub, b64d(env.str("sig")!!), Canonical.encode(body))) throw ProtocolException("firma inválida")
            val hdr = JsonObject(env.filterKeys { it in setOf("v", "mesh", "from", "ts") })
            val tkey = Crypto.hkdf(meshKey, Crypto.TRANSPORT_INFO)
            val plain = Crypto.aesDecrypt(tkey, b64d(env.str("nonce")!!), b64d(env.str("ct")!!), Canonical.encode(hdr))
            return Json.parseToJsonElement(plain.toString(Charsets.UTF_8)).jsonObject
        } catch (e: ProtocolException) { throw e
        } catch (e: Exception) { throw ProtocolException("sobre malformado: ${e.message}") }
    }
}
