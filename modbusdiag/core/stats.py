"""Contadores de diagnóstico y pistas de causa probable."""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from dataclasses import dataclass

from .pdu import exception_text
from ..i18n import tr


@dataclass
class Hint:
    level: str      # "ok" | "info" | "warn" | "error"
    title: str
    detail: str


class DiagStats:
    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.requests = 0
            self.ok = 0
            self.timeouts = 0
            self.crc_errors = 0
            self.exceptions: Counter[int] = Counter()
            self.invalid = 0
            self.wrong_slave: Counter[int] = Counter()
            self.echoes = 0
            self.transport_errors = 0
            self.bytes_tx = 0
            self.bytes_rx = 0
            self.latencies: deque[float] = deque(maxlen=500)
            self.recent: deque[str] = deque(maxlen=50)   # resultado de las últimas peticiones
            self.garbage: deque[bytes] = deque(maxlen=30)
            self.consecutive_timeouts = 0
            self.plausible_crc = 0       # ID y función correctos pero CRC malo
            self.swapped_crc = 0         # CRC válido con sus bytes invertidos
            self.junk_bytes = 0          # bytes de ruido descartados alrededor de respuestas válidas
            self.junk_events = 0
            self.last_error = ""
            self.started = time.time()
            self.version = 0

    def _bump(self, outcome: str) -> None:
        self.recent.append(outcome)
        self.version += 1

    # -- registro de eventos (llamados desde el hilo del worker) ----------------------
    def record_request(self, nbytes: int) -> None:
        with self._lock:
            self.requests += 1
            self.bytes_tx += nbytes

    def record_rx_bytes(self, nbytes: int) -> None:
        with self._lock:
            self.bytes_rx += nbytes

    def record_ok(self, latency: float) -> None:
        with self._lock:
            self.ok += 1
            self.latencies.append(latency)
            self.consecutive_timeouts = 0
            self._bump("ok")

    def record_timeout(self) -> None:
        with self._lock:
            self.timeouts += 1
            self.consecutive_timeouts += 1
            self.last_error = "Timeout"
            self._bump("timeout")

    def record_crc_error(self, raw: bytes, plausible: bool = False, swapped: bool = False) -> None:
        with self._lock:
            self.crc_errors += 1
            self.plausible_crc += plausible
            self.swapped_crc += swapped
            self.garbage.append(raw)
            self.consecutive_timeouts = 0
            self.last_error = tr("CRC incorrecto")
            self._bump("crc")

    def record_exception(self, code: int, latency: float) -> None:
        with self._lock:
            self.exceptions[code] += 1
            self.latencies.append(latency)
            self.consecutive_timeouts = 0
            self.last_error = tr("Excepción {code:02X}h").format(code=code)
            self._bump("exception")

    def record_invalid(self, raw: bytes) -> None:
        with self._lock:
            self.invalid += 1
            self.garbage.append(raw)
            self.consecutive_timeouts = 0
            self.last_error = tr("Respuesta inválida")
            self._bump("invalid")

    def record_wrong_slave(self, unit: int) -> None:
        with self._lock:
            self.wrong_slave[unit] += 1
            self.consecutive_timeouts = 0
            self.last_error = tr("Respondió el esclavo {unit}").format(unit=unit)
            self._bump("wrong_slave")

    def record_junk(self, nbytes: int) -> None:
        with self._lock:
            self.junk_bytes += nbytes
            self.junk_events += 1

    def record_echo(self) -> None:
        with self._lock:
            self.echoes += 1

    def record_transport_error(self, msg: str) -> None:
        with self._lock:
            self.transport_errors += 1
            self.last_error = msg
            self._bump("transport")

    # -- consulta ---------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            lat = list(self.latencies)
            return {
                "requests": self.requests, "ok": self.ok, "timeouts": self.timeouts,
                "crc_errors": self.crc_errors, "exceptions": dict(self.exceptions),
                "exceptions_total": sum(self.exceptions.values()),
                "invalid": self.invalid, "wrong_slave": dict(self.wrong_slave),
                "echoes": self.echoes, "transport_errors": self.transport_errors,
                "bytes_tx": self.bytes_tx, "bytes_rx": self.bytes_rx,
                "lat_avg": sum(lat) / len(lat) if lat else None,
                "lat_min": min(lat) if lat else None,
                "lat_max": max(lat) if lat else None,
                "recent": list(self.recent),
                "garbage": list(self.garbage),
                "consecutive_timeouts": self.consecutive_timeouts,
                "plausible_crc": self.plausible_crc, "swapped_crc": self.swapped_crc,
                "junk_bytes": self.junk_bytes, "junk_events": self.junk_events,
                "last_error": self.last_error,
                "version": self.version,
            }


