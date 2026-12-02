package dev.nexomesh.app.mesh

import android.util.Log
import dev.nexomesh.app.device.DeviceBridge
import dev.nexomesh.protocol.*
import dev.nexomesh.protocol.ProtocolException
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.serialization.json.*
import java.net.*
import java.util.concurrent.ConcurrentHashMap

class RouteException(msg: String) : Exception(msg)

data class MeshEvent(val t: Long, val kind: String, val msg: String)
data class RouteResult(val node: String, val via: List<String>, val result: JsonElement?)
data class Beacon(val pid: String, val name: String, val host: String, val port: Int, val seen: Long)

data class UiState(
    val nodeId: String = "", val name: String = "", val paired: Boolean = false, val meshId: String? = null,
    val caps: List<String> = emptyList(), val btDevices: List<String> = emptyList(), val battery: Battery? = null,
    val ips: List<String> = emptyList(), val peers: List<PeerView> = emptyList(), val members: Map<String, String> = emptyMap(),
    val beacons: List<Beacon> = emptyList(), val events: List<MeshEvent> = emptyList(), val running: Boolean = false,
)
data class PeerView(val nodeId: String, val name: String, val platform: String, val addr: String, val via: String,
                    val caps: List<String>, val details: JsonObject, val battery: Battery?, val ageS: Long,
                    val alive: Boolean, val rttMs: Long?)

/**
 * Nodo de la malla en Android. Port 1:1 de agent-py/nexo_agent/node.py:
 * latidos UDP, enrutamiento dinámico por capacidades (failover + relevo), RPC cifrado y
 * sincronización de miembros. Protocolo: docs/PROTOCOL.md.
 */
class MeshNode(private val store: NodeStore, private val dev: DeviceBridge, val settings: Settings) {
    companion object {
        const val TAG = "NexoMesh"
        const val UDP_PORT = 47800
        const val HTTP_PORT = 47801
        const val HEARTBEAT_MS = 5_000L
        const val MAX_HOPS = 2
    }

    val id: String get() = store.nodeId
    private val identity get() = store.identity
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val peers = PeerTable(16_000)
    private val seen = ConcurrentHashMap<String, Long>()
    private val beacons = ConcurrentHashMap<String, Beacon>()
    private val lastSync = ConcurrentHashMap<String, Long>()
    private val peerUnicast = ConcurrentHashMap.newKeySet<String>()
    private val events = ArrayDeque<MeshEvent>()
    private var socket: DatagramSocket? = null
    private var http: MiniHttpServer? = null
    private var jobs = mutableListOf<Job>()
    private var seq = 0L
    private val boot = Crypto.random(3).hex()
    private val started = nowMs()
    @Volatile private var btCache: List<String> = emptyList()

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state

    // ---------------- ciclo de vida ----------------
    @Synchronized fun start() {
        if (jobs.isNotEmpty()) return
        socket = DatagramSocket(null).apply {
            reuseAddress = true; broadcast = true; bind(InetSocketAddress(UDP_PORT))
        }
        http = MiniHttpServer(HTTP_PORT, ::handleHttp).also { it.start() }
        jobs += scope.launch { receiveLoop() }
        jobs += scope.launch { heartbeatLoop() }
        jobs += scope.launch { housekeepingLoop() }
        event("start", "Nodo ${settings.nodeName} ($id) iniciado; " + (store.meshId?.let { "malla $it" } ?: "SIN EMPAREJAR"))
    }

    @Synchronized fun stop() {
        jobs.forEach { it.cancel() }; jobs.clear()
        runCatching { socket?.close() }; socket = null
        http?.stop(); http = null
        publish()
    }

    private fun event(kind: String, msg: String) {
        synchronized(events) { events.addFirst(MeshEvent(nowMs(), kind, msg)); while (events.size > 150) events.removeLast() }
        Log.i(TAG, "[$kind] $msg")
        publish()
    }

    // ---------------- capacidades y latido ----------------
    fun capabilities(): Pair<List<String>, JsonObject> {
        val caps = mutableListOf("media.control", "audio.out", "clipboard", "notify")
        val details = mutableMapOf<String, JsonElement>()
        for (pat in settings.btPatterns) {
            val dev = btCache.firstOrNull { it.contains(pat, ignoreCase = true) } ?: continue
            val cap = "audio.bt:${pat.lowercase()}"
            caps += cap
            details[cap] = buildJsonObject { put("device", dev); put("connected", true) }
        }
        if (settings.watchLinked) caps += "watch.notify:xiaomi"
        return caps to JsonObject(details)
    }

