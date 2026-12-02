package dev.nexomesh.protocol

import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import java.io.File

/** Contrato con la implementación Python: protocol/test-vectors/v1.json (tools/gen_test_vectors.py). */
class VectorsTest {
    private val v = Json.parseToJsonElement(File(System.getProperty("vectors")).readText()).jsonObject
    private fun s(k: String) = v.str(k)!!
    private fun hex(h: String) = h.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    private val id = Identity(hex(s("ed25519_seed_hex")))
    private val meshKey = hex(s("mesh_key_hex"))

    @Test fun identity() {
        assertEquals(s("ed25519_pub_b64"), b64e(id.pub))
        assertEquals(s("node_id"), id.nodeId)
    }

    @Test fun keyDerivation() {
        assertEquals(s("transport_key_hex"), Crypto.hkdf(meshKey, Crypto.TRANSPORT_INFO).hex())
        assertEquals(s("media_key_hex"), Crypto.hkdf(meshKey, Crypto.MEDIA_INFO).hex())
    }

    @Test fun canonicalJson() {
        val env = v.obj("envelope")!!
        val hdr = JsonObject(env.filterKeys { it in setOf("v", "mesh", "from", "ts") })
        assertEquals(s("aad_canonical"), Canonical.encode(hdr).toString(Charsets.UTF_8))
        val inner = Json.parseToJsonElement(s("inner_canonical"))
        assertEquals(s("inner_canonical"), Canonical.encode(inner).toString(Charsets.UTF_8))
        val tricky = buildJsonObject { put("ñ", "a\"b\\c\n\u0001€"); put("A", 1); put("b", JsonNull); put("t", true) }
        assertEquals("{\"A\":1,\"b\":null,\"t\":true,\"ñ\":\"a\\\"b\\\\c\\n\\u0001€\"}", Canonical.encode(tricky).toString(Charsets.UTF_8))
    }

    @Test fun envelopeByteExact() {
        val ref = v.obj("envelope")!!
        val inner = Json.parseToJsonElement(s("inner_canonical")).jsonObject
        val mine = Envelope.seal(ref.str("mesh")!!, meshKey, id, inner, ts = ref.long("ts")!!, nonce = b64d(ref.str("nonce")!!))
        assertEquals(ref, mine)   // mismo ct y misma firma (Ed25519 es determinista)
        val opened = Envelope.open(ref, ref.str("mesh")!!, meshKey, { if (it == id.nodeId) id.pub else null }, now = ref.long("ts")!!)
        assertEquals(inner, opened)
    }

    @Test fun envelopeRejections() {
        val ref = v.obj("envelope")!!; val mesh = ref.str("mesh")!!; val ts = ref.long("ts")!!
        val lookup: (String) -> ByteArray? = { if (it == id.nodeId) id.pub else null }
        fun rejects(env: JsonObject, now: Long = ts) =
            assertThrows(ProtocolException::class.java) { Envelope.open(env, mesh, meshKey, lookup, now) }
        rejects(ref, now = ts + 61_000)                                                     // caducado
        rejects(JsonObject(ref + ("ct" to JsonPrimitive(ref.str("ct")!!.dropLast(2) + "AA"))))   // manipulado
        assertThrows(ProtocolException::class.java) { Envelope.open(ref, mesh, meshKey, { null }, ts) }  // no miembro
        assertThrows(ProtocolException::class.java) { Envelope.open(ref, mesh, ByteArray(32), lookup, ts) } // otra malla
    }

    @Test fun pairing() {
        val p = v.obj("pairing")!!
        assertEquals(p.str("normalized"), Pairing.normalize(p.str("code_input")!!))
        assertEquals(p.str("pair_key_hex"), Pairing.pairKey(p.str("code_input")!!, p.str("pid")!!).hex())
        val q = Pairing.parseQr("nexomesh://pair?pid=3bc55fb9&c=5K8ZCTJPQN&h=192.168.1.5,100.101.7.3&p=47801")
        assertEquals(listOf("192.168.1.5", "100.101.7.3"), q.hosts); assertEquals("3bc55fb9", q.pid)
    }

    @Test fun routingScoreMatchesPython() {
        assertTrue(capMatches("audio.bt:jbl", "audio.bt")); assertFalse(capMatches("audio.btx", "audio.bt"))
        val t = PeerTable()
        t.update("a".repeat(16), buildJsonObject { put("caps", buildJsonArray { add("audio.bt:jbl") }); put("battery", Battery(90, true).json()) }, "10.0.0.2")
        t.update("b".repeat(16), buildJsonObject { put("caps", buildJsonArray { add("audio.bt:jbl") }); put("battery", Battery(8, false).json()) }, "10.0.0.3")
        assertEquals("a".repeat(16), t.resolve("audio.bt:jbl", emptyList(), null, "self").first())
    }

    /** Genera un sobre firmado por Kotlin para que Python lo verifique (tools/check_interop.py). */
    @Test fun writeInteropEnvelope() {
        val inner = buildJsonObject { put("type", "cmd"); put("id", "00000000000000bb"); put("action", "ping"); put("args", JsonObject(emptyMap())); put("txt", "ñandú €") }
        val env = Envelope.seal("0011223344ff", meshKey, id, inner)
        File(System.getProperty("interopOut")).apply { parentFile.mkdirs() }.writeText(env.toString())
    }
}