def _inversion_score(frames: list[bytes]) -> float:
    """Fracción de bytes 'sospechosos' de polaridad invertida.

    Con A/B invertido el UART ve la línea en reposo como break continuo y sus bytes
    salen casi todo ceros o casi todo unos (0x00, 0x80, 0xFF, 0xFE...).
    """
    data = b"".join(frames)
    if not data:
        return 0.0
    suspicious = sum(1 for b in data if bin(b).count("1") <= 1 or bin(b).count("1") >= 7)
    return suspicious / len(data)


def diagnose(s: dict, timeout_s: float | None = None) -> list[Hint]:
    hints: list[Hint] = []
    answered = s["ok"] + s["exceptions_total"]
    garbage = s["crc_errors"] + s["invalid"]
    total = answered + s["timeouts"] + garbage + sum(s["wrong_slave"].values())

    if s["requests"] == 0:
        return [Hint("info", tr("Sin datos todavía"), tr("Conecta y realiza alguna lectura para obtener diagnóstico."))]

    if s["transport_errors"]:
        if s.get("link") == "tcp":
            hints.append(Hint("error", tr("Se perdió la conexión TCP"),
                              tr("El equipo o la red cerraron la conexión (cable, Wi-Fi, reinicio del equipo, límite de conexiones simultáneas del servidor). La aplicación reconecta sola.")))
        else:
            hints.append(Hint("error", tr("Fallos del puerto serie"),
                              tr("El puerto se cerró o desapareció (adaptador USB desconectado, driver o suspensión de USB). La aplicación intenta reconectar automáticamente.")))

    tcp = s.get("link") == "tcp"
    if tcp and total and answered == 0 and garbage == 0 and not s["wrong_slave"] and s["timeouts"] >= 3:
        hints.append(Hint(
            "error", tr("El equipo acepta la conexión TCP pero no responde"),
            tr("Causas probables:\n• Unit ID incorrecto: en una pasarela TCP→RS485 debe ser el Slave ID del equipo serie.\n• Pasarela cuyo lado RS485 no obtiene respuesta: revisa velocidad, paridad y cableado del bus detrás de la pasarela.\n• Tipo de trama: si es una pasarela «transparente», elige «RTU sobre TCP» en lugar de Modbus TCP (o al revés).\n• El puerto no es Modbus (502 es el estándar).\n• Timeout demasiado corto: la pasarela tiene que preguntar al equipo serie y esperar su respuesta. Sube el timeout a 1000–2000 ms y revisa también el tiempo de espera configurado en la propia pasarela.")))
    elif total and answered == 0 and garbage == 0 and not s["wrong_slave"] and s["timeouts"] >= 3:
        hints.append(Hint(
            "error", tr("El equipo no responde nunca"),
            tr("Causas probables, de más a menos frecuente:\n• Velocidad o Slave ID distintos a los del controlador → usa el Escáner.\n• Cables A/B invertidos → intercambia A(+) y B(−) en el adaptador.\n• Puerto COM equivocado o adaptador sin alimentar/defectuoso (¿parpadea el LED TX?).\n• En el equipo: el puerto debe estar configurado como Modbus RTU esclavo, con la misma velocidad, paridad y dirección (consulta su menú o manual).")))

    explained = s.get("swapped_crc", 0) + s.get("plausible_crc", 0) >= s["crc_errors"] and not s["invalid"]
    if garbage and not explained:
        frames = s["garbage"]
        score = _inversion_score(frames)
        ratio = garbage / max(total, 1)
        if tcp and answered == 0:
            hints.append(Hint("error", tr("Respuestas TCP no válidas"),
                              tr("Llegan datos pero no son Modbus TCP correcto: prueba el otro tipo de trama (Modbus TCP ↔ RTU sobre TCP) o comprueba que el puerto sea el del servidor Modbus.")))
        elif score > 0.6 and answered == 0:
            hints.append(Hint("error", tr("Probable A/B invertido"),
                              tr("Los bytes recibidos son casi todo ceros/unos ({score:.0%}). Es el patrón típico de polaridad invertida: intercambia A y B.").format(score=score)))
        elif answered == 0:
            hints.append(Hint("error", tr("Llegan bytes pero ninguna trama es válida"),
                              tr("Hay actividad en el bus pero no se entiende: velocidad o paridad incorrectas (lo más probable), A/B invertido o ruido. Prueba el Escáner.")))
        elif ratio > 0.02:
            hints.append(Hint("warn", tr("Errores CRC/tramas corruptas ({ratio:.1%})").format(ratio=ratio),
                              tr("El enlace funciona pero con errores: revisa terminación de 120 Ω en los extremos, cable trenzado y apantallado, masa común (GND) entre equipos, longitud del bus y fuentes de ruido (variadores, contactores).")))

    if s.get("swapped_crc"):
        hints.insert(0, Hint("error", tr("El CRC llega con sus dos bytes invertidos"),
                             tr("{s_swapped_crc} trama(s) serían válidas intercambiando los 2 bytes del CRC. Es un fallo de implementación del equipo o de un conversor intermedio: anótalo para el fabricante. La app no las acepta como respuesta.").format(s_swapped_crc=s['swapped_crc'])))
    elif s.get("plausible_crc"):
        hints.insert(0, Hint("error", tr("Tramas con estructura correcta pero CRC malo"),
                             tr("{s_plausible_crc} trama(s) empiezan por el Slave ID y la función pedidos pero el CRC no cuadra. Causas típicas: paridad o bits de parada distintos (p. ej. el equipo en 8E2 y el PC en 8N1), velocidad algo distinta, otro maestro hablando a la vez en el bus o ruido. Prueba el escáner con Par/Impar y 2 bits de parada, y el modo solo escucha.").format(s_plausible_crc=s['plausible_crc'])))
    if s.get("junk_events"):
        hints.append(Hint("info", tr("Ruido alrededor de respuestas válidas"),
                          tr("En {s_junk_events} respuesta(s) llegaron {s_junk_bytes} byte(s) extra (típico al conmutar el transceptor RS485). Se descartan y la respuesta se valida igualmente. Si es frecuente: revisa polarización/terminación.").format(s_junk_events=s['junk_events'], s_junk_bytes=s['junk_bytes'])))

    if s["wrong_slave"]:
        ids = ", ".join(str(i) for i in sorted(s["wrong_slave"]))
        hints.append(Hint("warn", tr("Responde otro Slave ID ({ids})").format(ids=ids),
                          tr("Un equipo con otra dirección contesta: hay dos esclavos con ID duplicado o el Slave ID configurado no es el del controlador.")))

    if answered and s["timeouts"]:
        ratio = s["timeouts"] / max(total, 1)
        if ratio > 0.05:
            if tcp:
                hints.append(Hint("warn", tr("Timeouts intermitentes ({ratio:.0%})").format(ratio=ratio),
                                  tr("El equipo responde a veces. Con pasarelas TCP→RS485 lo más habitual es un timeout corto: la respuesta tiene que atravesar la pasarela y el bus serie. Sube el timeout (1000–2000 ms), aumenta el retardo entre consultas y revisa el tiempo de espera de la pasarela y la calidad de la red (VPN, Wi-Fi).")))
            else:
                hints.append(Hint("warn", tr("Timeouts intermitentes ({ratio:.0%})").format(ratio=ratio),
                                  tr("El equipo responde a veces: bus inestable (terminación, polarización, masa), timeout demasiado corto o sondeo demasiado rápido. Aumenta el retardo entre consultas o el timeout.")))

    for code, n in sorted(s["exceptions"].items()):
        if code == 0x02:
            detail = (tr("La dirección no existe o la cantidad no es válida para ese equipo. Revisa:\n• Desfase de 1: si el manual numera desde 1 (40001), la dirección en la trama es la del manual − 1. Usa la notación 4xxxx al definir el registro.\n• La función: holding (03) e input (04) son tablas distintas.\n• Algunos equipos solo permiten leer un objeto completo por consulta (p. ej. ComAp): reduce la lectura agrupada del perfil a 1.\n• Usa Escáner → Direcciones para ver qué direcciones existen."))
        elif code == 0x01:
            detail = (tr("El equipo no admite esta función. Comprueba en el manual si los datos son holding (03), input (04), bobinas (01) o entradas discretas (02)."))
        elif code == 0x03:
            detail = tr("Cantidad o valor no admitido: prueba a leer menos registros por consulta.")
        else:
            detail = tr("El equipo respondió con un error interno o está ocupado.")
        hints.append(Hint("warn", tr("Excepción {code:02X}h · {exception_text} (×{n})").format(code=code, exception_text=exception_text(code), n=n), detail))

    if s["echoes"]:
        hints.append(Hint("info", tr("El adaptador devuelve eco"),
                          tr("Se recibe una copia de cada trama enviada (se filtra automáticamente). Normal en algunos adaptadores RS-485 sin supresión de eco.")))

    if timeout_s and s["lat_max"] and s["lat_max"] > 0.8 * timeout_s:
        hints.append(Hint("warn", tr("Latencia cercana al timeout"),
                          tr("La respuesta más lenta tardó {s_lat_max_1000:.0f} ms con un timeout de {timeout_s_1000:.0f} ms. Aumenta el timeout.").format(s_lat_max_1000=s['lat_max'] * 1000, timeout_s_1000=timeout_s * 1000)))

    if not hints and answered:
        hints.append(Hint("ok", tr("Comunicación correcta"),
                          tr("{s_ok} lecturas correctas sin incidencias relevantes.").format(s_ok=s['ok'])))
    return hints
