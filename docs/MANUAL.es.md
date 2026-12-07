# BusSleuth · Manual en español

*Antes se llamaba «Modbus Diag»: los ajustes y perfiles se migran solos.*

![En vivo](screenshots/es_live.png)

> Descarga, licencia y créditos: ver el [README](../README.md) (en inglés). La app está en español e inglés
> (menú ◐ → Idioma).

| | |
|---|---|
| ![Registros](screenshots/es_registers.png) | ![Gráficas](screenshots/es_charts.png) |
| ![Diagnóstico](screenshots/es_diagnostics.png) | ![DF1](screenshots/es_df1.png) |

Herramienta de escritorio para Windows para diagnosticar **cualquier equipo Modbus** (PLC, medidores,
variadores, controladores de grupo electrógeno, analizadores…). Admite dos medios:
* **RS485:** Modbus RTU con un adaptador USB‑RS485.
* **Ethernet:** Modbus TCP, o RTU sobre TCP a través de una pasarela.

Python 3.10+ · PySide6 · pyserial · pyqtgraph. La pila Modbus está implementada a mano.

## Tres modos de trabajo

Arriba del todo, junto al logo, eliges **qué vas a hacer**. Cada modo muestra solo lo suyo:

| Modo | Para qué | Qué se ve |
|---|---|---|
| **Modbus RTU** (Alt+1) | Leer equipos Modbus por RS485 con adaptador USB | Perfiles, panel serie y pestañas En vivo, Registros, Gráficas, Tramas, Diagnóstico, Escáner |
| **Modbus TCP** (Alt+2) | Leer equipos Modbus por Ethernet o pasarela | Lo mismo, con el panel de IP y puerto |
| **DF1 · Beta** (Alt+3) | Analizar tráfico DF1 de PLC Allen-Bradley | Espacio propio: origen de datos (captura o puerto serie), resultados y diagnóstico. Sin perfiles ni escrituras |

Si cambias de modo con una conexión Modbus o una escucha DF1 en marcha, la aplicación pregunta antes de detenerla. El último modo usado se recuerda.

## Conexión Modbus: serie o TCP

El modo elegido arriba (Modbus RTU o Modbus TCP) ajusta el panel lateral:

* **Serie RS485 · Modbus RTU:** puerto COM, velocidad, paridad y bits de parada.
* **Ethernet · Modbus TCP:** IP o nombre, puerto (502 por defecto) y tipo de trama:
  * **Modbus TCP (MBAP):** lo normal en equipos con Ethernet.
  * **RTU sobre TCP:** para pasarelas Ethernet‑RS485 «transparentes», que reenvían la trama RTU con su CRC.

  El campo Slave ID pasa a llamarse **Unit ID**. En una pasarela TCP→RS485 es el Slave ID del equipo serie.

En TCP también funcionan el sondeo, la lectura agrupada, el registro de tramas, el diagnóstico, el explorador de direcciones y la **reconexión automática**. Si el equipo se reinicia o se cae la red, la aplicación reconecta sola.

Particularidades de TCP:
* **Validación estricta MBAP:** número de transacción, protocolo, longitud, Unit ID y función. Una respuesta atrasada de una petición anterior se marca como no válida.
* **Escáner:** solo barre Unit ID, porque en TCP no hay velocidad ni paridad.
* **Modo solo escucha:** no existe, porque en TCP el equipo solo responde cuando se le pregunta.
* **Diagnóstico:** da pistas propias de TCP, como conexión rechazada, IP sin respuesta, Unit ID incorrecto o tipo de trama equivocado.

## Analizador DF1 (Allen-Bradley) · modo «DF1»

Complemento **pasivo**: interpreta tráfico DF1/PCCC sin enviar nada. Hay dos fuentes:

Tiene su propio panel lateral, con la configuración del puerto serie independiente de la de Modbus. Sin datos cargados, muestra una pantalla de inicio con los pasos y un botón **Ver un ejemplo**.

