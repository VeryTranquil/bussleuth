"""Analizador DF1/PCCC: convierte tramas en eventos legibles, empareja peticiones con
respuestas, calcula tiempos y estadísticas y propone causas probables."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ..core.stats import Hint
from . import pccc as P
from .capture import read_tcp_streams
from .enip import EnipStream
from .link import KIND_TEXT, LinkFrame, LinkParser
from .watch import Observation
from ..i18n import tr

ENIP_PORT, CSP_PORT = 44818, 2222


@dataclass
class Df1Event:
    ts: float
    source: str                  # «Serie», «10.0.0.5:50000 → 10.0.0.9:4000»…
    transport: str               # DF1 serie · DF1/TCP · EtherNet/IP
    kind: str                    # cmd · reply · ack · nak · enq · poll · eot · garbage · incomplete · gap · info
    raw: bytes = b""
    src_node: int | None = None
    dst_node: int | None = None
    tns: int | None = None
    command: str = ""
    address: str = ""
    values: str = ""
    check: str = ""
    check_ok: bool | None = None
    status: str = ""
    latency_ms: float | None = None
    note: str = ""
    is_error: bool = False
    details: list[tuple[str, str]] = field(default_factory=list)
    msg: P.PcccMessage | None = None
    answered: bool = False

    @property
    def kind_text(self) -> str:
        return {"cmd": tr("Comando"), "reply": tr("Respuesta"), "gap": tr("Hueco"), "info": tr("Info")}.get(
            self.kind, KIND_TEXT.get(self.kind, self.kind))


class Df1Analyzer:
    def __init__(self, check: str = "auto", reply_timeout: float = 5.0):
        self.check = check
        self.reply_timeout = reply_timeout
        self.events: list[Df1Event] = []
        self._parsers: dict[tuple, LinkParser] = {}
        self._enip: dict[tuple, EnipStream] = {}
        self._pending: dict[tuple, Df1Event] = {}
        self.stats = Counter()
        self.sts_errors: Counter = Counter()
        self.latencies: list[float] = []
        self.nodes: set[int] = set()
        self.check_modes: Counter = Counter()
        self.crc_variants: Counter = Counter()
        self.duplex: set[str] = set()
        self.processor: str | None = None
        self.transports: Counter = Counter()
        self.ignored_streams: list[str] = []
        self.bcc_would_match = 0
        self.observations: list[Observation] = []    # datos confirmados (para variables vigiladas)

    # == entradas ===========================================================================
    def load_capture(self, path: str | Path) -> dict:
        """Analiza una captura .pcap/.pcapng completa. Devuelve un resumen."""
        chunks, summary = read_tcp_streams(path)
        kinds: dict[tuple, str] = {}
        for ch in chunks:
            conn = ch.conn
            if conn not in kinds:
                kinds[conn] = self._classify(conn, ch.data)
            kind = kinds[conn]
            label = f"{ch.src[0]}:{ch.src[1]} → {ch.dst[0]}:{ch.dst[1]}"
            if ch.gap:
                self._add(Df1Event(ch.ts, label, "TCP", "gap", is_error=True,
                                   note=tr("Faltan datos: la captura perdió paquetes de esta conexión")))
                if (ch.src, ch.dst) in self._parsers:
                    self._parsers[(ch.src, ch.dst)].reset()
            if kind == "df1":
                self.feed_df1((ch.src, ch.dst), ch.data, ch.ts, label, "DF1/TCP")
            elif kind == "enip":
                self.feed_enip((ch.src, ch.dst), ch.data, ch.ts, label)
        for conn, kind in kinds.items():
            if kind not in ("df1", "enip"):
                desc = f"{conn[0][0]}:{conn[0][1]} ↔ {conn[1][0]}:{conn[1][1]}"
                self.ignored_streams.append(f"{desc} ({tr("CSP, puerto 2222: no soportado") if kind == 'csp' else tr("no es DF1 ni EtherNet/IP")})")
        self.finish()
        return {"packets": summary.packets, "tcp": summary.tcp_segments, "gaps": summary.gaps,
                "connections": len(kinds), "analyzed": sum(1 for k in kinds.values() if k in ("df1", "enip"))}

    def _classify(self, conn: tuple, first: bytes) -> str:
        ports = {conn[0][1], conn[1][1]}
        if ENIP_PORT in ports:
            return "enip"
        if CSP_PORT in ports:
            return "csp"
        if b"\x10\x02" in first or b"\x10\x06" in first or b"\x10\x01" in first or b"\x10\x05" in first:
            return "df1"
        return "other"

    def feed_df1(self, key, data: bytes, ts: float, source: str = tr("Serie"), transport: str = tr("DF1 serie")) -> None:
        parser = self._parsers.get(key)
        if parser is None:
            parser = self._parsers[key] = LinkParser(self.check)
            parser.source, parser.transport = source, transport
            # identificador común a los dos sentidos de una conexión (para emparejar respuestas)
            parser.conn = tuple(sorted(key)) if isinstance(key, tuple) and len(key) == 2 else "serie"
        for fr in parser.feed(data, ts):
            self._link_event(fr, parser)
        if parser.learned:          # el modo BCC/CRC detectado vale para los dos sentidos
            for other in self._parsers.values():
                if other.learned is None and other.check == "auto":
                    other.learned = parser.learned
        self._expire(ts)

    def flush_df1(self, key=None) -> None:
        """Fin de flujo o silencio: emite lo pendiente (p. ej. una trama BCC al final)."""
        for k, parser in list(self._parsers.items()):
            if key is None or k == key:
                for fr in parser.flush():
                    self._link_event(fr, parser)

    def feed_enip(self, key, data: bytes, ts: float, source: str) -> None:
        stream = self._enip.get(key)
        if stream is None:
            stream = self._enip[key] = EnipStream()
        for t, item in stream.feed(data, ts):
            self.transports["EtherNet/IP"] += 1
            if item.pccc is None:
                if item.note:
                    self._add(Df1Event(t, source, "EtherNet/IP", "info", raw=item.raw, command=item.command,
                                       note=item.note, is_error=item.is_reply and bool(item.cip_status)))
                continue
            try:
                msg = P.decode(item.pccc, with_nodes=False)
            except ValueError as e:
                self._add(Df1Event(t, source, "EtherNet/IP", "incomplete", raw=item.raw, note=str(e), is_error=True))
                continue
            ev = Df1Event(t, source, "EtherNet/IP", "reply" if msg.is_reply else "cmd", raw=item.pccc)
            ev.details.append((tr("Encapsulado"), item.command))
            self._message_event(ev, msg, conn=tuple(sorted(key)))
        self._expire(ts)

    def finish(self) -> None:
        self.flush_df1()
        for ev in self._pending.values():
            self._mark_unanswered(ev)
        self._pending.clear()
        self.events.sort(key=lambda e: e.ts)      # orden cronológico (estable)

    # == tramas de enlace ===================================================================
    def _link_event(self, fr: LinkFrame, parser: LinkParser) -> None:
        self.transports[parser.transport] += 1
        self.duplex.add(fr.duplex)
        if fr.check:
            self.check_modes[fr.check.split()[0] if fr.check.startswith("CRC") else fr.check] += 1
            if fr.check.startswith("CRC") and fr.check_ok:
                self.crc_variants[fr.check] += 1
        if fr.bcc_would_match:
            self.bcc_would_match += 1
        ev = Df1Event(fr.ts, parser.source, parser.transport, fr.kind, raw=fr.raw,
                      check=(f"{fr.check} {'OK' if fr.check_ok else 'ERROR'}" if fr.check else ""),
                      check_ok=fr.check_ok, note="; ".join(fr.errors))
        if fr.station is not None:
            ev.details.append((tr("Estación (half-duplex)"), str(fr.station)))
            ev.dst_node = fr.station
        if fr.kind == "data":
            if fr.check_ok is False:
                self.stats["check_errors"] += 1
                ev.is_error = True
            try:
                msg = P.decode(fr.payload, with_nodes=True)
            except ValueError as e:
                ev.kind, ev.is_error = "incomplete", True
                ev.note = (ev.note + "; " if ev.note else "") + str(e)
                self._add(ev)
                return
            ev.kind = "reply" if msg.is_reply else "cmd"
            self._message_event(ev, msg, conn=parser.conn)
            return
        self.stats[fr.kind] += 1
        if fr.kind in ("garbage", "incomplete"):
            ev.is_error = True
            self.stats["garbage_bytes"] += len(fr.raw)
        elif fr.kind == "nak":
            ev.is_error = True
            ev.note = tr("Rechazo: el receptor no aceptó la última trama (error de comprobación o búfer lleno)")
        elif fr.kind == "enq":
            ev.note = tr("Petición de repetir la última respuesta (no llegó ACK a tiempo)")
        elif fr.kind == "ack":
            ev.note = tr("Trama recibida correctamente")
        elif fr.kind == "poll":
            ev.note = tr("El maestro sondea la estación {station}").format(station=fr.station)
        elif fr.kind == "eot":
            ev.note = tr("La estación no tiene nada que enviar")
        self._add(ev)

    # == mensajes PCCC ======================================================================
    def _message_event(self, ev: Df1Event, msg: P.PcccMessage, conn) -> None:
        ev.msg = msg
        ev.tns = msg.tns
        ev.src_node, ev.dst_node = msg.src, msg.dst
        for n in (msg.src, msg.dst):
            if n is not None:
                self.nodes.add(n)
        ev.details += [("CMD", f"{msg.cmd:02X}h"), ("STS", f"{msg.sts:02X}h"), ("TNS", f"{msg.tns} ({msg.tns:04X}h)")]
        if msg.dst is not None:
            ev.details[:0] = [(tr("Destino (DST)"), str(msg.dst)), (tr("Origen (SRC)"), str(msg.src))]
        if msg.errors:
            ev.note = "; ".join([ev.note] * bool(ev.note) + msg.errors)
            ev.is_error = True
        if not msg.is_reply:
            self.stats["commands"] += 1
            ev.command = msg.description
            if msg.fnc is not None:
                fields = P.CMD_0F_FNC.get(msg.fnc, (None, None, 0))[2] if msg.request_cmd == 0x0F else 0
                ev.details.append(("FNC", f"{msg.fnc:02X}h" + (tr(" · {fields} campos de dirección").format(fields=fields) if fields else "")))
            if msg.address:
                a = msg.address
                ev.address = a.text()
                ev.details += [(tr("Dirección"), a.text()), (tr("Archivo"), f"{a.ftype}{a.file} "
                               f"({P.FILE_TYPE_NAMES.get(a.ftype, '')})"), ("Bytes", str(a.size)),
                               (tr("Elementos"), str(a.count()))]
                if msg.write_data:
                    ev.values = "← " + P.decode_values(a, msg.write_data)
                if msg.mask:
                    ev.details.append((tr("Máscara"), msg.mask.hex(" ").upper()))
            pkey = (conn, msg.tns, msg.request_cmd)
            if pkey in self._pending:
                ev.note = (ev.note + "; " if ev.note else "") + tr("Reintento: mismo TNS que un comando sin respuesta")
                self.stats["retries"] += 1
            self._pending[pkey] = ev
            self._add(ev)
            return
        # respuesta
        self.stats["replies"] += 1
        ev.status = msg.status_text
        if not msg.ok:
            ev.is_error = True
            self.sts_errors[(msg.sts, msg.ext_sts)] += 1
        req = self._pending.pop((conn, msg.tns, msg.request_cmd), None)
        if req is not None:
            req.answered = True
            ev.command = f"↳ {req.command}"
            ev.address = req.address
            ev.latency_ms = (ev.ts - req.ts) * 1000
            req.latency_ms = ev.latency_ms
            req.status = ev.status
            self.latencies.append(ev.latency_ms)
            if msg.ok and req.msg and req.msg.action == "read":
                ev.values = P.decode_values(req.msg.address, msg.data)
                if req.msg.address and msg.data:
                    self._observe(Observation(ev.ts, req.msg.address, msg.data, "lectura"))
            elif msg.ok and req.msg and req.msg.action == "diag" and req.msg.fnc == 0x03:
                ptype = P.processor_type(msg.data)
                if ptype:
                    self.processor = ptype
                    ev.values = tr("Procesador: {ptype}").format(ptype=ptype)
            if req.msg and req.msg.action in ("write", "mwrite") and msg.ok:
                ev.values = tr("escritura confirmada")
                if req.msg.address and req.msg.write_data:
                    self._observe(Observation(ev.ts, req.msg.address, req.msg.write_data, "escritura",
                                              req.msg.mask))
        else:
            ev.command = tr("Respuesta")
            ev.note = (ev.note + "; " if ev.note else "") + tr("Respuesta sin comando previo en la captura")
            if msg.data:
                ev.values = P.decode_values(None, msg.data)
        if msg.data and not ev.values:
            ev.values = P.decode_values(None, msg.data)
        self._add(ev)

    def _observe(self, ob: "Observation") -> None:
        self.observations.append(ob)
        if len(self.observations) > 200_000:
            del self.observations[:50_000]

    def _expire(self, now: float) -> None:
        for k, ev in list(self._pending.items()):
            if now - ev.ts > self.reply_timeout:
                self._mark_unanswered(ev)
                del self._pending[k]

    def _mark_unanswered(self, ev: Df1Event) -> None:
        if not ev.answered:
            self.stats["unanswered"] += 1
            ev.is_error = True
            ev.status = ev.status or tr("Sin respuesta")
            ev.note = (ev.note + "; " if ev.note else "") + tr("Sin respuesta en la captura")

    def _add(self, ev: Df1Event) -> None:
        self.events.append(ev)
        self.stats["events"] += 1

    # == resumen ============================================================================
    def summary(self) -> dict:
        lat = self.latencies
        return {
            "events": self.stats["events"], "commands": self.stats["commands"], "replies": self.stats["replies"],
            "unanswered": self.stats["unanswered"], "retries": self.stats["retries"],
            "ack": self.stats["ack"], "nak": self.stats["nak"], "enq": self.stats["enq"],
            "check_errors": self.stats["check_errors"], "garbage_bytes": self.stats["garbage_bytes"],
            "gaps": sum(1 for e in self.events if e.kind == "gap"),
            "sts_errors": sum(self.sts_errors.values()),
            "lat_avg": sum(lat) / len(lat) if lat else None, "lat_max": max(lat) if lat else None,
            "check_mode": self.check_modes.most_common(1)[0][0] if self.check_modes else None,
            "crc_variant": self.crc_variants.most_common(1)[0][0] if self.crc_variants else None,
            "duplex": "half" if "half" in self.duplex else ("full" if self.duplex else None),
            "nodes": sorted(self.nodes), "processor": self.processor,
            "transports": dict(self.transports),
        }

    def hints(self) -> list[Hint]:
        s = self.summary()
        h: list[Hint] = []
        if not s["events"]:
            h.append(Hint("info", tr("No hay tráfico DF1/PCCC"),
                          tr("No se encontraron tramas DF1 ni mensajes PCCC. En una captura de red, comprueba que incluya la conversación con la pasarela (filtra por su IP en Wireshark) y que la pasarela sea transparente (DF1 dentro de TCP) o EtherNet/IP (puerto 44818).")
                          + (tr(" Conexiones ignoradas: ") + "; ".join(self.ignored_streams[:4]) if self.ignored_streams else "")))
            return h
        if self.bcc_would_match:
            h.append(Hint("error", tr("Los dos extremos no usan la misma comprobación"),
                          tr("{bcc_would_match} trama(s) con CRC incorrecto cuadran como BCC. Un extremo está configurado en BCC y el otro en CRC: revisa «Error Detection» del canal del PLC y la configuración de la pasarela/driver.").format(bcc_would_match=self.bcc_would_match)))
        elif s["check_errors"]:
            h.append(Hint("error", tr("Errores de BCC/CRC ({s_check_errors})").format(s_check_errors=s['check_errors']),
                          tr("Tramas que llegan con la comprobación incorrecta. En serie: ruido, cable demasiado largo, masa, velocidad o paridad distintas entre la pasarela y el PLC. Si solo ocurre con datos que contienen el byte 10h, el emisor no duplica los DLE.")))
        if s["nak"]:
            h.append(Hint("warn", tr("Tramas rechazadas con NAK ({s_nak})").format(s_nak=s['nak']),
                          tr("El receptor detectó un error en la trama o no tenía búfer libre. Suele ir junto a errores de comprobación o a un dispositivo saturado de peticiones.")))
        if s["enq"]:
            h.append(Hint("warn", tr("Peticiones ENQ ({s_enq})").format(s_enq=s['enq']),
                          tr("El emisor no recibió el ACK a tiempo y pide que se repita la respuesta: ACK o respuestas que se pierden, o un tiempo de espera de ACK demasiado corto en el driver.")))
        if s["unanswered"]:
            h.append(Hint("error" if not s["replies"] else "warn", tr("Comandos sin respuesta ({s_unanswered})").format(s_unanswered=s['unanswered']),
                          tr("El PLC no contestó: nodo de destino (DST) incorrecto, PLC apagado u ocupado, pasarela que no reenvía al puerto serie o parámetros serie distintos entre pasarela y PLC.")))
        if s["retries"]:
            h.append(Hint("warn", tr("Reintentos ({s_retries})").format(s_retries=s['retries']),
                          tr("Se repitieron comandos con el mismo TNS: el maestro no obtuvo respuesta a tiempo.")))
        for (sts, ext), n in self.sts_errors.most_common(5):
            h.append(Hint("warn", f"{P.sts_text(sts, ext)} (×{n})",
                          tr("El PLC recibió el comando pero lo rechazó. Con 10h o EXT STS 06h, lo más habitual es una dirección que no existe (archivo o elemento fuera de rango) o un tipo de archivo distinto del pedido; con 70h, el PLC está en modo programa.")))
        if s["garbage_bytes"]:
            h.append(Hint("warn", tr("Bytes fuera de trama ({s_garbage_bytes})").format(s_garbage_bytes=s['garbage_bytes']),
                          tr("Datos que no forman tramas DF1: en serie, velocidad o paridad incorrectas o ruido; en una captura, el inicio de la captura cortó una trama.")))
        if s["gaps"]:
            h.append(Hint("info", tr("Paquetes perdidos en la captura ({s_gaps})").format(s_gaps=s['gaps']),
                          tr("Wireshark no capturó parte del tráfico (puerto espejo saturado o captura iniciada a mitad de una conexión). Las tramas afectadas pueden verse incompletas.")))
        if s["lat_max"] and s["lat_max"] > 1000:
            h.append(Hint("warn", tr("Respuestas lentas"),
                          tr("La respuesta más lenta tardó {s_lat_max:.0f} ms. Con pasarelas, revisa su tiempo de espera de caracteres y el tiempo de ciclo del PLC.").format(s_lat_max=s['lat_max'])))
        if s["crc_variant"] and s["crc_variant"] != "CRC-16":
            h.append(Hint("info", tr("CRC no estándar"),
                          tr("Las tramas cuadran con la variante «{s_crc_variant}». Es inusual: anótalo si algún dispositivo de la cadena es de otro fabricante.").format(s_crc_variant=s['crc_variant'])))
        if not h:
            h.append(Hint("ok", tr("Comunicación DF1 correcta"),
                          tr("{s_commands} comandos y {s_replies} respuestas sin incidencias.").format(s_commands=s['commands'], s_replies=s['replies'])))
        return h
