"""Simulador de esclavo Modbus RTU en un puerto serie.

Equipos: comap (InteliLite NT), meter (medidor Float32 con bobinas e identificación FC43),
hg702 (analizador de agua; por defecto 19200 8E2, Slave ID 2, direcciones con desplazamiento).

Fallos inyectables: --junk (byte 00 antes de cada respuesta), --swap-crc, --chatter N
(cada N s transmite por su cuenta una petición a otro esclavo, para probar el modo escucha).

Uso (Windows con un par virtual com0com COM10<->COM11, o un segundo adaptador USB-RS485):
    python tools/simulator.py --device meter --port COM11 --baud 9600 --slave 1

Por TCP (Modbus TCP en el puerto 5020 de este PC; o RTU encapsulado con --rtu-over-tcp):
    python tools/simulator.py --device hg702 --tcp 5020 --slave 2

En Linux con socat:
    socat -d -d pty,raw,echo=0,link=/tmp/ttyV0 pty,raw,echo=0,link=/tmp/ttyV1
    python tools/simulator.py --device comap --port /tmp/ttyV1 --baud 19200 --slave 5
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import serial  # noqa: E402

import threading  # noqa: E402

from modbusdiag.core.crc import append_crc  # noqa: E402
from modbusdiag.sim import ComApSimulator, make_hg702_simulator, make_meter_simulator  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="puerto serie (COM11, /tmp/ttyV1…)")
    ap.add_argument("--tcp", type=int, help="en lugar de serie: servidor TCP en este puerto")
    ap.add_argument("--host", default="0.0.0.0", help="interfaz del servidor TCP")
    ap.add_argument("--rtu-over-tcp", action="store_true", help="TCP con tramas RTU (pasarela)")
    ap.add_argument("--device", choices=("comap", "meter", "hg702"), default="comap")
    ap.add_argument("--stopbits", type=int, choices=(1, 2), default=1)
    ap.add_argument("--literal", action="store_true", help="hg702: direcciones tal cual (30000)")
    ap.add_argument("--swapped", action="store_true", help="hg702: Float32 con palabras intercambiadas")
    ap.add_argument("--junk", action="store_true", help="añade un byte 00 antes de cada respuesta")
    ap.add_argument("--swap-crc", action="store_true", help="envía el CRC con los bytes invertidos")
    ap.add_argument("--chatter", type=float, default=0, help="transmite por su cuenta cada N s")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--parity", choices="NEO", default="N")
    ap.add_argument("--slave", type=int, default=1)
    ap.add_argument("--echo", action="store_true", help="devuelve eco de cada petición")
    ap.add_argument("--latency", type=float, default=0.01, help="retardo de respuesta en s")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    if a.device == "comap":
        sim = ComApSimulator(a.slave)
    elif a.device == "hg702":
        sim = make_hg702_simulator(a.slave, literal=a.literal, swapped_float=a.swapped)
    else:
        sim = make_meter_simulator(a.slave)
    sim.junk_prefix = b"\x00" if a.junk else b""
    sim.swap_crc = a.swap_crc
    if a.tcp:
        from modbusdiag.sim import ModbusTcpServer
        srv = ModbusTcpServer(sim, a.host, a.tcp, "rtu" if a.rtu_over_tcp else "mbap")
        print(f"Simulador {a.device} por TCP en {srv.host}:{srv.port} "
              f"({'RTU sobre TCP' if a.rtu_over_tcp else 'Modbus TCP'}), Slave/Unit ID {a.slave}. Ctrl+C para salir.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.close()
        return 0
    if not a.port:
        ap.error("indica --port (serie) o --tcp (TCP)")
    ser = serial.Serial(a.port, a.baud, parity=a.parity, stopbits=a.stopbits, timeout=0.02)
    lock = threading.Lock()
    if a.chatter:
        def chatter():
            while True:
                time.sleep(a.chatter)
                with lock:
                    ser.write(append_crc(bytes.fromhex("0503000A0002")))
        threading.Thread(target=chatter, daemon=True).start()
    gap = max(0.004, 3.5 * 11 / a.baud)
    print(f"Simulador {a.device} en {a.port} {a.baud} 8{a.parity}{a.stopbits}, Slave ID {a.slave}. Ctrl+C para salir.")
    buf = bytearray()
    last = time.monotonic()
    try:
        while True:
            chunk = ser.read(256)
            now = time.monotonic()
            if chunk:
                buf += chunk
                last = now
                continue
            if buf and now - last >= gap:
                req = bytes(buf)
                buf.clear()
                if a.echo:
                    ser.write(req)
                resp = sim.handle(req)
                if a.verbose:
                    print("RX", req.hex(" ").upper(), "->", resp.hex(" ").upper() if resp else "(sin respuesta)")
                if resp:
                    time.sleep(a.latency)
                    with lock:
                        ser.write(resp)
    except KeyboardInterrupt:
        pass
    finally:
        ser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