1. **Captura de red** (**Abrir captura…**, Ctrl+O): un archivo `.pcap` o `.pcapng` de Wireshark con el tráfico entre el PC/SCADA y la pasarela. Se reconocen solos dos casos:
   * **Pasarela serie transparente** (Moxa NPort, Lantronix…): las tramas DF1 van tal cual dentro de TCP.
   * **Interfaz Ethernet/IP** tipo 1761‑NET‑ENI (puerto 44818): por la red viajan mensajes PCCC dentro de EtherNet/IP, sin tramas DF1.
2. **Escucha serie** (**Escuchar**): usa el puerto y los parámetros de su panel lateral y no transmite nunca. Ojo: en RS‑232 punto a punto, para ver los dos sentidos hace falta un cable en Y o un tap.

**Cómo capturar con Wireshark.** Si el SCADA/RSLinx corre en tu PC, captura en tu tarjeta de red con el filtro `host IP_DE_LA_PASARELA`. Si corre en otro equipo, necesitas un puerto espejo en el switch. Guarda como `.pcapng` y ábrelo en el modo DF1.

**Variables (pestaña principal).** Dices qué variables quieres mirar y ves su **valor actual** en tarjetas, como en el «En vivo» de Modbus:
* **Cómo añadirlas:** **＋ Vigilar variable** (Ctrl+N) y escribe la dirección, o haz **doble clic** en la lista **«Detectadas en el tráfico»**, que muestra las direcciones que el SCADA lee o escribe y cuántas veces.
* **Direcciones admitidas:**
  * Enteros, reales y largos: `N7:0`, `F8:1`, `L10:2`.
  * Bits: `B3:0/5` o `B3/17`.
  * Temporizadores, contadores y control: `T4:0` (completo: ACC/PRE y EN TT DN), `T4:0.ACC`, `T4:0.DN`, `C5:1.PRE`, `R6:0.POS`.
  * Entradas y salidas: `I:1/3`, `O:0`.
  * Cadenas: `ST9:0`.
* **Cada variable** admite nombre, unidad, divisor (escala) y decimales.
* **Cada tarjeta muestra:** valor, unidad, cuándo se vio por última vez, si vino de una **lectura** o de una **escritura**, cuántas veces y su mínimo y máximo.
* **Paso del tiempo:** en escucha en vivo, una variable que lleva más de 15 s sin aparecer se atenúa.
* **Por qué hay variables «no vistas»:** el analizador es **pasivo**. Una variable solo se actualiza cuando el SCADA la lee o la escribe; si nunca aparece en el tráfico, la tarjeta lo dice («no vista») en lugar de inventar un valor.
* **Atajos y persistencia:** doble clic para editar, Supr para dejar de vigilar. La lista se recuerda entre sesiones y se puede exportar o importar (JSON).

**Tramas (análisis detallado):**
* **Una fila por evento:** comando, respuesta, ACK, NAK, ENQ, sondeo half‑duplex, ruido o hueco de captura. Incluye nodos origen→destino, número de transacción (TNS), comando, **dirección del PLC** (`N7:0`, `F8:3`, `T4:2.ACC`, `B3:0`…) y **valores decodificados** según el tipo de archivo (enteros, coma flotante, temporizadores con EN/TT/DN, PRE y ACC, bits, cadenas…).
* **Emparejamiento:** cada comando se une con su respuesta por TNS, con el **tiempo de respuesta**. También detecta **reintentos** y **comandos sin respuesta**.
* **Comprobación BCC o CRC‑16:** se **detecta sola**. Avisa si un extremo usa BCC y el otro CRC, y de los bytes 10h sin duplicar.
* **Errores del PLC:** los códigos STS y EXT STS se traducen a texto (dirección inexistente, modo programa…).
* **Identificación:** tipo de procesador, cuando la captura incluye un «Estado de diagnóstico».
* **Panel de detalle:** volcado hexadecimal y campos. Además, estadísticas, **causa probable**, filtros (solo errores, ocultar ACK, búsqueda) y exportación a CSV.

