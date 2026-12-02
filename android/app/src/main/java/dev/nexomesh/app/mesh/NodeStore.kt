package dev.nexomesh.app.mesh

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import dev.nexomesh.protocol.*
import kotlinx.serialization.json.*
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Identidad Ed25519 + mesh_key + miembros, cifrados en disco con una clave AES del
 * Android Keystore (no extraíble del dispositivo). Equivale a keystore.py (DPAPI en Windows).
 */
class NodeStore(ctx: Context) {
    private val file = File(ctx.filesDir, "node.dat")
    private val alias = "nexomesh-store"
    private var d: JsonObject

    init {
        d = if (file.exists()) runCatching { load() }.getOrNull() ?: fresh() else fresh()
    }

    val identity: Identity by lazy { Identity(b64d(d.str("seed")!!)) }
    val nodeId get() = identity.nodeId

    private fun fresh(): JsonObject = buildJsonObject {
        put("seed", b64e(Identity.generate().seed)); put("mesh", JsonNull)
    }.also { d = it; save() }

    // ---------- cifrado con Android Keystore ----------
    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(alias, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build())
        }.generateKey()
    }

    private fun load(): JsonObject {
        val raw = file.readBytes()
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw.copyOfRange(0, 12)))
        return Json.parseToJsonElement(c.doFinal(raw.copyOfRange(12, raw.size)).toString(Charsets.UTF_8)).jsonObject
    }

    @Synchronized private fun save() {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, key())
        val tmp = File(file.path + ".tmp")
        tmp.writeBytes(c.iv + c.doFinal(d.toString().toByteArray()))
        tmp.renameTo(file)
    }

    // ---------- malla ----------
    private val mesh get() = d["mesh"] as? JsonObject
    val paired get() = mesh != null
    val meshId get() = mesh?.str("id")
    val meshKey: ByteArray? get() = mesh?.str("key")?.let(::b64d)

    fun members(): Map<String, JsonObject> = mesh?.obj("members")?.mapValues { it.value.jsonObject } ?: emptyMap()
    fun revoked(): List<String> = mesh?.arr("revoked")?.map { it.jsonPrimitive.content } ?: emptyList()
    fun pubkeyOf(nid: String): ByteArray? = members()[nid]?.str("pub")?.let(::b64d)
    fun membersHash() = membersHash(members().keys, revoked())

    @Synchronized private fun setMesh(id: String, key: String, members: Map<String, JsonObject>, revoked: List<String>) {
        d = JsonObject(d + ("mesh" to buildJsonObject {
            put("id", id); put("key", key); put("members", JsonObject(members)); put("revoked", JsonArray(revoked.map(::JsonPrimitive)))
        }))
        save()
    }

    @Synchronized fun joinMesh(welcome: JsonObject, myName: String) {
        val members = welcome.obj("members")!!.mapValues { it.value.jsonObject }.toMutableMap()
        members[nodeId] = buildJsonObject {
            put("pub", b64e(identity.pub)); put("name", myName); put("added", nowMs()); put("platform", "android")
        }
        setMesh(welcome.str("mesh_id")!!, welcome.str("mesh_key")!!, members,
            welcome.arr("revoked")?.map { it.jsonPrimitive.content } ?: emptyList())
    }

    /** Unión tipo 2P-Set, igual que KeyStore.merge_members de Python. */
    @Synchronized fun mergeMembers(incoming: JsonObject, incomingRevoked: List<String>): Boolean {
        val m = mesh ?: return false
        val members = members().toMutableMap(); val revoked = revoked().toMutableList()
        var changed = false
        for (r in incomingRevoked) {
            if (r !in revoked) { revoked += r; changed = true }
            if (members.remove(r) != null) changed = true
        }
        for ((nid, info) in incoming) {
            if (nid in revoked || nid in members) continue
            val pub = (info as? JsonObject)?.str("pub") ?: continue
            if (Crypto.nodeIdFromPub(b64d(pub)) != nid) continue
            members[nid] = info; changed = true
        }
        if (changed) setMesh(m.str("id")!!, m.str("key")!!, members, revoked)
        return changed
    }

    @Synchronized fun leaveMesh() { d = JsonObject(d + ("mesh" to JsonNull)); save() }
}
