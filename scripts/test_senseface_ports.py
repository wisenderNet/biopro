import socket
import time

ip = "192.168.102.150"
ports = [4370, 80, 443, 8080, 8082, 5060, 8088]

print(f"--- Probando puertos TCP hacia {ip} ---")
for p in ports:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.5)
    res = s.connect_ex((ip, p))
    s.close()
    print(f"Puerto TCP {p}: {'ABIERTO' if res == 0 else 'CERRADO/RECHAZADO'}")

print(f"\n--- Probando paquete UDP ZK 4370 hacia {ip} ---")
u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
u.settimeout(2.0)
probe = bytearray([0x50, 0x50, 0x00, 0x00, 0xe8, 0x03, 0x00, 0x00])
u.sendto(probe, (ip, 4370))
try:
    data, addr = u.recvfrom(1024)
    print(f"UDP 4370 RESPUESTA RECIBIDA ({len(data)} bytes): {data.hex()}")
except Exception as e:
    print(f"UDP 4370 sin respuesta: {e}")
finally:
    u.close()
