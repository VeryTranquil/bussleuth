"""Genera capturas de ejemplo para el analizador DF1 en la carpeta examples/.

    python tools/df1_demo_captures.py

* df1_pasarela_tcp.pcap: SCADA ↔ pasarela serie transparente (DF1 dentro de TCP, CRC).
* df1_ethernet_ip.pcap:  RSLinx ↔ interfaz tipo 1761-NET-ENI (PCCC en EtherNet/IP).
Incluyen problemas típicos (NAK, ENQ, reintentos, direcciones inexistentes) para ver el diagnóstico.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from modbusdiag.df1 import demo  # noqa: E402

out = os.path.join(ROOT, "examples")
os.makedirs(out, exist_ok=True)
demo.write_df1_tcp_capture(os.path.join(out, "df1_pasarela_tcp.pcap"), "crc")
demo.write_enip_capture(os.path.join(out, "df1_ethernet_ip.pcap"))
print("Capturas de ejemplo en", out)
