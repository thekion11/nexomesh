# NexoMesh Android

App + servicio en segundo plano que convierte el teléfono en un nodo de la malla, con el mismo
protocolo que el agente Python (`../docs/PROTOCOL.md`).

## Instalar en el teléfono

1. Desde el teléfono abre **github.com/thekion11/nexomesh/releases/tag/ultima** y descarga `NexoMesh.apk`.
2. Ábrelo. Android pedirá permitir «instalar apps desconocidas» desde el navegador: acéptalo.
3. Abre NexoMesh → acepta las notificaciones → pestaña **Ajustes → Permitir en segundo plano**.
   En Samsung, además: *Ajustes → Batería → Límites de uso en segundo plano → Apps que nunca se suspenden → NexoMesh*.
4. Pestaña **Malla**: en la laptop genera un código (*Emparejar → Generar código*) y escríbelo, o
   escanea el QR con la cámara del teléfono.

Las siguientes versiones se instalan encima sin perder el emparejamiento.

## Qué hace hoy

| Función | Estado |
|---|---|
| Descubrimiento (UDP broadcast) + latido firmado cada 5 s, IPs de Tailscale manuales | ✅ |
| Emparejamiento con código o enlace `nexomesh://pair` (QR) | ✅ |
| Cap `audio.bt:jbl` cuando los JBL están conectados al teléfono; teclas multimedia y volumen | ✅ |
| Enrutamiento automático, failover y relevo hacia/desde otros nodos | ✅ |
| Aviso al reloj (`notify.watch`): notificación de alta prioridad que Mi Fitness refleja | ✅ |
| Portapapeles remoto (se borra solo), reproducir una URL de streaming | ✅ |
| Mando de la TV (a través de la laptop, que tiene `adb`) | ✅ |
| Bóveda en el teléfono | ⏳ siguiente versión (la de la laptop funciona) |
| mDNS, escáner QR propio | ⏳ |

## Estructura

| Módulo | Contenido |
|---|---|
| `core-protocol` | Kotlin puro (JVM): JSON canónico, sobre AES-256-GCM + Ed25519, HKDF, scrypt, emparejamiento, `PeerTable`/puntuación. Pasa los vectores de `../protocol/test-vectors/v1.json` y se verifica contra Python (`../tools/check_interop.py`). |
| `app` | `mesh/` (MeshNode = puerto de `node.py`, NodeStore cifrado con Android Keystore, servidor HTTP mínimo), `device/` (audio BT, teclas, volumen, notificaciones, portapapeles), `service/` (servicio en primer plano `connectedDevice`, arranque al encender), `ui/` (Compose). |

```bash
cd android
./gradlew :core-protocol:test :app:assembleDebug
```

## Llave de firma de desarrollo

`app/nexomesh-dev.keystore` está en el repo **a propósito**: así cada APK que compila CI se instala
encima del anterior. Como el repo es público, cualquiera podría firmar un APK que tu teléfono aceptaría
como «actualización», pero solo si tú lo instalas a mano. **Instala NexoMesh únicamente desde la
página de *releases* de este repo.** Antes de distribuirla a terceros, cambia a una llave privada
guardada como secreto de GitHub.

Notas de plataforma:
- Sin `MulticastLock`, Android descarta los broadcasts entrantes con la pantalla apagada (el servicio lo toma).
- Si el teléfono comparte el hotspot, la subred es aleatoria; el broadcast se calcula por interfaz.
- Para que el reloj reciba los avisos, permite NexoMesh en *Mi Fitness → Notificaciones*.