Ejemplos para probarlo sin PLC: `examples/df1_pasarela_tcp.pcap` y `examples/df1_ethernet_ip.pcap` (se regeneran con `python tools/df1_demo_captures.py`).

No soportado por ahora: DH‑485 y DH+ (son otros protocolos), CSP (puerto 2222) y captura de red en vivo (usa Wireshark).

## Temas y atajos de teclado

**Tema e idioma:** el botón **◐** de la cabecera abre el menú de apariencia. **Ctrl+T** recorre los temas:
* **Dark Modern** y **Light Modern**, las paletas oscura y clara de VS Code.
* **Tokyo Night** (azul nocturno), **Sakura** (rosado) y **Ember** (naranja).
* **Solarized Light**.

El cambio de tema es instantáneo, sin desconectar ni perder datos, y se recuerda para la próxima vez.
El **idioma** (español / inglés) se aplica al reiniciar: la app ofrece reiniciarse sola.

**Probar sin hardware:** en el menú **Ayuda → Probar sin hardware**, o eligiendo el puerto **DEMO** en la lista de
puertos, la app se conecta a equipos simulados dentro de ella misma: un medidor de energía (Slave 1, perfil Eastron
SDM630), un HG‑702 (Slave 2) y un ComAp (Slave 5). Sirve para aprender la herramienta o enseñarla.

**Ayuda:** atajos de teclado, carpeta de registros de la app (`bussleuth.log`), copiar información de diagnóstico
para un reporte de fallo y «Acerca de» (versión, licencias).

**Atajos** (lista completa con **F1**):

| Tecla | Acción |
|---|---|
| **Supr** | Eliminar los registros seleccionados (pestaña Registros) |
| Ctrl+N · Intro/F2 · Ctrl+D | Añadir · editar · duplicar registro |
| Ctrl+R · F5 | Leer los seleccionados · leer todo |
| Ctrl+C | Copiar filas seleccionadas (registros o tramas) |
| Ctrl+Intro | Conectar / desconectar |
| Ctrl+P | Pausar / reanudar el sondeo |
| Alt+1 · Alt+2 · Alt+3 | Modo Modbus RTU · Modbus TCP · DF1 |
| Ctrl+1 … Ctrl+6 | Cambiar de pestaña (modos Modbus) |
| Ctrl+O | Abrir captura (modo DF1) |
| Ctrl+N | Vigilar una variable (modo DF1) |
| Ctrl+F · Ctrl+L | Buscar en las tramas · limpiarlas |
| Ctrl+E | Exportar |
| Esc | Cancelar escaneo o exploración |

## Perfiles de dispositivo

Cada equipo o marca tiene su **perfil**:
* La lista de registros.
* Notas.
* La forma de leer: registros por consulta y hueco máximo.
* La consulta que usa el escáner para detectarlo.

El selector de perfil está en la cabecera. Desde el menú **Perfiles ▾** se crean (desde plantilla), duplican, editan, importan, exportan y eliminan. Exportar genera un JSON que puedes compartir.

Cada plantilla es un archivo JSON propio en `modbusdiag/templates/` (verifica siempre con el manual del fabricante):

| Archivo | Equipo | Notas |
|---|---|---|
| `comap_mrs16.json` | ComAp InteliLite NT MRS 16 | Función 03, un objeto por consulta, direcciones tal cual. |
| `hydroguard_hg702.json` | HYDROGUARD HG-702 | Analizador de agua. Slave ID 2, 19200 8E2, direccionamiento por desplazamiento y todo de solo lectura. |
| `generic.json` | Genérico (vacío) | |
| `eastron_sdm630.json` | Eastron SDM630 | Medidor de energía, Float32 en input registers, lectura en bloque. |

Las actualizaciones añaden las plantillas nuevas sin tocar tus perfiles. Cada plantilla se crea una sola vez: si borras el perfil, no vuelve a aparecer. Si venías de la versión 1, tu lista de registros del ComAp se migra sola.

