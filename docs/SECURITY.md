# Seguridad de NexoMesh

## Modelo de amenazas

| Adversario | Qué puede hacer | Defensa |
|---|---|---|
| Otro usuario del Wi-Fi familiar (pasivo) | capturar todo el tráfico | sobres AES-256-GCM; latidos cifrados (ni siquiera ve qué dispositivo tiene los JBL) |
| Otro usuario del Wi-Fi (activo) | inyectar, repetir o modificar paquetes | firma Ed25519 por nodo + lista de miembros; ventana de ±60 s + caché de nonces (anti-replay) |
| Vecino durante el emparejamiento | capturar el intercambio y atacar el código offline | código de ≈50 bits + scrypt (2^50 × scrypt es inviable), 120 s, un solo uso, 5 intentos |
| Web maliciosa en tu navegador | atacar `localhost:47801` (CSRF / DNS rebinding) | UI solo loopback + `Host` local + cabecera `X-Nexo` obligatoria + WS con `Origin` local |
| Robo de un teléfono emparejado | usar su mesh_key | revocar el nodo; la bóveda sigue cifrada con tu llave maestra y la sincronización exige esa llave |
| Robo/copia del disco de la laptop | leer `node.key` | DPAPI ligado a tu usuario de Windows; `vault.json` cifrado con scrypt + AES-GCM |
| Nodo malicioso emparejado | pedir streaming de cualquier carpeta | solo carpetas declaradas en `media_shares`, listas `allow` por node_id, anti path-traversal |

## Primitivas

- **AES-256-GCM** (nonce aleatorio de 96 bits), **Ed25519**, **HKDF-SHA256**, **scrypt N=2^15**,
  **HMAC-SHA256** truncado a 160 bits para tokens de streaming. Todas de la librería `cryptography`
  (OpenSSL). Se eligió AES-GCM en lugar de Fernet porque autentica datos asociados (cabeceras) y
  existe de forma nativa en Android (`javax.crypto`), lo que simplifica la interoperabilidad.

## Límites conocidos (léelos)

1. **Revocar no expulsa criptográficamente.** Un nodo revocado deja de ser aceptado por los demás
   (su firma ya no está en la lista), pero conoce la `mesh_key` y podría *leer* tráfico capturado.
   Para expulsión total: crea una malla nueva y vuelve a emparejar (rotación de mesh_key; automatizarla
   es trabajo futuro).
2. **La UI local no tiene contraseña propia**: cualquiera con sesión en tu Windows puede usarla.
   La bóveda sí exige la llave maestra y se bloquea sola tras 10 min.
3. **Reloj del sistema**: los sobres caducan a los 60 s; si un dispositivo tiene la hora muy
   desfasada, sus mensajes se descartarán (activa la hora automática).
4. **Aislamiento de clientes del AP**: algunos routers impiden que los clientes Wi-Fi se vean entre sí.
   Ningún software lo evita sin acceso al router: usa el hotspot del teléfono o Tailscale.
5. Las URLs de streaming viajan con su token por HTTP en la LAN: alguien que las capture podría
   reproducir *ese archivo* hasta que caduque (6 h). No dan acceso a nada más.
6. El portapapeles se limpia solo a los 30 s, pero otras apps del dispositivo pueden leerlo antes.
