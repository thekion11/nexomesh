# Protocolo NexoMesh v1

Especificación normativa. La implementación de referencia es `agent-py/nexo_agent/`; el
cliente Android debe ser compatible byte a byte. JSON Schema formal en
[`protocol/schemas/nexomesh-v1.schema.json`](../protocol/schemas/nexomesh-v1.schema.json).

## 0. Convenciones

| Elemento | Definición |
|---|---|
| `b64` | Base64 **URL-safe sin relleno** (`=` eliminado) |
| JSON canónico | claves ordenadas, separadores `,` `:` sin espacios, UTF-8 sin escapar (`ensure_ascii=false`) |
| `node_id` | primeros 16 hex de `SHA-256(clave_pública_Ed25519_raw_32B)` |
| `ts` | milisegundos Unix (UTC) |
| Puertos | UDP **47800** (descubrimiento), TCP **47801** (RPC, emparejamiento, streaming, UI local) |

## 1. Claves

```
mesh_key (32 B aleatorios, creada al fundar la malla, se reparte al emparejar)
 ├─ HKDF-SHA256(info="nexomesh/transport/v1")   → transport_key  (AES-256-GCM de sobres)
 └─ HKDF-SHA256(info="nexomesh/media-token/v1") → media_key      (HMAC de URLs de streaming)

identidad del nodo: Ed25519 (privada solo en el nodo; pública en la lista de miembros)

llave maestra (la escribe el usuario; la MISMA en todos sus dispositivos)
 ├─ scrypt(N=2^15,r=8,p=1, sal aleatoria por nodo)   → vault_key  (bóveda en disco)
 └─ scrypt(N=2^15,r=8,p=1, sal="nexomesh/vault-sync/v1") → sync_key (E2E de entradas en tránsito)
```
HKDF se usa con `salt = None` (32 ceros).

## 2. Sobre (envelope) — todo tráfico entre miembros

```json
{
  "v": 1,
  "mesh": "9aaa4c5669f0",
  "from": "fafe5b11c91aba71",
  "ts": 1764642824123,
  "nonce": "q3V0b2NhbGVz",
  "ct": "<b64 AES-256-GCM(transport_key, nonce, JSON canónico del inner, AAD)>",
  "sig": "<b64 Ed25519(priv_from, JSON canónico de {v,mesh,from,ts,nonce,ct})>"
}
```
- **AAD** del cifrado = JSON canónico de `{"v","mesh","from","ts"}`.
- `nonce`: 12 bytes aleatorios por sobre.

**Validación (en este orden, si falla cualquiera se descarta el sobre):**
1. `v == 1` y `mesh` es el de mi malla.
2. `|ahora − ts| ≤ 60 000 ms`.
3. `from` está en la lista de miembros y no está revocado.
4. La firma Ed25519 es válida.
5. El descifrado AES-GCM se autentica.
6. Anti-replay: `(from, nonce)` no se ha visto en los últimos 150 s.

Por HTTP, un sobre inválido se responde con `401`.

## 3. Descubrimiento y latido (UDP 47800)

Cada nodo emparejado envía cada **5 s** un sobre cuyo inner es:

```json
{
  "type": "heartbeat",
  "seq": 812,
  "body": {
    "name": "TelefonoA", "platform": "android", "ver": "0.1.0",
    "port": 47801,
    "addrs": ["192.168.43.12", "100.101.7.3"],
    "caps": ["media.control", "audio.out", "clipboard", "notify",
             "audio.bt:jbl", "watch.notify:xiaomi", "media.share:musica", "vault.unlocked"],
    "details": {"audio.bt:jbl": {"device": "JBL Tune 510BT", "connected": true}},
    "battery": {"pct": 76, "plugged": false},
    "vault": {"unlocked": true, "digest": "3be1c2f0a9d14e77"},
    "members_hash": "0c1d55e2b7a4f019",
    "boot": "a1b2c3",
    "uptime": 3600
  }
}
```

**Destinos de envío**, todos a la vez: `255.255.255.255`, el broadcast dirigido de cada interfaz
(p. ej. `192.168.43.255` en un hotspot), los `static_peers` (IPs Tailscale `100.64.0.0/10`), los
nodos descubiertos por mDNS (`_nexomesh._udp.local.`, TXT `m=<mesh_id[:6]>`) y los pares remotos
ya conocidos (unicast, para mantener el enlace fuera de la LAN).

**Vida:** un par está vivo si su último latido válido tiene menos de `peer_timeout_s` (16 s, es
decir, 3 latidos perdidos). La IP de origen del datagrama es la dirección preferida para RPC.