### Direccionamiento por perfil

Hay manuales que dan direcciones como 30000/40000/10000 sin aclarar si son la dirección real o una referencia. Cada perfil elige su modo, y se puede cambiar al vuelo en **Registros → Direccionamiento**:

* **Tal cual**: la dirección del perfil viaja en la trama (30000 → 30000).
* **Desplazamiento**: se resta una base por función (30000 → 0). Bases por defecto: input 30000, holding 40000, discretas 10000, bobinas 0. Se editan en Propiedades.

La tabla muestra siempre «Dirección» (la del perfil) y «En trama» (la real). En el escáner, el modo **Ambas** prueba las dos direcciones en cada combinación, y «Aplicar a la conexión» fija el modo que funcionó.

## Funciones

| Zona | Qué hace |
|---|---|
| **Panel lateral** | Puerto COM (con autodetección al enchufar), velocidad, paridad, bits de parada, Slave ID por defecto, timeout, reintentos, periodo de actualización, pausa entre consultas y reconexión automática. |
| **En vivo** | Una tarjeta por registro: valor escalado y unidad, referencia, crudo en hex y LED de estado. Los Binary16 se muestran como casillas de bits, las bobinas como ON/OFF y los ASCII como texto. |
| **Registros** | Lista del perfil: alta, edición, duplicado y baja. Valor, crudo, hex y binario. Incluye lectura manual de cualquier dirección y función, con «Añadir al perfil», y el panel de escritura protegido. |
| **Gráficas** | Series en tiempo real, ventana de 1 min a 1 h, normalización 0‑100 %, zoom y exportación CSV. |
| **Tramas** | Cada trama TX/RX en hex con milisegundos, esclavo, CRC verificado y nota. Filtros (incluido **Solo ruido**), búsqueda, pausa, copiar y exportar CSV/TXT. Incluye el **modo solo escucha**. |
| **Diagnóstico** | **Identificación del equipo (FC 43/14)**: fabricante, modelo y versión. Contadores de OK, timeouts, CRC, excepciones, inválidas, otro ID, ecos, latencias y bytes, y la **causa probable**. |
| **Escáner → Puerto y Slave ID** | Barre velocidad (9600, 19200, 4800, 38400…), paridad (N/E/O), bits de parada (1/2) y Slave ID (fijo o rango), con la función 01‑04 y la dirección de prueba elegidas (tal cual / desplazada / ambas). Da **una fila por intento**: OK, timeout, CRC malo, trama no válida, otro esclavo, excepción o «el adaptador no admite esta combinación». El botón **«Probar primero 19200 8E2 y 9600 8N1»** prueba solo esas dos combinaciones; en el escaneo completo también van primero. |
| **Escáner → Direcciones** | **Explorador** para equipos sin documentación: barre un rango y muestra qué direcciones responden. Las seleccionadas se añaden al perfil. |
| **Cabecera** | Perfil activo, pausar sondeo, leer todo, grabar cada ciclo en CSV y exportar historial. |

### Lo que cubre de Modbus

* **Lectura:** 01 bobinas, 02 entradas discretas, 03 holding y 04 input.
* **Escritura** (bloqueada por defecto): 05, 06, 15 y 16.
* **Tipos:** U16, I16, Binary16, U32, I32, F32, U64, I64, F64, ASCII (longitud configurable) y Bit.
* **Orden de bytes por registro:** ABCD (estándar), CDAB (palabras invertidas, muy habitual en Float32), BADC y DCBA.
* **Escala:** valor = crudo ÷ divisor + desplazamiento.
* **Direcciones como en el manual.** Se pueden escribir en tres formas:
  * Base 0 (dirección real de la trama).
  * Base 1 («registro 1» = dirección 0).
  * Referencia clásica: 40001 / 30001 / 10001 / 00001 (o 400001…).
  La tabla muestra siempre la dirección real y la referencia. Desfasar la dirección en uno es el error más común entre marcas.
