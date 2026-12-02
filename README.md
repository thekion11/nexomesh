# NexoMesh

Malla P2P personal sin servidor para controlar tus dispositivos entre sí: control multimedia
enrutado dinámicamente al dispositivo que tenga tus audífonos Bluetooth, bóveda de contraseñas
sincronizada y cifrada, streaming local de tus carpetas, control de la Smart TV y avisos al reloj.

- **Sin router ni configuración de red**: descubrimiento por UDP broadcast + mDNS en cualquier Wi-Fi
  o hotspot; IPs de Tailscale para usarlo fuera de casa.
- **Sin servidor central**: cada nodo anuncia sus capacidades cada 5 s; las órdenes van a una
  *capacidad* (`audio.bt:jbl`) y llegan solas al nodo que la tenga, con failover y relevo.
- **Cifrado de extremo a extremo**: AES-256-GCM + firmas Ed25519, emparejamiento con código/QR de un
  solo uso, bóveda con llave maestra (scrypt).

| Componente | Estado |
|---|---|
| `agent-py/` — Agente Nodal Python (laptop Windows; también Linux/macOS) | ✅ funcional y probado |
| `protocol/` — JSON Schema + vectores de prueba | ✅ |
| `android/` — app + servicio en segundo plano (Kotlin) | ✅ APK en [releases → ultima](https://github.com/thekion11/nexomesh/releases/tag/ultima) ([cómo instalar](android/README.md)) |

Documentación: [Arquitectura](docs/ARCHITECTURE.md) · [Protocolo](docs/PROTOCOL.md) · [Seguridad](docs/SECURITY.md)

## Prueba en tu laptop (Windows) en 3 pasos

1. Instala **Python 3.12** desde python.org y marca **"Add python.exe to PATH"**.
2. Descomprime `nexomesh` y haz doble clic en **`diagnostico.bat`**, con los **JBL Tune 770NC
   conectados a la laptop**. La primera vez prepara el entorno (1–2 min), luego comprueba cada pieza
   (red, firewall, detección de los JBL, portapapeles, teclas multimedia, notificaciones, Wi-Fi y TV)
   y guarda `%APPDATA%\NexoMesh\diagnostico.txt`. **Ese archivo no contiene contraseñas: envíalo.**
3. Haz doble clic en **`iniciar.bat`**: se abre `http://127.0.0.1:47801/`. Si Windows Firewall
   pregunta, marca **Redes privadas** (y **públicas** si usas el hotspot del móvil).

**Smart TV MasterG (Android TV):** en la TV, *Ajustes → Preferencias del dispositivo → Información →
pulsa 7 veces «Compilación»*. Después, en *Opciones de desarrollador*, activa la **depuración USB y por
red**. Con la TV en el mismo Wi-Fi, haz doble clic en **`configurar-tv.bat`**: busca la TV, descarga
`adb` oficial de Google si falta, te pide aceptar el aviso en la TV y la guarda como «sala».

Para reglas de firewall fijas y arranque automático (opcional, PowerShell como administrador de tu laptop):
`powershell -ExecutionPolicy Bypass -File tools\windows-setup.ps1`

### Configuración

Se guarda en `%APPDATA%\NexoMesh\config.json` (se crea al primer arranque; ver
[`config.example.json`](agent-py/config.example.json)):

- `bt_audio_patterns`: `["JBL"]` → la capacidad `audio.bt:jbl` aparece mientras haya un dispositivo
  de audio conectado cuyo nombre contenga "JBL".
- `media_shares`: carpetas autorizadas para streaming, con `max_kbps` y una lista `allow`.
- `tvs`: `{"alias":"sala","kind":"androidtv","host":"192.168.1.50"}` (ADB por red) o `"samsung"`.
- `static_peers`: IPs de Tailscale (`100.x.y.z`) de tus otros nodos para usarlos a distancia.

### Primer uso

1. **Emparejar** → *Generar código*: aparece `XXXXX-XXXXX` y un QR (válidos 120 s, un solo uso).
2. En el otro dispositivo: *Unirme* con el código (se busca solo en la red) o pegando o escaneando el QR.
3. **Bóveda**: créala con la **misma llave maestra** en todos los dispositivos; así se sincroniza.
4. **Control**: destino *"Auto → quien tenga audífonos BT"*, y los botones van al nodo correcto.

### Probar sin un segundo dispositivo

Se pueden lanzar dos agentes en la misma máquina con directorios de datos distintos
(comparten el puerto UDP):

```bash
python -m nexo_agent --data ./nodoA run --name TelefonoA --http-port 48001 --fake-bt "jbl=JBL Tune 510BT"
```

```bash
python -m nexo_agent --data ./nodoB run --name TelefonoB --http-port 48002 --cap watch.notify:xiaomi
```

La prueba de integración con 3 nodos reales (emparejamiento, enrutamiento, failover, bóveda,
streaming, seguridad):

```bash
cd agent-py
python tests/e2e_mesh.py
```

## Solución de problemas

| Síntoma | Causa probable |
|---|---|
| Los nodos no se ven en el Wi-Fi de casa | el router aísla a los clientes (*AP isolation*): usa el hotspot del móvil o Tailscale |
| Se ven, pero las órdenes fallan | firewall bloquea TCP 47801 → ejecuta `tools/windows-setup.ps1` |
| No aparece `audio.bt:jbl` | el nombre del dispositivo no contiene el patrón → revisa *Nodos → dispositivos de audio* y `bt_audio_patterns` |
| "sobre fuera de ventana temporal" | la hora de algún dispositivo está desfasada más de 60 s |
| TV Android no responde | activa *Depuración por red* en la TV, instala `adb` y acepta el diálogo la primera vez |
