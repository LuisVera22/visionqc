import base64
import io
import json
from datetime import UTC, datetime, timedelta

import boto3
import pytest
from api import app as modulo
from api.storage import AlmacenAWS, AlmacenLocal
from api.tablero import indicadores, riesgo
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
        yield AlmacenLocal()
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
    assert all(i["foto"].startswith(("fotos/", "https://")) and "pk" not in i for i in todos)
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


def test_dashboard_counts_what_people_and_model_said(cliente):
    ids = [
        cliente.post("/inspecciones?lote=A&camara=camara-01", content=foto(c), headers=CLAVE).json()["id"]
        for c in (SANO, SANO, CON_MOHO, DUDOSO)
    ]
    t = cliente.get("/tablero?lote=A", headers=CLAVE).json()
    assert t["por_estado"] == {"ok": 2, "moho": 1, "revisar": 1}
    assert (t["alertas"], t["alertas_activas"], t["confirmados"]) == (2, 2, 0)
    assert [i["camara"] for i in t["ultimas"]] == ["CAMARA-01"] * 4

    # El modelo dejó pasar un panetón con moho: la persona lo corrige y manda su respuesta
    cliente.put(f"/inspecciones/{ids[0]}/revision?etiqueta=moho", headers=CLAVE)
    cliente.put(f"/inspecciones/{ids[2]}/revision?etiqueta=moho", headers=CLAVE)
    t = cliente.get("/tablero?lote=A", headers=CLAVE).json()
    assert t["por_estado"] == {"ok": 1, "moho": 2, "revisar": 1}
    assert (t["alertas"], t["alertas_activas"]) == (3, 3)  # confirmar el moho no cierra la alerta
    assert t["alertas_por_estado"] == {"reconocida": 2, "nueva": 1}
    assert (t["aciertos"], t["confirmados"]) == (1, 2)
    assert sum(t["serie"].values()) == 4


def test_dashboard_period_filter(cliente):
    cliente.post("/inspecciones?lote=A", content=foto(), headers=CLAVE)
    pasado, futuro = "2020-01-01T00:00:00Z", "2999-01-01T00:00:00Z"
    for ruta in ("/tablero?", "/tablero?lote=A&"):
        assert cliente.get(f"{ruta}desde={pasado}", headers=CLAVE).json()["total"] == 1
        assert cliente.get(f"{ruta}desde={futuro}", headers=CLAVE).json()["total"] == 0
    assert cliente.get("/tablero?desde=2020-01-01T00:00:00", headers=CLAVE).status_code == 422


def test_series_uses_the_viewer_time_zone():
    item = {"fecha": "2026-12-30T01:30:00+00:00", "resultado": "ok", "probabilidades": {}, "ms": 5}
    assert indicadores([item], "hora", -300)["serie"] == {"2026-12-29T20": 1}
    assert indicadores([], "dia", 0)["riesgo_promedio"] is None


def test_risk_levels():
    def de(resultado, moho=0.0, **extra):
        return riesgo({"resultado": resultado, "probabilidades": {"moho": moho}, **extra})

    assert de("moho", 0.9) == "alto" and de("moho", 0.6) == "medio"
    assert de("revisar") == "medio" and de("ok") == "bajo" and de("sin_modelo") is None
    assert de("moho", 0.6, revision="moho") == "alto" and de("moho", 0.9, revision="ok") == "bajo"


def test_camera_heartbeat(cliente):
    assert cliente.get("/tablero", headers=CLAVE).json()["camaras"] == []
    assert cliente.put("/camaras/camara-01", headers=CLAVE).status_code == 204
    assert cliente.put("/camaras/<b>", headers=CLAVE).status_code == 422
    camaras = cliente.get("/tablero", headers=CLAVE).json()["camaras"]
    assert [(c["nombre"], c["activa"]) for c in camaras] == [("CAMARA-01", True)]
    assert cliente.get("/tablero", headers=CLAVE).json()["total"] == 0


