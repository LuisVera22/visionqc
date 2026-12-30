"""Estación en la PC: un celular hace de cámara fija y otro equipo ve el dashboard, todo en la misma wifi.

Los navegadores solo prestan la cámara a páginas con HTTPS. Por eso crea un certificado propio, que el
celular pide aceptar la primera vez.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
LETRAS = "abcdefghjkmnpqrstuvwxyz23456789"  # sin las que se confunden al escribirlas en el celular


def direcciones() -> list[str]:
    """IPv4 de esta PC. Pueden ser varias: wifi, cable, VPN."""
    ips = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # no envía nada: solo pregunta por qué red saldría
            ips.append(s.getsockname()[0])
        except OSError:
            pass
    try:
        ips += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    utiles = [i for i in dict.fromkeys(ips) if not i.startswith(("127.", "169.254."))]
    # Primero las de casa u oficina: es donde estará el celular
    return sorted(utiles, key=lambda i: not i.startswith("192.168."))


def crear_certificado(carpeta: Path, ips: list[str]) -> tuple[Path, Path]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    cert, llave = carpeta / "certificado.pem", carpeta / "llave.pem"
    ahora = datetime.now(UTC)
    if cert.exists() and llave.exists():
        actual = x509.load_pem_x509_certificate(cert.read_bytes())
        nombres = actual.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        cubiertas = {str(i) for i in nombres.get_values_for_type(x509.IPAddress)}
        if set(ips) <= cubiertas and actual.not_valid_after_utc > ahora:
            return cert, llave  # el mismo de antes: el celular no vuelve a preguntar

    clave = ec.generate_private_key(ec.SECP256R1())
    nombre = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "VisionQC estacion")])
    propias = [x509.IPAddress(ipaddress.ip_address(i)) for i in ["127.0.0.1", *ips]]
    alternos = [x509.DNSName("localhost"), *propias]
    firmado = (
        x509.CertificateBuilder()
        .subject_name(nombre)
        .issuer_name(nombre)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - timedelta(days=1))
        .not_valid_after(ahora + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(alternos), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(clave, hashes.SHA256())
    )
    llave.write_bytes(
        clave.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    llave.chmod(0o600)
    cert.write_bytes(firmado.public_bytes(serialization.Encoding.PEM))
    return cert, llave


def clave_de_acceso(carpeta: Path) -> str:
    archivo = carpeta / "clave.txt"
    if not archivo.exists():
        archivo.write_text("".join(secrets.choice(LETRAS) for _ in range(8)), encoding="utf-8")
    return archivo.read_text(encoding="utf-8").strip()


def abrir(carpeta: Path, puerto: int) -> int:
    import uvicorn

    carpeta = carpeta.resolve()
    carpeta.mkdir(parents=True, exist_ok=True)
    ips = direcciones()
    cert, llave = crear_certificado(carpeta, ips)
    clave = clave_de_acceso(carpeta)
    os.environ |= {
        "VISIONQC_LOCAL": "1",
        "CLAVE_ACCESO": clave,
        "CARPETA_LOCAL": str(carpeta / "inspecciones"),
    }
    modelo = Path(os.environ.get("CARPETA_MODELO", RAIZ / "api" / "pesos")) / "model.onnx"
    print("\nEstación lista. El celular y el otro equipo deben estar en la misma wifi que esta PC.\n")
    for ip in ips or ["127.0.0.1"]:
        print(f"  Celular (cámara):   https://{ip}:{puerto}/camara")
        print(f"  Otro dispositivo:   https://{ip}:{puerto}/dashboard\n")
    print(f"  Clave de acceso:    {clave}\n")
    if not modelo.exists():
        print("  Sin modelo: guarda las fotos y no las analiza. El resultado lo marcas tú en el dashboard.\n")
    print("Para cerrar: Ctrl + C\n", flush=True)
    uvicorn.run(
        "api.app:app", app_dir=str(RAIZ), host="0.0.0.0", port=puerto, log_level="warning",
        ssl_certfile=str(cert), ssl_keyfile=str(llave),
    )  # fmt: skip
    return 0
