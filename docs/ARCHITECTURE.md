# Arquitectura NexoMesh

## 1. Principio rector

**No hay servidor ni coordinador.** Cada nodo (laptop, Teléfono A, Teléfono B) es igual: anuncia
lo que *puede hacer ahora mismo* con un latido firmado cada 5 s, y cualquier nodo puede dar una
orden. La orden no va a un *dispositivo*, va a una **capacidad** (`audio.bt:jbl`, `tv:sala`,
`watch.notify`) y el router la entrega a quien la tenga en ese instante. Si mueves los JBL del
Teléfono A a la laptop, el siguiente latido lo refleja y las órdenes cambian de destino solas.

```
                    ┌──────────── Wi-Fi familiar / Hotspot (broadcast + mDNS) ────────────┐
                    │                                                                      │
   ┌────────────────┴──┐   latidos UDP firmados    ┌───────────────────┐                   │
   │  Laptop (Windows) │◄─────────────────────────►│   Teléfono A      │──BT A2DP──► 🎧 JBL │
   │  agente Python    │   RPC HTTP cifrado        │   (nodo puente)   │                   │
   │  caps: tv:sala,   │◄─────────────────────────►│ caps: audio.bt:jbl│                   │
   │  media.share:*    │                           └─────────┬─────────┘                   │
   └───────┬───────────┘                                     │                             │
           │ ADB/WebSocket                                   │ RPC                         │
           ▼                                                 ▼                             │
       📺 Smart TV                                ┌───────────────────┐                    │
                                                  │   Teléfono B      │──BLE (Mi Fitness)──► ⌚ Xiaomi
                                                  │ caps: watch.notify│                    │
                                                  └───────────────────┘                    │
                    └───────────── Tailscale 100.x (fuera de casa, unicast) ───────────────┘
```

**Por qué JBL y reloj no son nodos:** no ejecutan código propio. Los JBL solo obedecen al host
Bluetooth al que están conectados (AVRCP), y el reloj Xiaomi no tiene API abierta: refleja las
notificaciones del teléfono emparejado con Mi Fitness/Zepp Life. Por eso se modelan como
**capacidades de un nodo puente**, que es justo lo que permite enrutar dinámicamente.

## 2. Estructura del monorepo

```
nexomesh/
├── README.md
├── docs/
│   ├── ARCHITECTURE.md          ← este documento
│   ├── PROTOCOL.md              ← especificación normativa del protocolo v1
│   └── SECURITY.md              ← modelo de amenazas y decisiones criptográficas
├── protocol/                    ← CONTRATO compartido Python ⇄ Kotlin
│   ├── schemas/nexomesh-v1.schema.json
│   └── test-vectors/v1.json     ← vectores deterministas (claves, sobre, PIN, sync_key)
├── agent-py/                    ← ✅ IMPLEMENTADO: agente nodal (Windows/Linux/macOS)
│   ├── pyproject.toml · requirements.txt · config.example.json
│   ├── nexo_agent/
│   │   ├── __main__.py          CLI: run / status
│   │   ├── app.py               FastAPI: /mesh/rpc, /pair/join, /media/stream, UI local + WS
│   │   ├── node.py              orquestador: latidos, router, relevo, failover, sync
│   │   ├── peers.py             tabla de pares + puntuación de enrutamiento
│   │   ├── discovery.py         UDP broadcast multi-interfaz + mDNS + unicast Tailscale
│   │   ├── crypto.py            Ed25519, AES-256-GCM, HKDF, scrypt, sobre firmado
│   │   ├── keystore.py          identidad + mesh_key + miembros (DPAPI en Windows)
│   │   ├── pairing.py           código de un solo uso / QR
│   │   ├── vault.py             bóveda cifrada + sincronización LWW E2E
│   │   ├── media_server.py      catálogo, streaming Range, tokens HMAC, límite kbps
│   │   ├── probes.py            sondas: audio BT conectado (JBL), batería
│   │   ├── system_control.py    teclas multimedia, volumen, portapapeles, reproductor, avisos
│   │   ├── modules/tv.py        drivers TV: Android TV (ADB), Samsung (WebSocket); extensible
│   │   └── static/index.html    UI web local minimalista
│   └── tests/e2e_mesh.py        prueba de integración de 3 nodos reales
├── android/                     ← 📐 DISEÑADO (siguiente módulo)
│   ├── settings.gradle.kts · build.gradle.kts · gradle/libs.versions.toml
│   ├── core-protocol/           Kotlin puro (JVM): JSON canónico, sobre, HKDF, scrypt, Ed25519
│   │   └── src/test/…           ← ejecuta protocol/test-vectors/v1.json
│   ├── core-mesh/               DatagramSocket broadcast + MulticastLock + NsdManager (mDNS),
│   │                            PeerTable, Router (puerto 1:1 de peers.py/node.py), cliente RPC
│   ├── core-vault/              bóveda: scrypt + AES-GCM; mesh_key envuelta con Android Keystore
│   ├── feature-media/           servidor Ktor/NanoHTTPD (catálogo+stream) y ExoPlayer (media.play)
│   ├── feature-bridge/          BluetoothProfile.A2DP listener → cap audio.bt:*;
│   │                            AudioManager.dispatchMediaKeyEvent / adjustStreamVolume
│   ├── feature-watch/           notify.watch → NotificationCompat (el reloj la refleja);
│   │                            NotificationListenerService opcional para reenviar avisos
│   ├── feature-tv/              ADB por red (librería dadb) para Android TV
│   ├── service/                 MeshForegroundService (tipo connectedDevice|mediaPlayback),
│   │                            arranque en BOOT_COMPLETED, WorkManager de respaldo
│   └── app/                     Jetpack Compose: Nodos · Control · Bóveda · Multimedia · TV ·
│                                Emparejar (escáner QR con CameraX + ML Kit)
└── tools/
    ├── windows-setup.ps1        reglas de firewall + autoarranque (Programador de tareas)
    └── gen_test_vectors.py
```

