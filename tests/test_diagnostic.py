import pytest
from app.services.zkteco_diagnostic import ZKTecoDiagnosticService

def test_diagnostic_offline_ip():
    """Verifica que una IP inexistente reporte inalcanzable con mensaje claro sin crashear."""
    res = ZKTecoDiagnosticService.diagnose_device("192.0.2.254", port=4370, comm_key=0)
    assert res.ping_ok is False
    assert res.tcp_port_open is False
    assert res.zk_protocol_connected is False
    assert "inalcanzable" in res.message.lower() or "no hay comunicación" in res.message.lower()

def test_diagnostic_localhost_socket():
    """Verifica la respuesta cuando el puerto está cerrado en localhost."""
    res = ZKTecoDiagnosticService.diagnose_device("127.0.0.1", port=4370, comm_key=0)
    assert res.zk_protocol_connected is False
