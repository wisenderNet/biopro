import argparse
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.zkteco_diagnostic import ZKTecoDiagnosticService

def main():
    parser = argparse.ArgumentParser(description="Herramienta CLI de Diagnóstico ZKTeco SenseFace 2A")
    parser.add_argument("--ip", default="192.168.102.220", help="Dirección IP del dispositivo")
    parser.add_argument("--port", type=int, default=4370, help="Puerto de comunicación ZK (default 4370)")
    parser.add_argument("--key", type=int, default=0, help="Clave de comunicación (CommKey, default 0)")
    args = parser.parse_args()

    print(f"\n=======================================================")
    print(f"  DIAGNÓSTICO ZKTECO SENSEFACE 2A — {args.ip}:{args.port}")
    print(f"=======================================================")

    diag = ZKTecoDiagnosticService.diagnose_device(ip=args.ip, port=args.port, comm_key=args.key)

    print(f"1. Ping ICMP:              {'[EXITOSO]' if diag.ping_ok else '[FALLIDO]'}")
    print(f"2. Puerto TCP {args.port}:       {'[ABIERTO]' if diag.tcp_port_open else '[CERRADO / BLOQUEADO]'}")
    print(f"3. Puerto UDP {args.port}:       {'[RESPONDE]' if diag.udp_responsive else '[SIN RESPUESTA]'}")
    print(f"4. Protocolo ZKTeco:       {'[CONECTADO]' if diag.zk_protocol_connected else '[FALLIDO]'}")

    if diag.zk_protocol_connected:
        print("\n--- DATOS DE HARDWARE RECUPERADOS ---")
        print(f"Modelo:            {diag.device_name}")
        print(f"N° Serie (SN):     {diag.serial_number}")
        print(f"Firmware:          {diag.firmware_version}")
        print(f"Usuarios en equipo: {diag.user_count}")
        print(f"Marcaciones totales:{diag.record_count}")
        print(f"Latencia red:      {diag.latency_ms} ms")
    else:
        print(f"\nDiagnóstico: {diag.message}")
        if diag.error_details:
            print(f"Detalle técnico: {diag.error_details}")

    print("=======================================================\n")

if __name__ == "__main__":
    main()