**Reacciones al latido:**
- `members_hash` distinto del mío → `members.get` a ese par (máx. 1 vez cada 15 s).
- ambos `vault.unlocked` y `digest` distinto → sincronización de bóveda (máx. 1 vez cada 10 s).

### 3.1 Catálogo de capacidades

| Capacidad | Significado | Quién la anuncia |
|---|---|---|
| `media.control` | teclas multimedia/volumen del SO | todos |
| `audio.out` | puede reproducir audio | todos |
| `audio.bt:<alias>` | audífonos BT **conectados ahora** (alias = patrón, p.ej. `jbl`) | quien los tenga |
| `watch.notify:<marca>` | nodo vinculado al reloj | Android con Mi Fitness/Zepp |
| `tv:<alias>` | puede controlar esa TV | nodos con la TV configurada |
| `media.share:<nombre>` | expone esa carpeta | nodos con carpetas autorizadas |
| `clipboard`, `notify` | portapapeles / aviso local | todos |
| `vault.unlocked` | bóveda abierta (puede sincronizar) | dinámico |

**Coincidencia:** pedir `X` casa con `X`, `X:*` y `X.*` (`audio.bt` casa con `audio.bt:jbl`).

## 4. Enrutamiento dinámico (Nodo Puente)

Un destino (`to`) es uno de:
```json
{"node": "fafe5b11c91aba71"}     // nodo concreto ("self" = local)
{"cap": "audio.bt:jbl"}          // quien tenga la capacidad AHORA
null                             // local
```

Resolución de `{"cap": C}`:
1. Candidatos = nodo local + pares vivos que anuncian `C`.
2. Puntuación: base 100; **+30 local**; batería: enchufado **+15**, si no `pct/10` y **−40 si < 15 %**;
   sin batería (sobremesa) +15; **−edad del latido (s, máx. 15)**; **−RTT/20 (máx. 10)**.
3. Se intenta en orden; si un candidato falla (red o error), se pasa al siguiente (**failover**).
4. Si **nadie visible** la anuncia y `hops > 0`, se envía la orden a los pares vivos con el mismo
   `to`: un par que la vea (p. ej. por Tailscale) la reenvía (**relevo**, máx. 2 saltos; `path`
   evita bucles).

## 5. RPC (HTTP `POST /mesh/rpc`, cuerpo = sobre)

Petición (inner):
```json
{"type": "cmd", "id": "9f1c2a7b3d4e5f60", "action": "media.key",
 "args": {"action": "vol_up", "steps": 2},
 "to": {"cap": "audio.bt:jbl"}, "hops": 1, "path": ["<node_id_origen>"]}
```
Respuesta (inner de un sobre firmado por quien responde):
```json
{"type": "cmd.result", "id": "9f1c2a7b3d4e5f60", "ok": true,
 "node": "<quien ejecutó>", "via": ["<puentes intermedios>"], "result": {"ok": true, "action": "vol_up"}}
{"type": "cmd.result", "id": "9f1c2a7b3d4e5f60", "ok": false, "error": "TV no configurada en este nodo"}
```
El emisor verifica que `id` coincide.

### 5.1 Acciones

| `action` | `args` | `result` |
|---|---|---|
| `ping` | `{}` | `{"pong": ts}` |
| `system.info` | `{}` | cuerpo de latido |
| `media.key` | `{"action": "play_pause\|next\|prev\|stop\|vol_up\|vol_down\|mute", "steps": 1..25}` | `{"ok": true}` |
| `media.volume` | `{"level": 0..100}` | `{"ok": true, "level": n, "approx"?: true}` |
| `media.play` | `{"url": "http(s)://…", "title"?: str}` | `{"ok": true, "player": "mpv\|vlc\|ffplay\|browser\|exoplayer"}` |
| `media.stop` | `{}` | `{"ok": true}` |
| `media.list` | `{"share"?: str, "path"?: str}` | sin `share`: `{"shares":[{"name","max_kbps"}]}`; con `share`: `{"share","path","dirs":[{"name","path"}],"files":[{"name","path","size"}]}` |
| `clipboard.set` | `{"text": str, "clear_after": s}` | `{"ok": true}` |
| `notify.show` | `{"title": ≤120, "body": ≤500}` | `{"ok": true}` |
| `notify.watch` | `{"title", "body", "app"?: str}` | `{"ok": true}` (Android publica una notificación que el reloj refleja) |
| `tv.key` | `{"tv": alias, "key": power\|home\|back\|up\|down\|left\|right\|ok\|vol_up\|vol_down\|mute\|play_pause\|next\|prev\|ch_up\|ch_down\|menu\|input}` | `{"ok": true}` |
| `tv.launch` | `{"tv": alias, "app": "youtube\|netflix\|spotify\|prime\|<paquete/appId>"}` | `{"ok": true}` |
| `members.get` | `{}` | `{"members": {node_id: {"pub","name","added","platform"}}, "revoked": [node_id]}` |
| `vault.sync` | `{"manifest": {entry_id: [updated, origin]}}` | `{"entries": SealedEntries, "want": [entry_id]}` |
| `vault.push` | `{"entries": SealedEntries}` | `{"merged": n}` |

