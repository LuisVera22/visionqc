import ssl

from visionqc.estacion import clave_de_acceso, crear_certificado, direcciones


def test_certificate_is_valid_reused_and_renewed_when_the_network_changes(tmp_path):
    cert, llave = crear_certificado(tmp_path, ["192.168.1.5"])
    ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(cert, llave)
    primero = cert.read_bytes()
    assert crear_certificado(tmp_path, ["192.168.1.5"])[0].read_bytes() == primero
    assert crear_certificado(tmp_path, ["192.168.1.9"])[0].read_bytes() != primero


def test_key_is_kept_between_runs(tmp_path):
    clave = clave_de_acceso(tmp_path)
    assert len(clave) == 8 and clave_de_acceso(tmp_path) == clave


def test_addresses_skip_loopback():
    assert not any(ip.startswith("127.") for ip in direcciones())