    private fun heartbeatBody(): JsonObject {
        val (caps, details) = capabilities()
        return buildJsonObject {
            put("name", settings.nodeName); put("platform", "android"); put("ver", "0.1.0-android")
            put("port", HTTP_PORT)
            put("addrs", JsonArray(dev.ipv4().map { JsonPrimitive(it.ip) }.take(8)))
            put("caps", JsonArray(caps.map(::JsonPrimitive))); put("details", details)
            dev.battery()?.let { put("battery", it.json()) } ?: put("battery", JsonNull)
            put("vault", buildJsonObject { put("unlocked", false); put("digest", JsonNull) })
            put("members_hash", store.membersHash()); put("boot", boot)
            put("uptime", (nowMs() - started) / 1000)
        }
    }

    private fun seal(inner: JsonObject) = Envelope.seal(store.meshId!!, store.meshKey!!, identity, inner)

    private fun open(env: JsonObject): JsonObject {
        val inner = Envelope.open(env, store.meshId ?: throw ProtocolException("no emparejado"), store.meshKey!!, store::pubkeyOf)
        val key = "${env.str("from")}:${env.str("nonce")}"
        if (seen.putIfAbsent(key, nowMs()) != null) throw ProtocolException("repetición detectada (replay)")
        return inner
    }

    private fun sendUdp(msg: JsonObject) {
        val s = socket ?: return
        val data = msg.toString().toByteArray()
        val ifs = dev.ipv4()
        val own = ifs.map { it.ip }.toSet()
        val targets = (listOf("255.255.255.255") + ifs.filter { !it.tailscale }.mapNotNull { it.broadcast } +
                settings.staticPeers + peerUnicast).toSet() - own
        for (t in targets) runCatching { s.send(DatagramPacket(data, data.size, InetAddress.getByName(t), UDP_PORT)) }
            .onFailure { Log.d(TAG, "sendto $t: ${it.message}") }
    }

    private suspend fun heartbeatLoop() {
        while (currentCoroutineContext().isActive) {
            runCatching {
                btCache = dev.connectedBtAudio()
                if (store.paired) { seq++; sendUdp(seal(buildJsonObject { put("type", "heartbeat"); put("seq", seq); put("body", heartbeatBody()) })) }
            }.onFailure { Log.w(TAG, "latido falló", it) }
            publish()
            delay(HEARTBEAT_MS)
        }
    }

    private suspend fun housekeepingLoop() {
        var alivePrev = emptySet<String>()
        while (currentCoroutineContext().isActive) {
            delay(3_000)
            val cut = nowMs() - 150_000
            seen.entries.removeIf { it.value < cut }
            beacons.entries.removeIf { it.value.seen < nowMs() - 10_000 }
            val alive = peers.alive().map { it.nodeId }.toSet()
            for (nid in alivePrev - alive) event("peer.down", "${peers[nid]?.name ?: nid} dejó de emitir latidos")
            alivePrev = alive
            publish()
        }
    }

    // ---------------- recepción UDP ----------------
    private fun receiveLoop() {
        val buf = ByteArray(8192)
        while (true) {
            val s = socket ?: return
            val pkt = DatagramPacket(buf, buf.size)
            try { s.receive(pkt) } catch (e: Exception) { if (s.isClosed) return else continue }
            val src = pkt.address.hostAddress ?: continue
            val msg = runCatching { Json.parseToJsonElement(String(pkt.data, 0, pkt.length)).jsonObject }.getOrNull() ?: continue
            runCatching { onPacket(msg, src) }.onFailure { Log.d(TAG, "paquete de $src descartado: ${it.message}") }
        }
    }

