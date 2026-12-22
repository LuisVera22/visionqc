import base64
import io
import json

import boto3
import pytest
from api import app as modulo
from api.storage import AlmacenAWS, AlmacenMemoria
from fastapi.testclient import TestClient
from moto import mock_aws
from onnx_minimo import escribir
from PIL import Image

CLAVE = {"x-clave": "secreta"}
SANO, CON_MOHO, DUDOSO = (200, 120, 60), (90, 160, 90), (150, 135, 90)


def foto(color=SANO, formato="JPEG", size=(80, 60), **extra) -> bytes:
    salida = io.BytesIO()
    Image.new("RGB", size, color).save(salida, formato, **extra)
    return salida.getvalue()


def almacen_aws():
    boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="fotos")
    texto = [{"AttributeName": n, "AttributeType": "S"} for n in ("pk", "id", "lote")]

    def llave(h):
        return [{"AttributeName": h, "KeyType": "HASH"}, {"AttributeName": "id", "KeyType": "RANGE"}]

    boto3.client("dynamodb", region_name="us-east-1").create_table(
        TableName="t", BillingMode="PAY_PER_REQUEST", AttributeDefinitions=texto, KeySchema=llave("pk"),
        GlobalSecondaryIndexes=[
            {"IndexName": "por_lote", "KeySchema": llave("lote"), "Projection": {"ProjectionType": "ALL"}}
        ],
    )
    return AlmacenAWS("t", "fotos", "us-east-1")


@pytest.fixture(params=["memoria", "aws"])
def almacen(request, monkeypatch):
    if request.param == "memoria":
        yield AlmacenMemoria()
        return
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "prueba")
    with mock_aws():
        yield almacen_aws()


@pytest.fixture
def cliente(tmp_path, monkeypatch, almacen):
    monkeypatch.setenv("CLAVE_ACCESO", "secreta")
    monkeypatch.setenv("CARPETA_MODELO", str(escribir(tmp_path / "m")))
    modulo.clasificador.cache_clear()
    modulo.app.dependency_overrides[modulo.almacen] = lambda: almacen
    yield TestClient(modulo.app)
    modulo.app.dependency_overrides.clear()
    modulo.clasificador.cache_clear()


def test_inspection_is_classified_saved_and_listed(cliente):
    a = cliente.post("/inspecciones?lote=l001", content=foto(SANO), headers=CLAVE)
    b = cliente.post("/inspecciones?lote=L001", content=foto(CON_MOHO, "PNG"), headers=CLAVE)
    c = cliente.post("/inspecciones", content=foto(DUDOSO, "WEBP"), headers=CLAVE)
    assert [r.status_code for r in (a, b, c)] == [201, 201, 201]
    assert [r.json()["resultado"] for r in (a, b, c)] == ["ok", "moho", "revisar"], c.json()

    todos = cliente.get("/resultados", headers=CLAVE).json()
    assert [i["id"] for i in todos] == [r.json()["id"] for r in (c, b, a)]  # la más nueva primero
    assert all(i["foto"].startswith(("data:image/jpeg", "https://")) and "pk" not in i for i in todos)
    assert todos[1]["probabilidades"] == b.json()["probabilidades"]
    assert len(cliente.get("/resultados?lote=L001", headers=CLAVE).json()) == 2
    assert len(cliente.get("/resultados?limite=1", headers=CLAVE).json()) == 1


def test_review_feeds_the_summary(cliente):
    def inspeccionar(color, real):
        id_ = cliente.post("/inspecciones?lote=A", content=foto(color), headers=CLAVE).json()["id"]
        r = cliente.put(f"/inspecciones/{id_}/revision?etiqueta={real}", headers=CLAVE)
        assert r.status_code == 200 and r.json()["revision"] == real

    inspeccionar(SANO, "ok")
    inspeccionar(SANO, "moho")  # el error caro: dijo ok y tenía moho
    inspeccionar(CON_MOHO, "moho")
    inspeccionar(DUDOSO, "moho")  # pidió revisión: no es acierto ni error

    r = cliente.get("/resumen?lote=A", headers=CLAVE).json()
    assert r["por_resultado"] == {"ok": 2, "moho": 1, "revisar": 1}
    assert (r["confirmados"], r["aciertos"]) == (3, 2)
    assert (r["moho_confirmado"], r["moho_no_visto"]) == (3, 1)


def test_unknown_review_and_bad_label(cliente):
    assert cliente.put("/inspecciones/nada/revision?etiqueta=ok", headers=CLAVE).status_code == 404
    falso = "20261226T101500000000Z-0a1b2c3d"
    assert cliente.put(f"/inspecciones/{falso}/revision?etiqueta=ok", headers=CLAVE).status_code == 404
    assert cliente.put(f"/inspecciones/{falso}/revision?etiqueta=otro", headers=CLAVE).status_code == 422


@pytest.mark.parametrize("ruta", ["/modelo", "/resultados", "/resumen"])
def test_key_is_required(cliente, ruta, monkeypatch):
    assert cliente.get(ruta).status_code == 401
    assert cliente.get(ruta, headers={"x-clave": "otra"}).status_code == 401
    monkeypatch.delenv("CLAVE_ACCESO")
    assert cliente.get(ruta, headers={"x-clave": ""}).status_code == 503  # sin configurar no se abre


def test_rejects_bad_input(cliente):
    def enviar(datos, consulta=""):
        return cliente.post("/inspecciones" + consulta, content=datos, headers=CLAVE).status_code

    assert enviar(b"") == 400
    assert enviar(b"esto no es una foto") == 415
    assert enviar(foto()[:200]) == 415  # cortada a la mitad
    assert enviar(b"x" * (modulo.MAX_BYTES + 1)) == 413
    assert enviar(foto(), "?lote=../otro") == 422
    assert cliente.get("/resultados", headers=CLAVE).json() == []


def test_saved_photo_has_no_metadata(cliente):
    exif = Image.Exif()
    exif[271] = "Celular X"
    cliente.post("/inspecciones", content=foto(exif=exif), headers=CLAVE)
    url = cliente.get("/resultados", headers=CLAVE).json()[0]["foto"]
    if url.startswith("data:"):
        guardada = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1])))
        assert dict(guardada.getexif()) == {}


def test_screen_and_health_are_open(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and "VisionQC" in r.text
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert cliente.get("/salud").json() == {"estado": "ok"}


def test_lambda_handler_with_api_gateway_event(cliente):
    """El evento tal como lo manda API Gateway (HTTP API, formato 2.0), con la foto en base64."""
    evento = {
        "version": "2.0", "routeKey": "$default", "rawPath": "/inspecciones", "rawQueryString": "lote=L9",
        "headers": {"content-type": "image/jpeg", "x-clave": "secreta", "host": "x"},
        "requestContext": {
            "http": {"method": "POST", "path": "/inspecciones", "sourceIp": "1.1.1.1"},
            "stage": "$default",
        },
        "body": base64.b64encode(foto(CON_MOHO)).decode(), "isBase64Encoded": True,
    }
    r = modulo.handler(evento, None)
    assert r["statusCode"] == 201
    cuerpo = json.loads(r["body"])
    assert (cuerpo["resultado"], cuerpo["lote"]) == ("moho", "L9")