* **Slave ID por registro**, para leer varios equipos del mismo bus con un solo perfil.
* **Lectura agrupada:** une registros contiguos en una sola consulta (mucho más rápido). Si el equipo rechaza un bloque con una excepción, esos registros se leen por separado automáticamente.

### Validación estricta de respuestas

Una trama recibida solo cuenta como **respuesta** si cumple las tres condiciones:
* El 1.er byte es el Slave ID pedido.
* La función es la pedida o la pedida + 0x80 (excepción).
* El CRC es correcto.

Si no las cumple, se muestra en rojo como **«Ruido / trama no válida»** con el motivo exacto (por ejemplo: `CRC recibido AA BB ≠ calculado 12 34`, `función 03h ≠ 04h`, `longitud 7 ≠ 9 esperada`), y nunca se usa como lectura. Casos especiales:
* **Ruido alrededor de una respuesta válida** (típico byte `00` al conmutar el transceptor): se separa y se acepta solo la respuesta válida. Se indica en la nota.
* **CRC con sus dos bytes invertidos**: se rechaza, pero se avisa específicamente.
* **ID y función correctos pero CRC malo**: el diagnóstico apunta a paridad o bits de parada distintos (p. ej. equipo 8E2 y PC 8N1), velocidad algo distinta u otro maestro en el bus.

### Modo solo escucha

En **Tramas → Solo escucha** se abre el puerto con los parámetros del panel y **no se transmite ni un byte**: el bloqueo existe tanto en el worker como en el propio transporte. Cada trama capturada aparece como «ESC» con hora, CRC e interpretación, por ejemplo «Esclavo 5 · función 03 · petición: leer 2 desde dirección 10». Las tramas se separan por silencio de 3,5 caracteres (configurable), y las que llegan pegadas se separan por estructura + CRC. Sirve para ver si el equipo transmite por su cuenta o si hay otro maestro en el bus.

Con adaptadores USB los bytes llegan en paquetes de ~1‑16 ms, así que la marca de tiempo es aproximada. Si ves tramas partidas, sube la separación (p. ej. 10 ms).

### Seguridad: solo lectura por defecto

* Las funciones 05/06/15/16 están bloqueadas tras el interruptor **«Escrituras»**.
* Activarlo pide confirmación, y cada escritura vuelve a pedirla mostrando la trama exacta.
* El bloqueo existe en tres capas: interfaz, worker y cliente (`WriteBlockedError`; no sale ni un byte al bus).
* El interruptor nunca se guarda: arranca bloqueado y se vuelve a bloquear al desconectar.
* Los registros marcados como **solo lectura** en el perfil (todo el HG-702) no se pueden escribir desde el panel de escritura aunque el interruptor esté activado.

### Robustez

