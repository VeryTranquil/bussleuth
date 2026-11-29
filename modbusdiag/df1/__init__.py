"""Analizador pasivo DF1 / PCCC (Allen-Bradley).

Módulo independiente de Modbus. Interpreta tramas DF1 capturadas:
  * en serie (escucha pasiva RS-232/RS-485),
  * dentro de TCP (pasarelas serie transparentes),
  * como PCCC encapsulado en EtherNet/IP (interfaces tipo 1761-NET-ENI),
leídas desde capturas .pcap / .pcapng (Wireshark).
"""
