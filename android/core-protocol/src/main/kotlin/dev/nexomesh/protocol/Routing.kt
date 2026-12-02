package dev.nexomesh.protocol

import kotlinx.serialization.json.*
import java.util.concurrent.ConcurrentHashMap
import kotlin.math.min

/** 'audio.bt' casa con 'audio.bt:jbl' (PROTOCOL.md §3.1). */
fun capMatches(have: String, want: String) = have == want || have.startsWith("$want:") || have.startsWith("$want.")

data class Battery(val pct: Int, val plugged: Boolean) {
    fun json() = buildJsonObject { put("pct", pct); put("plugged", plugged) }
    companion object {
        fun from(e: JsonElement?): Battery? = (e as? JsonObject)?.let {
            Battery((it.long("pct") ?: 50L).toInt(), (it["plugged"] as? JsonPrimitive)?.booleanOrNull ?: false)
        }
    }
}

class Peer(val nodeId: String) {
    @Volatile var name = "?"; @Volatile var platform = "?"; @Volatile var port = 47801
    @Volatile var addrs: List<String> = emptyList(); @Volatile var srcAddr = ""
    @Volatile var caps: List<String> = emptyList(); @Volatile var details: JsonObject = JsonObject(emptyMap())
    @Volatile var battery: Battery? = null; @Volatile var membersHash = ""
    @Volatile var lastSeen = 0L; @Volatile var rttMs: Long? = null; @Volatile var via = "lan"

    fun alive(timeoutMs: Long, now: Long = nowMs()) = now - lastSeen < timeoutMs
    fun candidateAddrs(): List<String> = (listOf(srcAddr) + addrs).filter { it.isNotBlank() }.distinct()
}

class PeerTable(val timeoutMs: Long = 16_000) {
    private val peers = ConcurrentHashMap<String, Peer>()

    /** Devuelve (par, esNuevoOResucitado). */
    fun update(nodeId: String, body: JsonObject, src: String): Pair<Peer, Boolean> {
        val p = peers.getOrPut(nodeId) { Peer(nodeId) }
        val isNew = !p.alive(timeoutMs)
        body.str("name")?.let { p.name = it }
        body.str("platform")?.let { p.platform = it }
        p.port = (body.long("port") ?: p.port.toLong()).toInt()
        p.addrs = body.arr("addrs")?.mapNotNull { (it as? JsonPrimitive)?.content }?.take(8) ?: emptyList()
        p.srcAddr = src
        p.caps = body.arr("caps")?.mapNotNull { (it as? JsonPrimitive)?.content }?.take(64) ?: emptyList()
        p.details = body.obj("details") ?: JsonObject(emptyMap())
        p.battery = Battery.from(body["battery"])
        p.membersHash = body.str("members_hash") ?: ""
        p.via = if (src.startsWith("100.")) "tailscale" else "lan"
        p.lastSeen = nowMs()
        return p to isNew
    }

    operator fun get(id: String) = peers[id]
    fun all(): List<Peer> = peers.values.toList()
    fun alive(): List<Peer> = peers.values.filter { it.alive(timeoutMs) }
    fun forget(id: String) { peers.remove(id) }

    companion object {
        /** Misma fórmula que peers.PeerTable.score de Python. Mayor es mejor; null = no apto. */
        fun score(caps: List<String>, battery: Battery?, want: String, isLocal: Boolean, ageS: Double, rttMs: Long?): Double? {
            if (caps.none { capMatches(it, want) }) return null
            var s = 100.0
            if (isLocal) s += 30
            if (battery != null) {
                s += if (battery.plugged) 15.0 else battery.pct / 10.0
                if (!battery.plugged && battery.pct < 15) s -= 40
            } else s += 15
            s -= min(ageS, 15.0)
            if (rttMs != null && rttMs > 0) s -= min(rttMs / 20.0, 10.0)
            return s
        }
    }

    fun resolve(want: String, localCaps: List<String>, localBattery: Battery?, localId: String): List<String> {
        val c = mutableListOf<Pair<Double, String>>()
        score(localCaps, localBattery, want, true, 0.0, null)?.let { c += it to localId }
        val now = nowMs()
        for (p in alive()) score(p.caps, p.battery, want, false, (now - p.lastSeen) / 1000.0, p.rttMs)?.let { c += it to p.nodeId }
        return c.sortedByDescending { it.first }.map { it.second }
    }
}

/** Hash de la lista de miembros, igual que KeyStore.members_hash de Python. */
fun membersHash(members: Collection<String>, revoked: Collection<String>): String =
    sha256Hex(Canonical.encode(buildJsonObject {
        put("m", JsonArray(members.sorted().map(::JsonPrimitive))); put("r", JsonArray(revoked.sorted().map(::JsonPrimitive)))
    })).substring(0, 16)