def test_report_csv(cliente):
    cliente.post("/inspecciones?lote=A&camara=C1", content=foto(CON_MOHO), headers=CLAVE)
    r = cliente.get("/reporte?minutos_utc=-300", headers=CLAVE)
    lineas = r.content.decode("utf-8-sig").splitlines()
    assert r.headers["content-type"].startswith("text/csv") and len(lineas) == 2
    assert ",A,C1,moho," in lineas[1]


def test_new_routes_need_the_key(cliente):
    for metodo, ruta in (("GET", "/tablero"), ("GET", "/reporte"), ("PUT", "/camaras/C1")):
        assert cliente.request(metodo, ruta).status_code == 401
    for ruta in ("/camara", "/dashboard"):
        r = cliente.get(ruta)
        assert r.status_code == 200 and "{{" not in r.text
        assert "camera=(self)" in r.headers["permissions-policy"]


def test_local_station_without_model_gives_no_verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("VISIONQC_LOCAL", "1")
    monkeypatch.setenv("CLAVE_ACCESO", "secreta")
    monkeypatch.setenv("CARPETA_MODELO", str(tmp_path / "vacia"))
    monkeypatch.setenv("CARPETA_LOCAL", str(tmp_path / "fotos"))
    for f in (modulo.clasificador, modulo.almacen):
        f.cache_clear()
    c = TestClient(modulo.app)
    try:
        assert c.get("/modelo", headers=CLAVE).json()["medido_con"] == "sin_modelo"
        i = c.post("/inspecciones", content=foto(CON_MOHO), headers=CLAVE).json()
        assert (i["resultado"], i["probabilidades"]) == ("sin_modelo", {})
        t = c.get("/tablero", headers=CLAVE).json()
        assert (t["riesgo_promedio"], t["alertas"]) == (None, 0)
        c.put(f"/inspecciones/{i['id']}/revision?etiqueta=moho", headers=CLAVE)
        modulo.almacen.cache_clear()  # como si se cerrara y se volviera a abrir
        t = c.get("/tablero", headers=CLAVE).json()
        # Lo que marcó la persona se cuenta, pero no como acierto de un modelo que no existe
        assert (t["por_estado"], t["confirmados"], t["alertas"]) == ({"moho": 1}, 0, 1)
        url = "/" + t["ultimas"][0]["foto"]
        assert c.get(url).headers["content-type"] == "image/jpeg"
        assert c.get(url.split("?")[0]).status_code == 404
    finally:
        for f in (modulo.clasificador, modulo.almacen):
            f.cache_clear()


def test_key_can_live_in_parameter_store(cliente, monkeypatch):
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "prueba")
    monkeypatch.delenv("CLAVE_ACCESO")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("PARAMETRO_CLAVE", "/visionqc/acceso")
    modulo.clave_guardada.cache_clear()
    with mock_aws():
        boto3.client("ssm", region_name="us-east-1").put_parameter(
            Name="/visionqc/acceso", Value="otra", Type="SecureString"
        )
        assert cliente.get("/modelo", headers={"x-clave": "otra"}).status_code == 200
        assert cliente.get("/modelo", headers=CLAVE).status_code == 401
    modulo.clave_guardada.cache_clear()


def test_without_model_aws_fails_instead_of_running_empty(tmp_path, monkeypatch):
    monkeypatch.delenv("VISIONQC_LOCAL", raising=False)
    monkeypatch.delenv("SIN_MODELO", raising=False)
    monkeypatch.setenv("CARPETA_MODELO", str(tmp_path))
    modulo.clasificador.cache_clear()
    with pytest.raises(FileNotFoundError):
        modulo.clasificador()
    monkeypatch.setenv("SIN_MODELO", "1")
    assert modulo.clasificador().ficha["medido_con"] == "sin_modelo"
    modulo.clasificador.cache_clear()


def id_de(momento: datetime, final="0a1b2c3d") -> str:
    return f"{momento:%Y%m%dT%H%M%S%f}Z-{final}"


