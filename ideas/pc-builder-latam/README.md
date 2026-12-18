# Simulador PC Builder + Viabilidad Financiera LATAM

**Estado:** idea (18-12-2026). No hay código todavía. Proyecto aparte de NexoMesh.

Cotizador web de PC que junta tres cosas: armar el equipo con validación de compatibilidad, estimar rendimiento en juegos y motores 3D, y calcular qué **sueldo líquido** se necesita para comprarlo de forma responsable, en varios países de Latinoamérica.

Maqueta de referencia: [`maqueta_v2.pdf`](maqueta_v2.pdf) («Edición Comercial v2.0», PDF rellenable). Ejemplo cargado: Chile, sueldo $850.000, gastos fijos $380.000, ahorro $150.000, 12 cuotas precio contado, regla 20 % → build «Gaming 1440p Equilibrado» de $1.350.000, cuota $100.000/mes, sueldo líquido mínimo sugerido $942.500 (viable, 18,2 %); PC B «3D Pro RTX 5070 Ti» de $1.850.000.

## Formato de entrega

Una aplicación web autocontenida: un solo `index.html` con Tailwind CSS por CDN y JavaScript puro (o un componente React completo). Interfaz limpia, responsiva y con modo oscuro. Debe funcionar abriendo el archivo en el navegador.

## Requisitos

### 1. Selector multi-país y moneda

Precios base en USD convertidos al país elegido, con el sueldo mínimo líquido referencial local:

| País | Moneda | Tasa por USD | Sueldo mínimo referencial |
|---|---|---|---|
| Chile | CLP | ~940 | $469.000 |
| México | MXN | ~20,2 | $8.364 |
| Colombia | COP | ~4.350 | $1.423.500 |
| Perú | PEN | ~3,75 | S/ 1.130 |
| Argentina | ARS | ~1.150 | $300.000 |
| Internacional | USD | 1 | $1.200 |

> Cifras de referencia del pedido original; **verificarlas y fecharlas** antes de publicar (tasas y sueldos mínimos cambian).

### 2. Catálogo buscable (8 categorías + periféricos)

Búsqueda por texto en tiempo real, filtro por categoría y **precios editables** por el usuario.

- **CPU:** Ryzen 5 5500, Ryzen 5 5600, Core i5-12400F, Ryzen 5 7600, Ryzen 5 9600X, Ryzen 7 7700X, Ryzen 7 7800X3D, Ryzen 7 9800X3D, Ryzen 9 9950X, Core Ultra 7 265K, Core Ultra 9 285K. Atributos: socket (AM4, AM5, LGA1700, LGA1851), TDP (W), puntaje gaming, puntaje multinúcleo.
- **Placa madre:** A520M, B550M, B550 ATX, H610M, B760M, Z790, A620M, B650M, B650 ATX, X870, Z890. Atributos: socket, tipo de RAM (DDR4/DDR5), formato (mATX/ATX).
- **GPU:** GTX 1650, RX 6600, RTX 3050 6GB, RTX 3060 12GB, RTX 4060 8GB, RX 7600 XT 16GB, RTX 5060 8GB, RTX 5060 Ti 16GB, RTX 5070 12GB, RX 9070 XT 16GB, RTX 5070 Ti 16GB, RTX 5080 16GB, RTX 4090 24GB, RTX 5090 32GB. Atributos: VRAM (GB), TDP (W), puntaje de rasterización, puntaje de render 3D.
- **RAM:** 16/32/64 GB DDR4 y 16/32/64/128 GB DDR5. Atributo: generación.
- **Almacenamiento:** 500 GB, 1 TB, 2 TB y 4 TB NVMe Gen4.
- **Refrigeración:** de serie, aire 120 mm, aire doble torre, líquida AIO 240 mm y AIO 360 mm. Atributos: capacidad de TDP y tamaño de radiador.
- **Gabinete:** mATX compacto, ATX mid-tower, ATX full-tower. Atributos: formatos de placa y radiador soportados.
- **Fuente de poder:** 550 W Bronze, 650 W Bronze, 750 W Gold, 850 W Gold ATX 3.1, 1000 W Gold, 1200 W Platinum. Atributo: watts reales.
- **Opcional:** monitor (sin monitor / usar TV existente $0, 24" 1080p 165 Hz, 27" 1440p 180 Hz, 27" 4K) y periféricos.

### 3. Perfiles prearmados y comparador

- Botones de un clic: **Económico Entrada**, **Desarrollo 3D Entrada** (mucha VRAM/RAM), **Gaming 1440p Equilibrado**, **Desarrollo 3D Pro** (Godot/Blender) y **Entusiasta Tope de Línea**.
- Pestaña **PC A vs PC B**: diferencia de precio, sueldo líquido requerido y ganancia porcentual en FPS y en 3D.

### 4. Compatibilidad en tiempo real

Alertas en verde (compatible) y rojo o amarillo (advertencia):
- Socket de CPU vs placa madre.
- Generación de RAM (DDR4/DDR5) vs placa madre.
- Consumo estimado (TDP CPU + TDP GPU + 100 W base) vs watts de la fuente, con **25 % de margen** recomendado.
- Formato de placa y tamaño de radiador vs gabinete.
- Capacidad del cooler vs TDP del CPU.

### 5. Estimador de rendimiento

- **FPS estimados** en 1080p, 1440p y 4K para: mundo abierto pesado (GTA VI), Cyberpunk 2077 (alto/RT), EA SPORTS FC 27 y competitivos (Valorant/CS2).
- **Desarrollo y render 3D** (escala 1–100 y tiempos relativos): Godot 4 (fluidez del viewport y compilación de shaders), Blender Cycles (velocidad en GPU y tamaño de escena según VRAM) y Unreal Engine 5 (Lumen/Nanite).
- Todo **estimado e ilustrativo**: debe rotularse así en la interfaz.

### 6. Calculadora de sueldo líquido responsable

- **Entradas:** gastos fijos mensuales (arriendo, cuentas, comida), ahorro inicial, modalidad de compra (ahorro al contado en N meses o cuotas con tarjeta con tasa de interés/CAE) y porcentaje máximo saludable del ingreso disponible (15 % a 20 %).
- **Salidas:** costo total del PC, cuota o ahorro mensual, **sueldo líquido mínimo sugerido**, indicador de viabilidad y relación precio/rendimiento.

### 7. Exportación

- **Descargar CSV** (compatible con Excel): piezas, precios, watts, FPS y análisis financiero.
- **Descargar JSON**: estructura de datos completa.
- **Copiar resumen comercial**: texto listo para WhatsApp o clientes.
- **Imprimir / Guardar PDF**: `window.print()` con estilos `@media print` limpios.

## Puntos a definir antes de programar

- Fórmula exacta del sueldo sugerido. La maqueta usa (cuota ÷ regla) más gastos fijos, ajustado por ahorro: hay que dejarla escrita y probada.
- Cómo se calculan los FPS (tabla por GPU y CPU con cuello de botella, o fórmula), para que sean coherentes entre resoluciones.
- Fuente y fecha de corte de precios y tasas (por ejemplo, SoloTodo o SP Digital en Chile).
- Si se publica como página (GitHub Pages o itch) o solo como archivo local.
