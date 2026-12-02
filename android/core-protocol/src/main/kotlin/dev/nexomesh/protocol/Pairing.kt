package dev.nexomesh.protocol

import kotlinx.serialization.json.*
import java.net.URI
import java.net.URLDecoder

/** Emparejamiento como invitado (PROTOCOL.md §7). */
object Pairing {
    fun normalize(code: String): String =
        code.uppercase().replace("-", "").replace(" ", "").replace('O', '0').replace('I', '1').replace('L', '1')

    fun pairKey(code: String, pid: String): ByteArray = Crypto.scrypt(normalize(code), "nexopair:$pid".toByteArray())

    data class Qr(val pid: String, val code: String, val hosts: List<String>, val port: Int)

    fun parseQr(uri: String): Qr {
        val q = URI(uri.trim()).rawQuery.split("&").associate {
            val (k, v) = it.split("=", limit = 2) + listOf("")
            k to URLDecoder.decode(v, "UTF-8")
        }
        return Qr(q["pid"]!!, q["c"]!!, q["h"].orEmpty().split(",").filter { it.isNotBlank() }, q["p"]?.toInt() ?: 47801)
    }

    /** Devuelve (pairKey, cuerpo JSON para POST /pair/join). */
    fun buildJoinRequest(code: String, pid: String, id: Identity, name: String, platform: String = "android"): Pair<ByteArray, JsonObject> {
        val key = pairKey(code, pid)
        val info = buildJsonObject {
            put("node_id", id.nodeId); put("pub", b64e(id.pub)); put("name", name)
            put("platform", platform); put("ts", nowMs())
        }
        val nonce = Crypto.random(12)
        val ct = Crypto.aesEncrypt(key, nonce, info.toString().toByteArray(), "join:$pid".toByteArray())
        return key to buildJsonObject { put("pid", pid); put("nonce", b64e(nonce)); put("ct", b64e(ct)) }
    }

    fun openWelcome(key: ByteArray, pid: String, resp: JsonObject): JsonObject {
        val plain = Crypto.aesDecrypt(key, b64d(resp.str("nonce")!!), b64d(resp.str("ct")!!), "welcome:$pid".toByteArray())
        return Json.parseToJsonElement(plain.toString(Charsets.UTF_8)).jsonObject
    }
}