    private fun onPacket(msg: JsonObject, src: String) {
        if (msg.long("nexopair") == 1L) {
            val pid = msg.str("pid") ?: return
            beacons[pid] = Beacon(pid, msg.str("name") ?: "?", src, (msg.long("port") ?: 47801L).toInt(), nowMs())
            return
        }
        if (!store.paired || msg.str("from") == id || msg.str("mesh") != store.meshId) return
        val inner = try { open(msg) } catch (e: ProtocolException) { return }
        if (inner.str("type") != "heartbeat") return
        val nid = msg.str("from")!!
        val (peer, isNew) = peers.update(nid, inner.obj("body") ?: return, src)
        if (isNew) event("peer.up", "${peer.name} (${peer.platform}) visible en $src vía ${peer.via}")
        if (peer.via == "tailscale" || src in settings.staticPeers) peerUnicast += src
        if (peer.membersHash.isNotEmpty() && peer.membersHash != store.membersHash()) throttled("m:$nid", 15_000) { syncMembers(nid) }
    }

    private fun throttled(key: String, everyMs: Long, block: suspend () -> Unit) {
        val now = nowMs()
        if (now - (lastSync[key] ?: 0) < everyMs) return
        lastSync[key] = now
        scope.launch { block() }
    }

    // ---------------- RPC ----------------
    private fun postJson(url: String, body: JsonObject, connectMs: Int = 3000, readMs: Int = 8000): Pair<Int, String> {
        val c = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"; doOutput = true; connectTimeout = connectMs; readTimeout = readMs
            setRequestProperty("Content-Type", "application/json")
        }
        try {
            c.outputStream.use { it.write(body.toString().toByteArray()) }
            val code = c.responseCode
            val text = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: ""
            return code to text
        } finally { c.disconnect() }
    }

    suspend fun rpc(nodeId: String, action: String, args: JsonObject, to: JsonObject? = null,
                    hops: Int = 0, path: List<String> = emptyList()): JsonObject = withContext(Dispatchers.IO) {
        val peer = peers[nodeId] ?: throw RouteException("nodo $nodeId desconocido")
        val rid = Crypto.random(8).hex()
        val inner = buildJsonObject {
            put("type", "cmd"); put("id", rid); put("action", action); put("args", args)
            put("to", to ?: JsonNull); put("hops", hops); put("path", JsonArray((path + id).map(::JsonPrimitive)))
        }
        var lastErr: Exception? = null
        for (addr in peer.candidateAddrs()) {
            val t0 = System.nanoTime()
            val (code, text) = try { postJson("http://$addr:${peer.port}/mesh/rpc", seal(inner)) }
                catch (e: Exception) { lastErr = e; continue }
            peer.rttMs = (System.nanoTime() - t0) / 1_000_000
            if (code != 200) throw RouteException("${peer.name}: HTTP $code ${text.take(200)}")
            val res = open(Json.parseToJsonElement(text).jsonObject)
            if (res.str("id") != rid) throw RouteException("respuesta no corresponde a la petición")
            if ((res["ok"] as? JsonPrimitive)?.booleanOrNull != true) throw RouteException("${peer.name}: ${res.str("error")}")
            return@withContext res
        }
        throw RouteException("${peer.name} inalcanzable: ${lastErr?.message}")
    }

    /** Entrada HTTP. Devuelve (código, cuerpo JSON). */
    private suspend fun handleHttp(method: String, path: String, body: String): Pair<Int, String> = when {
        method == "GET" && path == "/health" -> 200 to """{"app":"nexomesh","proto":1}"""
        method == "POST" && path == "/mesh/rpc" -> {
            if (!store.paired) 503 to """{"detail":"no emparejado"}"""
            else try { 200 to handleRpc(Json.parseToJsonElement(body).jsonObject).toString() }
            catch (e: ProtocolException) { 401 to buildJsonObject { put("detail", "rechazado: ${e.message}") }.toString() }
            catch (e: Exception) { 400 to buildJsonObject { put("detail", e.message ?: "error") }.toString() }
        }
        method == "POST" && path == "/pair/join" -> 403 to """{"detail":"este teléfono no tiene una ventana de emparejamiento abierta; usa la laptop"}"""
        else -> 404 to """{"detail":"no existe"}"""
    }

    private suspend fun handleRpc(env: JsonObject): JsonObject {
        val inner = open(env)
        val origin = env.str("from")!!
        val rid = inner.str("id")
        val reply = try {
            if (inner.str("type") != "cmd") throw IllegalArgumentException("tipo no soportado")
            val to = inner["to"] as? JsonObject
            val action = inner.str("action")!!
            val args = inner.obj("args") ?: JsonObject(emptyMap())
            val path = inner.arr("path")?.map { it.jsonPrimitive.content }?.take(8) ?: emptyList()
            val hops = minOf((inner.long("hops") ?: 0).toInt(), MAX_HOPS)
            val cap = to?.str("cap")
            if (cap != null && capabilities().first.none { capMatches(it, cap) }) {
                if (hops <= 0) throw RouteException("este nodo no tiene $cap")
                val out = route(to, action, args, hops - 1, path, origin)           // Nodo Puente: reenvía
                result(rid, out)
            } else result(rid, RouteResult(id, emptyList(), runLocal(action, args, origin)))
        } catch (e: Exception) {
            buildJsonObject { put("type", "cmd.result"); put("id", rid); put("ok", false); put("error", e.message ?: e.javaClass.simpleName) }
        }
        return seal(reply)
    }

    private fun result(rid: String?, r: RouteResult) = buildJsonObject {
        put("type", "cmd.result"); put("id", rid); put("ok", true); put("node", r.node)
        put("via", JsonArray(r.via.map(::JsonPrimitive))); put("result", r.result ?: JsonNull)
    }

    /** Enruta: {"node": id} | {"cap": "audio.bt:jbl"} | null (= local). */
    suspend fun route(to: JsonObject?, action: String, args: JsonObject, hops: Int = MAX_HOPS,
                      path: List<String> = emptyList(), origin: String = id): RouteResult {
        val node = to?.str("node"); val cap = to?.str("cap")
        if (cap == null && (node == null || node == "self" || node == id)) return RouteResult(id, emptyList(), runLocal(action, args, origin))
        if (cap == null) {
            val res = rpc(node!!, action, args, path = path)
            return RouteResult(res.str("node") ?: node, res.arr("via")?.map { it.jsonPrimitive.content } ?: emptyList(), res["result"])
        }
        var cands = peers.resolve(cap, capabilities().first, dev.battery(), id).filter { it !in path }
        var relay = false
        if (cands.isEmpty() && hops > 0) { cands = peers.alive().map { it.nodeId }.filter { it !in path }; relay = true }
        val errors = mutableListOf<String>()
        for (nid in cands) {
            try {
                if (nid == id) return RouteResult(id, emptyList(), runLocal(action, args, origin))
                val res = rpc(nid, action, args, to, if (relay) hops - 1 else 0, path)
                val via = (if (relay) listOf(nid) else emptyList()) + (res.arr("via")?.map { it.jsonPrimitive.content } ?: emptyList())
                return RouteResult(res.str("node") ?: nid, via, res["result"])
            } catch (e: Exception) {
                errors += e.message ?: "error"
                event("route.fail", "$action → ${nameOf(nid)}: ${e.message}; probando siguiente")
            }
        }
        throw RouteException("ningún nodo pudo ejecutar $action para $cap" + if (errors.isEmpty()) " (nadie la anuncia)" else ": ${errors.joinToString("; ")}")
    }

    // ---------------- acciones locales ----------------
    private fun ok(vararg kv: Pair<String, Any?>) = buildJsonObject {
        put("ok", true)
        for ((k, v) in kv) when (v) { is Number -> put(k, v); is String -> put(k, v); is Boolean -> put(k, v); else -> put(k, JsonNull) }
    }

    suspend fun runLocal(action: String, a: JsonObject, origin: String): JsonElement = withContext(Dispatchers.Main) {
        when (action) {
            "ping" -> buildJsonObject { put("pong", nowMs()) }
            "system.info" -> heartbeatBody()
            "media.key" -> {
                val act = a.str("action") ?: "play_pause"
                dev.mediaKey(act, (a.long("steps") ?: 1).toInt())
                event("media", "tecla $act (pedido por ${nameOf(origin)})"); ok("action" to act)
            }
            "media.volume" -> ok("level" to dev.setVolume((a.long("level") ?: 50).toInt()))
            "media.play" -> {
                dev.play(a.str("url") ?: throw IllegalArgumentException("falta url"))
                event("media", "reproduciendo ${a.str("title") ?: "stream"} (pedido por ${nameOf(origin)})"); ok("player" to "mediaplayer")
            }
            "media.stop" -> { dev.stop(); ok() }
            "media.list" -> if (a.str("share").isNullOrEmpty()) buildJsonObject { put("shares", JsonArray(emptyList())) }
                            else throw IllegalArgumentException("este teléfono aún no comparte carpetas")
            "clipboard.set" -> {
                dev.clipboard(a.str("text") ?: "", (a.long("clear_after") ?: settings.clipboardClearS.toLong()).toInt())
                event("clipboard", "portapapeles actualizado por ${nameOf(origin)}"); ok()
            }
            "notify.show" -> { dev.notify(a.str("title") ?: "NexoMesh", a.str("body") ?: "", forWatch = false); ok() }
            "notify.watch" -> {
                dev.notify(a.str("title") ?: "NexoMesh", a.str("body") ?: "", forWatch = true)
                event("watch", "aviso al reloj de ${nameOf(origin)}"); ok()
            }
            "members.get" -> buildJsonObject {
                put("members", JsonObject(store.members())); put("revoked", JsonArray(store.revoked().map(::JsonPrimitive)))
            }
            "vault.sync", "vault.push" -> throw IllegalStateException("bóveda bloqueada en este nodo")
            else -> throw IllegalArgumentException("acción desconocida: $action")
        }
    }

    fun nameOf(nid: String) = when (nid) {
        id -> "este teléfono"
        else -> peers[nid]?.name ?: store.members()[nid]?.str("name") ?: nid
    }

    // ---------------- sincronización de miembros ----------------
    private suspend fun syncMembers(nid: String) {
        runCatching {
            val r = rpc(nid, "members.get", JsonObject(emptyMap()))["result"]!!.jsonObject
            if (store.mergeMembers(r.obj("members")!!, r.arr("revoked")?.map { it.jsonPrimitive.content } ?: emptyList()))
                event("members", "lista de miembros actualizada desde ${nameOf(nid)}")
        }.onFailure { Log.d(TAG, "sync miembros con $nid: ${it.message}") }
    }

    // ---------------- emparejamiento (como invitado) ----------------
    suspend fun join(input: String): String = withContext(Dispatchers.IO) {
        val text = input.trim()
        val q: Pairing.Qr = if (text.startsWith("nexomesh:")) Pairing.parseQr(text) else {
            val end = nowMs() + 12_000
            while (beacons.isEmpty() && nowMs() < end) delay(500)
            val b = beacons.values.maxByOrNull { it.seen }
                ?: throw RouteException("no encontré ninguna invitación abierta en esta red: genera el código en la laptop y vuelve a intentarlo")
            Pairing.Qr(b.pid, text, listOf(b.host), b.port)
        }
        val pid = q.pid; val hosts = q.hosts; val port = q.port
        val (key, req) = Pairing.buildJoinRequest(q.code, pid, identity, settings.nodeName)
        var err: Exception? = null
        for (h in hosts) {
            val (status, body) = try { postJson("http://$h:$port/pair/join", req, readMs = 20_000) } catch (e: Exception) { err = e; continue }
            if (status != 200) throw RouteException("emparejamiento rechazado: " +
                    (runCatching { Json.parseToJsonElement(body).jsonObject.str("detail") }.getOrNull() ?: body.take(200)))
            val w = Pairing.openWelcome(key, pid, Json.parseToJsonElement(body).jsonObject)
            store.joinMesh(w, settings.nodeName)
            event("pair", "Unido a la malla ${w.str("mesh_id")} con ${store.members().size} miembros")
            return@withContext w.str("mesh_id")!!
        }
        throw RouteException("no se pudo contactar con el anfitrión: ${err?.message}")
    }

    fun leaveMesh() { store.leaveMesh(); peers.all().forEach { peers.forget(it.nodeId) }; event("mesh", "Este teléfono abandonó la malla") }

    // ---------------- estado para la UI ----------------
    fun publish() {
        val (caps, _) = capabilities()
        val now = nowMs()
        _state.value = UiState(
            nodeId = id, name = settings.nodeName, paired = store.paired, meshId = store.meshId, caps = caps,
            btDevices = btCache, battery = dev.battery(), ips = dev.ipv4().map { "${it.ip} (${it.name})" },
            peers = peers.all().sortedByDescending { it.lastSeen }.map {
                PeerView(it.nodeId, it.name, it.platform, it.srcAddr, it.via, it.caps, it.details, it.battery,
                    (now - it.lastSeen) / 1000, it.alive(peers.timeoutMs, now), it.rttMs)
            },
            members = store.members().mapValues { it.value.str("name") ?: "?" },
            beacons = beacons.values.toList(), events = synchronized(events) { events.toList() }.take(60),
            running = jobs.isNotEmpty(),
        )
    }
}