## 6. Sincronización de bóveda

`SealedEntries = {"nonce": b64, "ct": b64 AES-256-GCM(sync_key, nonce, JSON canónico de [Entry], AAD="vault-sync")}`

```json
Entry = {"id": "hex32", "type": "password|wifi|token|note", "title": "...", "username": "...",
         "secret": "...", "url": "...", "ssid": "...", "security": "WPA|WEP|nopass",
         "notes": "...", "tags": [], "updated": 1764642824123, "origin": "<node_id>", "deleted": false}
Lápida  = {"id": "...", "type": "...", "deleted": true, "updated": ..., "origin": "..."}
```

**Resolución:** gana `(updated, origin)` mayor en orden lexicográfico (Last-Writer-Wins, desempate
determinista). Flujo X→Y: X envía su manifiesto; Y responde con las entradas en que gana Y y los ids
en que gana X; X fusiona y hace `vault.push` de las pedidas. Tras un cambio local se empuja a todos
los pares con la bóveda desbloqueada. Si la llave maestra difiere, `sync_key` difiere y el
descifrado falla: los secretos **no** se filtran.

## 7. Emparejamiento (fuera de la malla, antes de tener mesh_key)

Código: 10 símbolos Crockford Base32 (`0-9A-Z` sin `I L O U`, ≈ 50 bits), mostrado `XXXXX-XXXXX`.
Normalización: mayúsculas, quitar `-` y espacios, `O→0`, `I/L→1`. Validez **120 s**, **un solo
uso**, máx. **5** intentos fallidos.

`pair_key = scrypt(código_normalizado, sal = "nexopair:" + pid, N=2^15, r=8, p=1)`

1. **Baliza** (UDP, texto plano, cada 2 s mientras la ventana está abierta):
   `{"nexopair": 1, "pid": "3bc55fb9", "name": "Laptop", "port": 47801, "ttl": 97}`
2. **QR** (alternativa sin baliza): `nexomesh://pair?pid=3bc55fb9&c=5K8ZCTJPQN&h=192.168.1.5,100.101.7.3&p=47801`
3. Joiner → `POST /pair/join`:
   `{"pid", "nonce", "ct": AES-GCM(pair_key, JSON {node_id, pub, name, platform, ts}, AAD="join:"+pid)}`
4. Anfitrión → `200 {"nonce", "ct": AES-GCM(pair_key, JSON welcome, AAD="welcome:"+pid)}` con
   `welcome = {"mesh_id", "mesh_key": b64, "members", "revoked", "inviter"}`; error = `403 {"detail"}`.
5. El anfitrión añade al joiner como miembro; el resto lo aprende vía `members_hash` → `members.get`
   (unión con revocaciones permanentes, tipo 2P-Set).

## 8. Streaming multimedia (HTTP `GET /media/stream/{share}/{path}?t=TOKEN`)

`TOKEN = exp "." for_node "." b64(HMAC-SHA256(media_key, "{owner}|{share}|{path}|{exp}|{for_node}")[:20])`

- Lo puede generar cualquier miembro (todos derivan `media_key`); TTL 6 h.
- El propietario comprueba HMAC, caducidad, que `for_node` está en `allow` del recurso, y que la
  ruta resuelta no sale de la carpeta autorizada.
- Soporta `Range` (`206`), `Accept-Ranges: bytes`. Ritmo limitado a `max_kbps` del recurso.
- Así el **nodo puente** (el que tiene los JBL) reproduce directamente desde el propietario, aunque
  la orden la diera un tercero.

## 9. Superficie HTTP local (solo el propio equipo)

`/`, `/api/*`, `/ui/ws` exigen: IP de cliente loopback, cabecera `Host` local (anti DNS-rebinding)
y en `/api/*` cabecera `X-Nexo: 1` (anti-CSRF). La app Android implementa su UI nativa y no
necesita esta superficie.
