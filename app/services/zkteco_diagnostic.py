import socket
import subprocess
import time
from typing import Optional, Dict, Any, List
from app.schemas.device import DeviceDiagnosticResult

class ZKTecoDiagnosticService:
    @staticmethod
    def ping_host(ip: str, timeout: int = 2) -> bool:
        """Verifica conectividad ICMP con el dispositivo."""
        try:
            # En Linux (dentro del contenedor) se usa ping -c 1 -W timeout
            res = subprocess.run(
                ["ping", "-c", "1", "-W", str(timeout), ip],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            return res.returncode == 0
        except Exception:
            # Fallback vía socket TCP connect rápido a un puerto común
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(timeout)
                result = sock.connect_ex((ip, 4370))
                sock.close()
                return result == 0
            except Exception:
                return False

    @staticmethod
    def test_tcp_port(ip: str, port: int, timeout: float = 2.0) -> bool:
        """Verifica si el puerto TCP está escuchando."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            result = sock.connect_ex((ip, port))
            return result == 0
        except Exception:
            return False
        finally:
            sock.close()

    @staticmethod
    def test_udp_port(ip: str, port: int = 4370, timeout: float = 2.0) -> bool:
        """
        Envía un paquete UDP de prueba de sondeo ZKTeco.
        ZKTeco usa comandos binarios con cabecera 0x5050 (CMD_CONNECT = 1000).
        """
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        try:
            # Paquete básico de saludo ZK protocolo UDP (CMD_CONNECT)
            # Cabecera típica ZK: 0x5050, SessionId=0, ReplyId=0, Cmd=1000 (0x03E8)
            probe_packet = bytearray([0x50, 0x50, 0x00, 0x00, 0xe8, 0x03, 0x00, 0x00])
            sock.sendto(probe_packet, (ip, port))
            data, _ = sock.recvfrom(1024)
            return len(data) > 0
        except Exception:
            return False
        finally:
            sock.close()

    @classmethod
    def test_zk_protocol(cls, ip: str, port: int = 4370, comm_key: int = 0, timeout: int = 4) -> Dict[str, Any]:
        """
        Intenta establecer una sesión oficial de protocolo ZK para SenseFace 2A / Standalone.
        Obtiene información de hardware y valida permisos.
        """
        start_time = time.time()
        result = {
            "connected": False,
            "device_name": None,
            "serial_number": None,
            "firmware_version": None,
            "mac_address": None,
            "user_count": 0,
            "record_count": 0,
            "latency_ms": 0.0,
            "error": None
        }

        try:
            from zk import ZK
            # Probar primero en modo TCP, luego en UDP si falla
            zk = ZK(ip, port=port, timeout=timeout, password=comm_key, force_udp=False, ommit_ping=True)
            conn = None
            try:
                conn = zk.connect()
            except Exception as tcp_err:
                # Intento en modo UDP
                zk = ZK(ip, port=port, timeout=timeout, password=comm_key, force_udp=True, ommit_ping=True)
                conn = zk.connect()

            if conn:
                latency = round((time.time() - start_time) * 1000, 2)
                result["connected"] = True
                result["latency_ms"] = latency
                
                try:
                    result["device_name"] = conn.get_device_name() or "ZKTeco SenseFace 2A"
                except Exception:
                    result["device_name"] = "SenseFace 2A"
                    
                try:
                    result["serial_number"] = conn.get_serialnumber()
                except Exception:
                    pass
                    
                try:
                    result["firmware_version"] = conn.get_firmware_version()
                except Exception:
                    pass
                    
                try:
                    result["mac_address"] = conn.get_mac()
                except Exception:
                    pass
                    
                try:
                    users = conn.get_users()
                    result["user_count"] = len(users) if users else 0
                except Exception:
                    pass
                    
                try:
                    att = conn.get_attendance()
                    result["record_count"] = len(att) if att else 0
                except Exception:
                    pass
                
                conn.disconnect()
                return result

        except Exception as e:
            result["latency_ms"] = round((time.time() - start_time) * 1000, 2)
            result["error"] = str(e)
            return result

        return result

    @classmethod
    def diagnose_device(cls, ip: str, port: int = 4370, comm_key: int = 0) -> DeviceDiagnosticResult:
        """
        Diagnóstico completo por capas:
        1. Ping (ICMP)
        2. Puerto TCP 4370
        3. Puerto UDP 4370
        4. Handshake de protocolo ZKTeco y lectura de metadata
        """
        ping_ok = cls.ping_host(ip)
        tcp_ok = cls.test_tcp_port(ip, port)
        udp_ok = cls.test_udp_port(ip, port)

        zk_res = cls.test_zk_protocol(ip, port, comm_key)

        message = ""
        error_details = None

        if zk_res["connected"]:
            message = f"Conexión exitosa con {zk_res['device_name'] or 'SenseFace 2A'}. Protocolo verificado y operativo."
        elif tcp_ok or udp_ok:
            message = "Puerto de red abierto, pero falló el handshake del protocolo ZK. Verifique Clave de Comunicación (CommKey)."
            error_details = zk_res.get("error") or "Fallo en autenticación o protocolo incompatible"
        elif ping_ok:
            message = f"El dispositivo responde a Ping, pero el puerto {port} está cerrado o bloqueado por firewall. Si usa Push ADMS, debe configurar el servidor en el biométrico."
            error_details = "Puerto 4370 no responde (Posible modo Push ADMS o bloqueo)"
        else:
            message = f"No hay comunicación con la IP {ip}. Verifique que el dispositivo esté encendido y conectado a la red."
            error_details = "Host inalcanzable (Timeout de Ping y Socket)"

        return DeviceDiagnosticResult(
            ip_address=ip,
            port=port,
            ping_ok=ping_ok,
            tcp_port_open=tcp_ok,
            udp_responsive=udp_ok,
            zk_protocol_connected=zk_res["connected"],
            device_name=zk_res.get("device_name"),
            serial_number=zk_res.get("serial_number"),
            firmware_version=zk_res.get("firmware_version"),
            user_count=zk_res.get("user_count"),
            record_count=zk_res.get("record_count"),
            latency_ms=zk_res.get("latency_ms"),
            message=message,
            error_details=error_details,
            is_simulated=False
        )

    @classmethod
    def scan_subnet(cls, subnet_prefix: str = "192.168.102", port: int = 4370, timeout: float = 0.3) -> List[Dict[str, Any]]:
        """
        Escanea de forma no bloqueante las IPs de la subred buscando puertos ZKTeco abiertos.
        """
        found = []
        for host in range(1, 255):
            ip = f"{subnet_prefix}.{host}"
            if cls.test_tcp_port(ip, port, timeout=timeout):
                found.append({
                    "ip": ip,
                    "port": port,
                    "status": "port_open"
                })
        return found
