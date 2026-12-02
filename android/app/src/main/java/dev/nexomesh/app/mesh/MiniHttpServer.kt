package dev.nexomesh.app.mesh

import android.util.Log
import kotlinx.coroutines.*
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket

/**
 * Servidor HTTP/1.1 mínimo para la superficie de malla (/mesh/rpc, /health, /pair/join).
 * Una petición por conexión ("Connection: close"); cuerpo máx. 256 KB.
 */
class MiniHttpServer(private val port: Int,
                     private val handler: suspend (method: String, path: String, body: String) -> Pair<Int, String>) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var server: ServerSocket? = null

    fun start() {
        val s = ServerSocket().apply { reuseAddress = true; bind(InetSocketAddress(port)) }
        server = s
        scope.launch {
            while (isActive) {
                val c = try { s.accept() } catch (e: Exception) { if (s.isClosed) break else continue }
                launch { serve(c) }
            }
        }
    }

    fun stop() { runCatching { server?.close() }; scope.coroutineContext.cancelChildren() }

    private fun readLine(inp: BufferedInputStream): String {
        val b = ByteArrayOutputStream()
        while (true) {
            val c = inp.read()
            if (c < 0 || c == '\n'.code) break
            if (c != '\r'.code) b.write(c)
            if (b.size() > 8192) throw IllegalStateException("cabecera demasiado larga")
        }
        return b.toString("UTF-8")
    }

    private suspend fun serve(sock: Socket) = sock.use { c ->
        c.soTimeout = 10_000
        val (code, body) = try {
            val inp = BufferedInputStream(c.getInputStream())
            val parts = readLine(inp).split(" ")
            if (parts.size < 2) return@use
            val method = parts[0]; val path = parts[1].substringBefore("?")
            var len = 0
            while (true) {
                val h = readLine(inp); if (h.isEmpty()) break
                val (k, v) = h.split(":", limit = 2).let { it[0].trim().lowercase() to it.getOrElse(1) { "" }.trim() }
                if (k == "content-length") len = v.toIntOrNull() ?: 0
            }
            if (len > 256 * 1024) 413 to """{"detail":"cuerpo demasiado grande"}"""
            else {
                val buf = ByteArray(len); var off = 0
                while (off < len) { val n = inp.read(buf, off, len - off); if (n < 0) break; off += n }
                handler(method, path, String(buf, 0, off, Charsets.UTF_8))
            }
        } catch (e: Exception) {
            Log.d("NexoMesh", "http: ${e.message}"); 400 to """{"detail":"petición inválida"}"""
        }
        val bytes = body.toByteArray(Charsets.UTF_8)
        val reason = mapOf(200 to "OK", 400 to "Bad Request", 401 to "Unauthorized", 403 to "Forbidden",
            404 to "Not Found", 413 to "Payload Too Large", 503 to "Service Unavailable")[code] ?: "Error"
        c.getOutputStream().apply {
            write(("HTTP/1.1 $code $reason\r\nContent-Type: application/json\r\nContent-Length: ${bytes.size}\r\n" +
                    "Connection: close\r\n\r\n").toByteArray())
            write(bytes); flush()
        }
    }
}