* Toda la comunicación corre en un hilo aparte (`QThread`) y se lee un bloque por iteración. La interfaz no se congela.
* **Reconexión automática:** si el adaptador desaparece, se reintenta cada 2 s. Tras 3 timeouts seguidos se comprueba si el puerto sigue en el sistema, para los drivers que no avisan al desenchufar.
* Se detecta y filtra el **eco** de los adaptadores que lo devuelven.
* El silencio de 3,5 caracteres se respeta antes de cada trama, con una pausa entre consultas configurable.
* Los perfiles se guardan automáticamente con escritura atómica en `%APPDATA%\BusSleuth\BusSleuth\profiles\`.
* Las excepciones inesperadas se registran en `%APPDATA%\BusSleuth\BusSleuth\bussleuth.log`.

## Diagnosticar el HYDROGUARD HG-702

1. Elige el perfil **HYDROGUARD HG-702**. El panel se ajusta a 19200 8E2, Slave ID 2.
2. **Escáner → «Probar primero 19200 8E2 y 9600 8N1»**. Viene preparado con la función 04, la dirección 30000 y **Ambas**. Mira la columna Resultado de cada fila:
   * **OK** en «desplazada» o en «tal cual» te dice qué direccionamiento usa el equipo. Selecciona esa fila y pulsa «Aplicar a la conexión».
   * **Excepción 02** en una de las dos: el equipo responde, pero esa dirección no existe (la otra es la buena).
   * **CRC malo / trama no válida**: el equipo transmite, pero algo no cuadra. Usa «Escanear todo» (N/E/O, 1/2 bits de parada) y el modo solo escucha.
   * **Timeout en todo**: cableado A/B, alimentación o Slave ID; amplía el rango de ID.
3. Conecta. Si los Float32 salen absurdos (p. ej. pH 1e‑38), cambia **Registros → Float32 → Swapped (CDAB)**.
4. Las alarmas del colorímetro se ven por nombre en su tarjeta («Sin alarmas» o, en rojo, las activas).
5. Si algo falla: **Tramas → Exportar… → .txt** y envíaselo a quien te ayude. Contiene cada trama con hora, CRC y el motivo exacto de cada rechazo.

## Diagnosticar un equipo nuevo (cualquier marca)

1. Busca en el manual la configuración serie (velocidad, paridad) y el mapa Modbus. Fíjate en si numera desde 0 o desde 1 y si usa holding (03) o input (04).
2. **Perfiles ▾ → Nuevo desde plantilla → Genérico** y renómbralo en **Propiedades…**.
3. Si no sabes la velocidad ni el ID: **Escáner → Puerto y Slave ID**. Conviene que la sonda sea una dirección que exista en el equipo.
4. Conecta. Ve añadiendo registros en **Registros → ＋ Añadir**, escribiendo la dirección tal como aparece en el manual.
5. Si un Float32 sale absurdo, prueba el orden **CDAB**. Si sale la excepción 02, revisa el desfase de 1 o la función.
6. Sin manual: **Escáner → Direcciones** te dice qué existe. **Diagnóstico → Identificar** puede darte fabricante y modelo.

## Ejecutar desde el código

```bat
py -3 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python run.py
```

## Generar el .exe

```bat
build.bat
```

Crea `.venv`, instala dependencias, **pasa los tests** y genera la carpeta `dist\BusSleuth\` con `BusSleuth.exe` (sin consola, con icono y con la versión en Propiedades → Detalles). Se usa carpeta y no un único .exe porque así arranca más rápido y el antivirus no interrumpe la descompresión. No se usa UPX, para evitar falsos positivos del antivirus.

**Instalador:** con [Inno Setup 6](https://jrsoftware.org/isinfo.php) instalado, `build.bat` genera además
`dist\BusSleuth-<versión>-setup.exe` (instalación por usuario, sin permisos de administrador, español/inglés).
En GitHub, el workflow `.github/workflows/build.yml` hace todo esto en cada etiqueta `vX.Y.Z` y deja una release en borrador.

## Prueba con el hardware (ejemplo: ComAp)

1. Conecta el adaptador USB‑RS485: A(+) ↔ A/D+ del ComAp, B(−) ↔ B/D−, y GND común si el adaptador lo tiene. En los extremos del bus, terminación de 120 Ω.
2. Abre la app y elige el puerto COM. Bajo el combo aparece la descripción del driver (CH340, FTDI…).
3. **Escáner:** deja 9600/19200/38400/57600, paridad Ninguna, 1 bit de parada, ID 1‑32 y timeout de 200 ms. Pulsa «Iniciar escaneo». El peor caso dura unos 2 min; si encuentra el equipo antes, para.
4. «Aplicar a la conexión» → **Conectar**. En **En vivo** deberían aparecer RPM, tensiones, etc.
5. Comprueba cada valor contra la pantalla del ComAp y corrige los divisores. Guarda tu lista con «Guardar JSON…».
6. Si algo falla, mira **Diagnóstico** (causa probable) y **Tramas** (bytes exactos).

| Síntoma | Causa más probable |
|---|---|
| Solo timeouts | Velocidad o Slave ID → Escáner. Si el escáner no encuentra nada: intercambia A/B. |
| Bytes que no cuadran o errores CRC al 100 % | Velocidad o paridad distinta, o A/B invertido. |
| Funciona pero con timeouts/CRC intermitentes | Terminación, masa, cable o ruido. Sube «Entre consultas» o el timeout. |
| Excepción 02 | Dirección inexistente (¿desfase de 1? ¿03 o 04?) o cantidad no admitida. |
| Excepción 01 | Función no soportada: prueba 03↔04 o 01/02. |
| Valores absurdos en 32 bits | Orden de bytes: prueba CDAB. |

### Probar sin el equipo (simulador)

`tools/simulator.py` simula tres equipos:
* `--device comap`: reglas del ComAp.
* `--device meter`: medidor Float32 con bobinas, entradas e identificación FC 43.
* `--device hg702`: el analizador. Con `--literal` usa direcciones tal cual y con `--swapped`, Float32 CDAB.

Y admite fallos inyectables:
* `--junk`: byte de ruido antes de cada respuesta.
* `--swap-crc`: CRC con los bytes invertidos.
* `--chatter N`: transmite por su cuenta cada N s.

Para probar TCP no hace falta nada más: `python tools\simulator.py --device hg702 --tcp 5020 --slave 2` y conecta la app a `127.0.0.1`, puerto `5020` (añade `--rtu-over-tcp` para simular una pasarela transparente).

Para usarlo por puerto serie en Windows hace falta un par de puertos virtuales [com0com](https://com0com.sourceforge.net/) (p. ej. COM10↔COM11) o un segundo adaptador USB‑RS485:

```bat
python tools\simulator.py --device hg702 --port COM11 --baud 19200 --parity E --stopbits 2 --slave 2 -v
```

Luego conecta la app a COM10. También admite `--echo` (simula un adaptador con eco) y `--latency`.

## Tests

```bat
pip install -r requirements-dev.txt
python -m pytest -q tests
```

Cubren:
* CRC, tipos y JSON.
* Órdenes de bytes, referencias, perfiles y migración desde la v1.
* Cliente contra el simulador: timeouts, CRC, eco, A/B invertido, otro esclavo, bits, bobinas, FC 43 y bloqueo de escritura.
* Lectura agrupada con vuelta automática a lectura individual, y explorador de direcciones.
* Worker: escáner, cancelación, sondeo y escritura.
* Puerto serie real sobre pty con desconexión y reconexión (solo Linux, requiere `socat`).
* Recorrido completo de la interfaz en modo offscreen.

## Arquitectura

```
modbusdiag/
  transport/        Solo bytes: Transport (abstracto), SerialTransport (pyserial), TcpTransport (socket)
  core/
    crc.py          CRC16 Modbus
    pdu.py          PDU independientes del transporte (01-06, 15, 16, 43/14, excepciones)
    framer.py       RtuFramer (dirección + PDU + CRC) y MbapFramer (Modbus TCP); validación estricta
    client.py       ModbusClient: transacciones, reintentos, eco, bloqueo de escritura, eventos de trama
    registers.py    RegisterDef, tipos, orden de bytes, referencias 4xxxx, escala
    profiles.py     Perfiles de dispositivo, plantillas y almacenamiento
    stats.py        Contadores y diagnose() → pistas de causa probable
    history.py, csvlog.py
  worker.py         QThread: cola de comandos, plan de lectura agrupada, escáner, explorador, reconexión
  sim.py            Simuladores (genérico, ComAp, medidor, HG-702) + transporte en memoria con fallos inyectables
  df1/              Analizador DF1/PCCC: link.py (DLE, BCC/CRC), pccc.py (comandos y datos),
                    enip.py (PCCC en EtherNet/IP), capture.py (pcap/pcapng + TCP), analyzer.py
  ui/               Interfaz PySide6 (tema oscuro)
```

El cliente Modbus, el worker, los registros, las estadísticas y la interfaz no saben qué medio se usa: `make_transport()` elige el transporte según la configuración y `framer_for()` elige el formato de trama (RTU o MBAP).