## 3. Flujo de ejemplo: "Teléfono B sube el volumen de los JBL"

1. Teléfono B: `route({"cap":"audio.bt:jbl"}, "media.key", {"action":"vol_up"})`.
2. Su `PeerTable` sabe por el último latido (≤ 5 s) que **Teléfono A** anuncia `audio.bt:jbl`.
3. B sella un sobre (AES-GCM + Ed25519) y hace `POST http://192.168.43.12:47801/mesh/rpc`.
4. A verifica firma, ventana temporal y anti-replay, ejecuta `dispatchMediaKeyEvent(VOLUME_UP)`
   y responde con un sobre firmado `{"ok":true,"node":"<A>"}`.
5. Si A no responde → failover al siguiente candidato (p. ej. la laptop, si los JBL son multipoint).
6. Si nadie visible tiene la capacidad pero un par la ve por Tailscale, ese par **releva** la orden.

## 4. Flujo: "Reproducir música de la laptop en los JBL desde el Teléfono B"

1. B pide `media.list` a la laptop → catálogo de `musica/`.
2. B resuelve `audio.bt:jbl` → Teléfono A; genera una URL con token HMAC **para A**
   (`/media/stream/musica/rock/x.mp3?t=…`) apuntando a la IP de la laptop.
3. B envía `media.play {url}` a A. A reproduce **directamente desde la laptop**, a ≤ `max_kbps`;
   el audio no pasa por B.

## 5. Decisiones clave

| Decisión | Motivo |
|---|---|
| Broadcast UDP a `255.255.255.255` **y** al broadcast dirigido de cada interfaz | Windows con varios adaptadores (Wi-Fi + Tailscale + VirtualBox) no siempre enruta el limitado; los hotspots Android usan subredes aleatorias |
| mDNS además de broadcast | algunos AP filtran broadcast pero dejan pasar multicast |
| Unicast a `static_peers` | Tailscale no transporta broadcast; con IPs 100.x funciona a cualquier distancia |
| HTTP plano + sobre cifrado/firmado (no TLS) | no hay PKI ni nombres de dominio; la autenticación va en cada mensaje, y es idéntica en UDP y HTTP |
| Capacidades como cadenas con prefijo | enrutamiento trivial, extensible sin cambiar el protocolo |
| LWW con `(updated, origin)` | suficiente para un usuario con pocos dispositivos; determinista |
| Bóveda sincronizada solo con la misma llave maestra | un teléfono robado con la mesh_key no obtiene contraseñas |
