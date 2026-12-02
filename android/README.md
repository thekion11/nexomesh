# NexoMesh Android (diseño, siguiente módulo)

Implementación Kotlin del mismo protocolo (`../docs/PROTOCOL.md`). La regla de oro es que
`core-protocol` pase **todos** los vectores de `../protocol/test-vectors/v1.json` antes de seguir.

| Módulo | Contenido | APIs Android |
|---|---|---|
| `core-protocol` | JSON canónico, sobre, HKDF, scrypt, Ed25519, AES-GCM | `javax.crypto`, Ed25519 nativo (API 33+) o BouncyCastle |
| `core-mesh` | descubrimiento, `PeerTable`, `Router` (puerto 1:1 de `peers.py`/`node.py`), cliente RPC | `DatagramSocket` + `WifiManager.MulticastLock`, `NsdManager`, OkHttp |
| `core-vault` | bóveda y sincronización LWW; `mesh_key` envuelta con Android Keystore | `KeyStore("AndroidKeyStore")`, BiometricPrompt para desbloquear |
| `feature-bridge` | cap `audio.bt:<alias>` mientras A2DP esté conectado; `media.key` / `media.volume` | `BluetoothProfile.A2DP`, `ACTION_CONNECTION_STATE_CHANGED`, `AudioManager.dispatchMediaKeyEvent` |
| `feature-media` | servidor de catálogo y streaming; `media.play` | Ktor CIO o NanoHTTPD, Media3 ExoPlayer |
| `feature-watch` | `notify.watch` → notificación local, que Mi Fitness/Zepp Life refleja en el reloj Xiaomi | `NotificationCompat`, `NotificationListenerService` (opcional) |
| `feature-tv` | control de Android TV por ADB en red | librería `dadb` |
| `service` | `MeshForegroundService` (tipo `connectedDevice` y `mediaPlayback`), arranque en `BOOT_COMPLETED` | exención de optimización de batería |
| `app` | UI Compose: Nodos · Control · Bóveda · Multimedia · TV · Emparejar (QR) | CameraX + ML Kit Barcode |

Notas de plataforma:
- Sin `MulticastLock` Android descarta los broadcasts entrantes con la pantalla apagada.
- En el teléfono que comparte hotspot, la interfaz es `ap0`/`swlan0` con subred aleatoria: calcula el
  broadcast desde `NetworkInterface.getInterfaceAddresses()`.
- Para que el reloj reciba los avisos, la app debe estar permitida en Mi Fitness → Notificaciones.
