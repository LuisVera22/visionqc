import json
import logging
import time

import boto3
import pytest
from api import app as modulo
from api.storage import AlmacenLocal
from api.tiempo_real import Avisos
from fastapi.testclient import TestClient
from moto import mock_aws
from onnx_minimo import escribir
from test_api import CLAVE, CON_MOHO, foto

URL = "wss://abc.execute-api.us-east-1.amazonaws.com/vivo"


class Pasarela:
    """Imita a API Gateway: entrega mensajes, o dice que la conexión ya no existe."""

    class exceptions:  # noqa: N801
        class GoneException(Exception):
            pass

    def __init__(self):
        self.muertas, self.rotas, self.enviados = set(), set(), []

    def post_to_connection(self, ConnectionId, Data):  # noqa: N803
        if ConnectionId in self.muertas:
            raise self.exceptions.GoneException
        if ConnectionId in self.rotas:
            raise TimeoutError
        self.enviados.append((ConnectionId, json.loads(Data)))


@pytest.fixture
def pasarela():
    return Pasarela()


@pytest.fixture
def avisos(monkeypatch, pasarela):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "prueba")
    with mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="ws", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("pk", "id")],
            KeySchema=[
                {"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "id", "KeyType": "RANGE"}
            ],
        )  # fmt: skip
        yield Avisos(URL, "ws", "us-east-1", pasarela)


def evento(tipo, conexion="c1", ticket=None):
    return {
        "requestContext": {"connectionId": conexion, "eventType": tipo},
        "queryStringParameters": {"ticket": ticket} if ticket else None,
    }


def guardado(avisos, pk):
    return [i["id"] for i in avisos._tabla.scan()["Items"] if i["pk"] == pk]


def test_ticket_opens_one_connection_only(avisos):
    ticket = avisos.crear_ticket()
    assert ticket not in str(avisos._tabla.scan())  # en la tabla solo queda su huella
    assert avisos.atender(evento("CONNECT", "c1", ticket))["statusCode"] == 200
    assert avisos.atender(evento("CONNECT", "c2", ticket))["statusCode"] == 401
    assert avisos.atender(evento("CONNECT", "c3", "inventado"))["statusCode"] == 401
    assert avisos.atender(evento("CONNECT", "c4"))["statusCode"] == 401
    assert guardado(avisos, "CONEXION") == ["c1"]


def test_expired_ticket_is_refused(avisos, monkeypatch):
    ticket = avisos.crear_ticket()
    ahora = time.time()
    monkeypatch.setattr(time, "time", lambda: ahora + 31)
    assert avisos.atender(evento("CONNECT", "c1", ticket))["statusCode"] == 401


def test_notice_reaches_everyone_and_forgets_dead_connections(avisos, pasarela):
    for c in ("c1", "c2", "c3"):
        avisos.atender(evento("CONNECT", c, avisos.crear_ticket()))
    pasarela.muertas, pasarela.rotas = {"c2"}, {"c1"}
    avisos.avisar("inspeccion", "X")
    assert pasarela.enviados == [("c3", {"tipo": "inspeccion", "id": "X"})]
    assert guardado(avisos, "CONEXION") == ["c1", "c3"]  # la que falló por otra causa se conserva
    avisos.atender(evento("DISCONNECT", "c1"))
    assert guardado(avisos, "CONEXION") == ["c3"]


def test_ping_gets_a_pong(avisos, pasarela):
    avisos.atender(evento("MESSAGE", "c1"))
    assert pasarela.enviados == [("c1", {"tipo": "pong"})]


@pytest.fixture
def cliente(tmp_path, monkeypatch, avisos):
    monkeypatch.setenv("CLAVE_ACCESO", "secreta")
    monkeypatch.setenv("CARPETA_MODELO", str(escribir(tmp_path / "m")))
    original = modulo.avisos
    monkeypatch.setattr(modulo, "avisos", lambda: avisos)
    modulo.clasificador.cache_clear()
    alm = AlmacenLocal()
    modulo.app.dependency_overrides |= {modulo.almacen: lambda: alm, original: lambda: avisos}
    yield TestClient(modulo.app)
    modulo.app.dependency_overrides.clear()
    modulo.clasificador.cache_clear()


def test_saving_notifies_and_the_ticket_is_never_logged(cliente, avisos, pasarela, caplog):
    caplog.set_level(logging.DEBUG)
    assert cliente.post("/ticket").status_code == 401
    r = cliente.post("/ticket", headers=CLAVE).json()
    assert r["url"] == URL
    assert modulo.handler(evento("CONNECT", "c1", r["ticket"]), None) == {"statusCode": 200}
    id_ = cliente.post("/inspecciones", content=foto(CON_MOHO), headers=CLAVE).json()["id"]
    cliente.put(f"/inspecciones/{id_}/accion?que=reconocida&version=0", headers=CLAVE)
    assert [m["tipo"] for _, m in pasarela.enviados] == ["inspeccion", "accion"]
    assert all(m["id"] == id_ for _, m in pasarela.enviados)
    assert r["ticket"] not in caplog.text
    csp = cliente.get("/dashboard").headers["content-security-policy"]
    assert "connect-src 'self' wss://abc.execute-api.us-east-1.amazonaws.com;" in csp


def test_inspection_is_saved_even_if_notices_fail(cliente, avisos):
    avisos._tabla = None
    r = cliente.post("/inspecciones", content=foto(), headers=CLAVE)
    assert r.status_code == 201
    assert cliente.get("/tablero", headers=CLAVE).json()["total"] == 1
