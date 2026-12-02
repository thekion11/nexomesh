package dev.nexomesh.app.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings as AndroidSettings
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dev.nexomesh.app.NexoApp
import dev.nexomesh.app.mesh.MeshNode
import dev.nexomesh.app.mesh.PeerView
import dev.nexomesh.app.mesh.UiState
import dev.nexomesh.app.service.MeshService
import dev.nexomesh.protocol.str
import kotlinx.coroutines.launch
import kotlinx.serialization.json.*
import java.text.SimpleDateFormat
import java.util.*

class MainActivity : ComponentActivity() {
    private val pendingPair = mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= 33)
            registerForActivityResult(ActivityResultContracts.RequestPermission()) {}.launch(Manifest.permission.POST_NOTIFICATIONS)
        MeshService.start(this)
        handleIntent(intent)
        val node = (application as NexoApp).node
        setContent {
            MaterialTheme(colorScheme = if (isSystemInDarkTheme()) darkColorScheme() else lightColorScheme()) {
                App(node, pendingPair, ::requestBatteryExemption, ::batteryExempt)
            }
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); handleIntent(intent) }

    private fun handleIntent(i: Intent?) {
        val d = i?.data ?: return
        if (d.scheme == "nexomesh") pendingPair.value = d.toString()
    }

    private fun batteryExempt() = getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)

    @SuppressLint("BatteryLife")
    private fun requestBatteryExemption() {
        runCatching {
            startActivity(Intent(AndroidSettings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }.onFailure { startActivity(Intent(AndroidSettings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
    }
}

private val TABS = listOf("Nodos", "Control", "TV", "Malla", "Ajustes")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun App(node: MeshNode, pendingPair: MutableState<String?>, askBattery: () -> Unit, batteryOk: () -> Boolean) {
    val st by node.state.collectAsStateWithLifecycle()
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val snack = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()

    fun send(to: JsonObject?, action: String, args: JsonObject = JsonObject(emptyMap())) = scope.launch {
        val msg = try {
            val r = node.route(to, action, args)
            val via = if (r.via.isNotEmpty()) " vía " + r.via.joinToString(" → ") { node.nameOf(it) } else ""
            "✓ $action en ${node.nameOf(r.node)}$via"
        } catch (e: Exception) { "✗ ${e.message}" }
        snack.currentSnackbarData?.dismiss(); snack.showSnackbar(msg)
    }

    LaunchedEffect(pendingPair.value) { if (pendingPair.value != null) tab = 3 }

    Scaffold(
        topBar = {
            TopAppBar(title = {
                Column {
                    Text("NexoMesh · ${st.name}", fontWeight = FontWeight.SemiBold, fontSize = 18.sp)
                    Text(if (st.paired) "malla ${st.meshId} · ${st.peers.count { it.alive }} pares vivos" else "sin emparejar",
                        fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            })
        },
        bottomBar = {
            NavigationBar {
                TABS.forEachIndexed { i, t ->
                    NavigationBarItem(selected = tab == i, onClick = { tab = i },
                        icon = { Text(listOf("🖧", "🎧", "📺", "🔗", "⚙")[i], fontSize = 18.sp) }, label = { Text(t) })
                }
            }
        },
        snackbarHost = { SnackbarHost(snack) }
    ) { pad ->
        Box(Modifier.padding(pad).fillMaxSize()) {
            when (tab) {
                0 -> NodesTab(st, node, ::send)
                1 -> ControlTab(st, node, ::send)
                2 -> TvTab(st, ::send)
                3 -> MeshTab(st, node, pendingPair, snack)
                4 -> SettingsTab(st, node, askBattery, batteryOk)
            }
        }
    }
}

// ---------------------------------------------------------------- Nodos
@Composable
private fun NodesTab(st: UiState, node: MeshNode, send: (JsonObject?, String, JsonObject) -> Any) {
    LazyColumn(contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            NodeCard(st.name + " (este)", "android", st.ips.joinToString(" · "), true, st.battery?.let { "🔋 ${it.pct}%${if (it.plugged) " ⚡" else ""}" },
                st.caps, st.btDevices.map { "🎧 $it" }, null)
        }
        if (!st.paired) item { Hint("Este teléfono aún no está en tu malla. Ve a la pestaña «Malla» para unirlo con el código de la laptop.") }
        items(st.peers, key = { it.nodeId }) { p ->
            NodeCard(p.name, p.platform, "${p.addr} · ${p.via} · hace ${p.ageS}s" + (p.rttMs?.let { " · $it ms" } ?: ""), p.alive,
                p.battery?.let { "🔋 ${it.pct}%${if (it.plugged) " ⚡" else ""}" } ?: "🔌 enchufado",
                p.caps, p.details.filterKeys { it.startsWith("audio.bt") }.values.mapNotNull { (it as? JsonObject)?.str("device")?.let { d -> "🎧 $d" } }) {
                send(buildJsonObject { put("node", p.nodeId) }, "ping", JsonObject(emptyMap()))
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NodeCard(name: String, platform: String, sub: String, alive: Boolean, battery: String?, caps: List<String>,
                     extra: List<String>, onPing: (() -> Unit)?) {
    ElevatedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(10.dp).padding(0.dp)) {
                    Surface(shape = MaterialTheme.shapes.extraLarge, color = if (alive) Color(0xFF16A34A) else Color(0xFFDC2626), modifier = Modifier.fillMaxSize()) {}
                }
                Spacer(Modifier.width(8.dp))
                Text(name, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                if (onPing != null) TextButton(onClick = onPing) { Text("Ping") }
            }
            Text("$platform · $sub", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
            battery?.let { Text(it, fontSize = 12.sp) }
            extra.forEach { Text(it) }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                caps.forEach { c ->
                    val hot = c.startsWith("audio.bt") || c.startsWith("watch") || c.startsWith("tv:")
                    AssistChip(onClick = {}, label = { Text(c, fontSize = 11.sp) },
                        colors = if (hot) AssistChipDefaults.assistChipColors(containerColor = MaterialTheme.colorScheme.primaryContainer) else AssistChipDefaults.assistChipColors())
                }
            }
        }
    }
}

// ---------------------------------------------------------------- Control
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ControlTab(st: UiState, node: MeshNode, send: (JsonObject?, String, JsonObject) -> Any) {
    val btCaps = (st.caps + st.peers.filter { it.alive }.flatMap { it.caps }).filter { it.startsWith("audio.bt:") }.distinct()
    val targets = listOf("cap:audio.bt" to "Auto → quien tenga audífonos BT") +
        btCaps.map { "cap:$it" to "Auto → ${it.removePrefix("audio.bt:").uppercase()}" } +
        listOf("self" to "${st.name} (este)") + st.peers.filter { it.alive }.map { it.nodeId to it.name }
    var target by rememberSaveable { mutableStateOf("cap:audio.bt") }
    fun to(): JsonObject = if (target.startsWith("cap:")) buildJsonObject { put("cap", target.removePrefix("cap:")) } else buildJsonObject { put("node", target) }
    fun key(a: String, steps: Int = 1) = send(to(), "media.key", buildJsonObject { put("action", a); put("steps", steps) })
    val holder = st.peers.firstOrNull { p -> p.alive && p.caps.any { it.startsWith("audio.bt:") } }?.name
        ?: if (st.caps.any { it.startsWith("audio.bt:") }) "este teléfono" else null

    Column(Modifier.verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Section("🎧 Control multimedia") {
            Text(holder?.let { "Ahora mismo los audífonos están en: $it" } ?: "Ningún nodo tiene audífonos BT conectados ahora",
                fontSize = 13.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Dropdown("Destino", targets, target) { target = it }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BigBtn("⏮") { key("prev") }; BigBtn("⏯") { key("play_pause") }; BigBtn("⏭") { key("next") }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BigBtn("🔉") { key("vol_down", 2) }; BigBtn("🔇") { key("mute") }; BigBtn("🔊") { key("vol_up", 2) }
            }
            var vol by remember { mutableFloatStateOf(40f) }
            Text("Volumen: ${vol.toInt()}%")
            Slider(vol, { vol = it }, valueRange = 0f..100f,
                onValueChangeFinished = { send(to(), "media.volume", buildJsonObject { put("level", vol.toInt()) }) })
            OutlinedButton(onClick = { send(to(), "media.stop", JsonObject(emptyMap())) }) { Text("Detener reproductor") }
        }
        Section("⌚ Aviso al reloj") {
            Text("Se envía al teléfono marcado como «vinculado al reloj» en Ajustes.", fontSize = 13.sp)
            var t by rememberSaveable { mutableStateOf("") }; var b by rememberSaveable { mutableStateOf("") }
            OutlinedTextField(t, { t = it }, label = { Text("Título") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(b, { b = it }, label = { Text("Mensaje") }, modifier = Modifier.fillMaxWidth())
            Button(onClick = { send(buildJsonObject { put("cap", "watch.notify") }, "notify.watch", buildJsonObject { put("title", t.ifBlank { "NexoMesh" }); put("body", b) }) }) { Text("Enviar al reloj") }
        }
        Section("📋 Portapapeles remoto") {
            var txt by rememberSaveable { mutableStateOf("") }
            var dest by rememberSaveable { mutableStateOf(st.peers.firstOrNull()?.nodeId ?: "self") }
            OutlinedTextField(txt, { txt = it }, label = { Text("Texto") }, modifier = Modifier.fillMaxWidth())
            Dropdown("Enviar a", listOf("self" to "este teléfono") + st.peers.filter { it.alive }.map { it.nodeId to it.name }, dest) { dest = it }
            Button(onClick = { send(buildJsonObject { put("node", dest) }, "clipboard.set", buildJsonObject { put("text", txt); put("clear_after", node.settings.clipboardClearS) }) }) { Text("Enviar") }
        }
    }
}

// ---------------------------------------------------------------- TV
@Composable
private fun TvTab(st: UiState, send: (JsonObject?, String, JsonObject) -> Any) {
    val tvs = st.peers.filter { it.alive }.flatMap { p -> p.caps.filter { it.startsWith("tv:") }.map { it to p.name } }.distinct()
    Column(Modifier.verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (tvs.isEmpty()) Hint("No hay ninguna Smart TV visible. En la laptop ejecuta «configurar-tv.bat» y reinicia el agente; la TV aparecerá aquí.")
        tvs.forEach { (cap, via) ->
            val alias = cap.removePrefix("tv:")
            fun k(key: String) = send(buildJsonObject { put("cap", cap) }, "tv.key", buildJsonObject { put("tv", alias); put("key", key) })
            Section("📺 $alias  ·  vía $via") {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { BigBtn("⏻") { k("power") }; BigBtn("⌂") { k("home") }; BigBtn("↩") { k("back") } }
                Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.fillMaxWidth()) {
                    BigBtn("▲") { k("up") }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { BigBtn("◀") { k("left") }; BigBtn("OK") { k("ok") }; BigBtn("▶") { k("right") } }
                    BigBtn("▼") { k("down") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { BigBtn("🔉") { k("vol_down") }; BigBtn("🔇") { k("mute") }; BigBtn("🔊") { k("vol_up") }; BigBtn("⏯") { k("play_pause") } }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("youtube", "netflix", "spotify").forEach { app ->
                        OutlinedButton(onClick = { send(buildJsonObject { put("cap", cap) }, "tv.launch", buildJsonObject { put("tv", alias); put("app", app) }) }) { Text(app) }
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------- Malla
@Composable
private fun MeshTab(st: UiState, node: MeshNode, pending: MutableState<String?>, snack: SnackbarHostState) {
    val scope = rememberCoroutineScope()
    var code by rememberSaveable { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    fun join(input: String) = scope.launch {
        busy = true
        val m = try { "✓ Unido a la malla ${node.join(input)}" } catch (e: Exception) { "✗ ${e.message}" }
        busy = false; snack.showSnackbar(m)
    }
    LaunchedEffect(pending.value) { pending.value?.let { p -> pending.value = null; if (!st.paired) join(p) else snack.showSnackbar("Ya estás en una malla") } }

    Column(Modifier.verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (!st.paired) Section("🔗 Unirme a mi malla") {
            Text("1. En la laptop: pestaña Emparejar → «Generar código».\n2. Escribe aquí el código (o escanea el QR con la cámara del teléfono: abrirá esta app).", fontSize = 13.sp)
            OutlinedTextField(code, { code = it.uppercase() }, label = { Text("Código XXXXX-XXXXX") }, singleLine = true,
                textStyle = LocalTextStyle.current.copy(fontFamily = FontFamily.Monospace, fontSize = 20.sp),
                keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Characters), modifier = Modifier.fillMaxWidth())
            Button(onClick = { join(code) }, enabled = !busy && code.length >= 10) { Text(if (busy) "Uniéndome…" else "Unirme") }
            Text(if (st.beacons.isEmpty()) "No detecto invitaciones abiertas en esta red todavía."
                 else "Invitaciones detectadas: " + st.beacons.joinToString { "${it.name} (${it.host})" }, fontSize = 12.sp)
        }
        if (st.paired) Section("Malla ${st.meshId}") {
            st.members.forEach { (id, name) -> Text("• $name  ·  $id${if (id == st.nodeId) "  (este)" else ""}", fontSize = 13.sp) }
            var confirm by remember { mutableStateOf(false) }
            OutlinedButton(onClick = { if (confirm) node.leaveMesh() else confirm = true }) { Text(if (confirm) "Pulsa otra vez para confirmar" else "Abandonar malla") }
        }
    }
}

// ---------------------------------------------------------------- Ajustes
@Composable
private fun SettingsTab(st: UiState, node: MeshNode, askBattery: () -> Unit, batteryOk: () -> Boolean) {
    val s = node.settings
    var name by rememberSaveable { mutableStateOf(s.nodeName) }
    var bt by rememberSaveable { mutableStateOf(s.btPatterns.joinToString(", ")) }
    var peers by rememberSaveable { mutableStateOf(s.staticPeers.joinToString(", ")) }
    var watch by remember { mutableStateOf(s.watchLinked) }
    var exempt by remember { mutableStateOf(batteryOk()) }
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val fmt = remember { SimpleDateFormat("HH:mm:ss", Locale.getDefault()) }

    Column(Modifier.verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Section("Este teléfono") {
            OutlinedTextField(name, { name = it }, label = { Text("Nombre del nodo") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(bt, { bt = it }, label = { Text("Audífonos a detectar (separados por coma)") }, modifier = Modifier.fillMaxWidth())
            Text("Ahora conectados: " + (st.btDevices.joinToString().ifEmpty { "ninguno" }), fontSize = 12.sp)
            OutlinedTextField(peers, { peers = it }, label = { Text("IPs de Tailscale de otros nodos (opcional)") }, modifier = Modifier.fillMaxWidth())
            Row(verticalAlignment = Alignment.CenterVertically) {
                Switch(watch, { watch = it }); Spacer(Modifier.width(8.dp)); Text("Este teléfono está vinculado al reloj (Mi Fitness)")
            }
            Button(onClick = {
                s.nodeName = name.ifBlank { s.nodeName }; s.btPatterns = bt.split(","); s.staticPeers = peers.split(","); s.watchLinked = watch
                node.publish()
            }) { Text("Guardar") }
        }
        Section("Funcionamiento en segundo plano") {
            Text(if (exempt) "✓ Sin restricción de batería" else "⚠ Android puede dormir la app y dejarías de recibir órdenes con la pantalla apagada.", fontSize = 13.sp)
            if (!exempt) Button(onClick = { askBattery(); exempt = batteryOk() }) { Text("Permitir en segundo plano") }
            Text("Samsung: además, Ajustes → Batería → Límites de uso en segundo plano → «Apps que nunca se suspenden» → añade NexoMesh.", fontSize = 12.sp)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { MeshService.start(ctx) }) { Text("Iniciar nodo") }
                OutlinedButton(onClick = { MeshService.stop(ctx) }) { Text("Detener nodo") }
            }
            Text(if (st.running) "Nodo en marcha · ${st.nodeId}" else "Nodo detenido", fontSize = 12.sp)
        }
        Section("Registro") {
            st.events.forEach { Text("${fmt.format(Date(it.t))} [${it.kind}] ${it.msg}", fontSize = 12.sp) }
        }
    }
}

// ---------------------------------------------------------------- componentes
@Composable
private fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    ElevatedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, fontWeight = FontWeight.SemiBold, fontSize = 16.sp); content()
        }
    }
}

@Composable private fun Hint(t: String) = Card(Modifier.fillMaxWidth()) { Text(t, Modifier.padding(14.dp), fontSize = 14.sp) }

@Composable
private fun BigBtn(label: String, onClick: () -> Unit) =
    FilledTonalButton(onClick = onClick, modifier = Modifier.size(width = 72.dp, height = 56.dp), contentPadding = PaddingValues(0.dp)) { Text(label, fontSize = 22.sp) }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Dropdown(label: String, options: List<Pair<String, String>>, value: String, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(open, { open = it }) {
        OutlinedTextField(options.firstOrNull { it.first == value }?.second ?: value, {}, readOnly = true, label = { Text(label) },
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(open) },
            modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth())
        ExposedDropdownMenu(open, { open = false }) {
            options.forEach { (k, l) -> DropdownMenuItem(text = { Text(l) }, onClick = { onPick(k); open = false }) }
        }
    }
}