def test_resent_photo_is_stored_once_with_its_capture_time(cliente):
    tomada = datetime.now(UTC) - timedelta(hours=3)
    ruta = f"/inspecciones?lote=A&id={id_de(tomada)}"
    a = cliente.post(ruta, content=foto(CON_MOHO), headers=CLAVE)
    cliente.put(f"/inspecciones/{a.json()['id']}/accion?que=reconocida&version=0", headers=CLAVE)
    b = cliente.post(ruta, content=foto(CON_MOHO), headers=CLAVE)
    assert (a.status_code, b.status_code) == (201, 200)
    t = cliente.get("/tablero", headers=CLAVE).json()
    assert t["total"] == 1
    i = t["ultimas"][0]
    assert i["fecha"] == tomada.isoformat(timespec="seconds") and i["recibida"] > i["fecha"]
    assert i["estado_alerta"] == "reconocida"  # el reenvío no borró lo que hizo la persona


def test_second_save_of_the_same_photo_is_refused(almacen):
    item = {"id": id_de(datetime.now(UTC)), "lote": "A", "resultado": "ok", "probabilidades": {}, "ms": 1}
    assert almacen.guardar(item, b"x") is True
    assert almacen.guardar({**item, "resultado": "moho"}, b"x") is False
    assert almacen.obtener(item["id"])["resultado"] == "ok"


@pytest.mark.parametrize(
    "malo",
    ["abc", "20261399T000000000000Z-0a1b2c3d", id_de(datetime(2020, 1, 1)), id_de(datetime(2999, 1, 1))],
)
def test_photo_id_from_a_wrong_clock_is_rejected(cliente, malo):
    assert cliente.post(f"/inspecciones?id={malo}", content=foto(), headers=CLAVE).status_code == 422


def test_alert_goes_through_its_states_without_silent_overwrites(cliente):
    id_ = cliente.post("/inspecciones?lote=A", content=foto(CON_MOHO), headers=CLAVE).json()["id"]

    def accion(que, version):
        return cliente.put(f"/inspecciones/{id_}/accion?que={que}&version={version}", headers=CLAVE)

    r = accion("reconocida", 0)
    assert (r.status_code, r.json()["estado_alerta"], r.json()["version"]) == (200, "reconocida", 1)
    assert accion("falsa_alarma", 0).status_code == 409  # otro equipo que aún la veía como nueva
    assert cliente.get("/tablero", headers=CLAVE).json()["abiertas"][0]["estado_alerta"] == "reconocida"
    r = accion("resuelta", 1).json()
    assert [a["que"] for a in r["acciones"]] == ["reconocida", "resuelta"] and all(
        a["fecha"] for a in r["acciones"]
    )
    t = cliente.get("/tablero", headers=CLAVE).json()
    assert (t["abiertas"], t["alertas_activas"], t["confirmados"]) == ([], 0, 0)
    assert "reconocida" in cliente.get("/reporte", headers=CLAVE).text
    assert accion("otra", 2).status_code == 422
    inexistente = f"/inspecciones/{id_de(datetime.now(UTC))}/accion?que=resuelta&version=0"
    assert cliente.put(inexistente, headers=CLAVE).status_code == 404


def test_false_alarm_counts_as_a_model_miss(cliente):
    id_ = cliente.post("/inspecciones", content=foto(CON_MOHO), headers=CLAVE).json()["id"]
    cliente.put(f"/inspecciones/{id_}/accion?que=falsa_alarma&version=0", headers=CLAVE)
    t = cliente.get("/tablero", headers=CLAVE).json()
    assert (t["por_estado"], t["aciertos"], t["confirmados"]) == ({"ok": 1}, 0, 1)
    assert t["abiertas"] == []


def test_camera_reports_its_queue(cliente):
    cliente.put("/camaras/C1?pendientes=3", headers=CLAVE)
    assert cliente.get("/tablero", headers=CLAVE).json()["camaras"][0]["pendientes"] == 3


def test_ticket_is_empty_without_websocket(cliente):
    assert cliente.post("/ticket", headers=CLAVE).json() == {"url": None, "ticket": None}
