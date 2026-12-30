"""API del piloto: recibe la foto de un panetón, la clasifica y guarda la inspección.

En AWS corre en Lambda (imagen Docker) detrás de API Gateway. En la PC, con HTTPS para que el
celular pueda usar su cámara:

    visionqc estacion
"""

from __future__ import annotations

import csv
import hmac
import io
import logging
import os
import re
import secrets
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from mangum import Mangum
from PIL import Image, ImageOps, UnidentifiedImageError

from api.storage import AlmacenAWS, AlmacenLocal, Desactualizado
from api.tablero import abiertas, acciones, es_alerta, estado, estado_alerta, indicadores, riesgo
from api.tiempo_real import Avisos, SinAvisos
from visionqc.inference import SIN_MODELO, Clasificador, SinModelo, Umbrales, decidir

AQUI = Path(__file__).parent
MAX_BYTES = 4_000_000  # Lambda recibe 6 MB como máximo y la foto llega en base64 (un tercio más)
MAX_PIXELES = 40_000_000
LADO_GUARDADO = 1600
RESUMEN_MAX = 1000
CAMARA_VIVA = timedelta(seconds=75)  # el celular avisa cada 30 s
PARTES = ("cabeza.html", "comun.css", "comun.js", "iconos.html", "entrada.html", "marco.html")
NOMBRE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,39}")
ID = re.compile(r"\d{8}T\d{12}Z-[0-9a-f]{8}")  # fecha de la foto en UTC y ocho letras al azar
ESPERA_MAX = timedelta(days=30)  # cuánto puede tardar en llegar una foto que quedó en el celular

log = logging.getLogger("visionqc")
log.setLevel(logging.INFO)


def en_la_pc() -> bool:
    return os.environ.get("VISIONQC_LOCAL") == "1"


@lru_cache
def clasificador() -> Clasificador | SinModelo:
    carpeta = Path(os.environ.get("CARPETA_MODELO", AQUI / "pesos"))
    # En AWS hay que pedirlo a propósito (SIN_MODELO=1): si falta el modelo por error, la API debe fallar
    se_permite = en_la_pc() or os.environ.get("SIN_MODELO") == "1"
    if se_permite and not (carpeta / "model.onnx").exists():
        return SinModelo()
    return Clasificador(carpeta)


@lru_cache
def almacen():
    if en_la_pc():
        carpeta = os.environ.get("CARPETA_LOCAL")
        return AlmacenLocal(Path(carpeta) if carpeta else None)
    return AlmacenAWS(os.environ["TABLA"], os.environ["BUCKET"], os.environ["AWS_REGION"])


@lru_cache
def avisos() -> Avisos | SinAvisos:
    url = os.environ.get("WS_URL")
    return Avisos(url, os.environ["WS_TABLA"], os.environ["AWS_REGION"]) if url else SinAvisos()


def umbrales() -> Umbrales:
    return Umbrales(
        defecto=float(os.environ.get("UMBRAL_DEFECTO", Umbrales.defecto)),
        ok=float(os.environ.get("UMBRAL_OK", Umbrales.ok)),
    )


@lru_cache
def clave_guardada(parametro: str) -> str:
    """La clave vive en Parameter Store. Se lee una vez por instancia de Lambda."""
    import boto3

    ssm = boto3.client("ssm", region_name=os.environ["AWS_REGION"])
    return ssm.get_parameter(Name=parametro, WithDecryption=True)["Parameter"]["Value"].strip()


def exigir_clave(x_clave: Annotated[str, Header()] = "") -> None:
    esperada = os.environ.get("CLAVE_ACCESO", "")
    if not esperada and (parametro := os.environ.get("PARAMETRO_CLAVE")):
        esperada = clave_guardada(parametro)
    if not esperada:  # mal configurada: se cierra, no se abre
        raise HTTPException(503, "La API no tiene clave de acceso configurada.")
    if not hmac.compare_digest(x_clave.encode(), esperada.encode()):
        raise HTTPException(401, "Clave de acceso incorrecta.")


def leer_nombre(valor: str | None, que: str) -> str | None:
    if valor is None or not valor.strip():
        return None
    valor = valor.strip().upper()
    if not NOMBRE.fullmatch(valor):
        raise HTTPException(422, f"{que} solo puede tener letras, números, guion y guion bajo (máximo 40).")
    return valor


def leer_lote(lote: Annotated[str | None, Query()] = None) -> str | None:
    return leer_nombre(lote, "El lote")


def leer_camara(camara: Annotated[str | None, Query()] = None) -> str | None:
    return leer_nombre(camara, "El nombre de la cámara")


def leer_id(id: Annotated[str | None, Query()] = None) -> str:
    """El celular crea el id al tomar la foto. Si la reenvía, el id es el mismo y no se duplica."""
    ahora = datetime.now(UTC)
    if id is None:
        return f"{ahora:%Y%m%dT%H%M%S%f}Z-{secrets.token_hex(4)}"
    try:
        if not ID.fullmatch(id):
            raise ValueError
        tomada = fecha_de(id)
    except ValueError:
        raise HTTPException(422, "El identificador de la foto no es válido.") from None
    if not ahora - ESPERA_MAX < tomada < ahora + timedelta(minutes=10):
        raise HTTPException(422, "La fecha u hora del celular no es correcta. Corrígela en sus ajustes.")
    return id


def fecha_de(id_: str) -> datetime:
    return datetime.strptime(id_[:22], "%Y%m%dT%H%M%S%fZ").replace(tzinfo=UTC)


def con_detalle(item: dict, alm) -> dict:
    """La inspección como la muestran las pantallas."""
    return {
        **item,
        "riesgo": riesgo(item),
        "alerta": es_alerta(item),
        "estado_alerta": estado_alerta(item),
        "acciones": acciones(item),
        "version": len(item.get("acciones", [])),
        "foto": alm.url_foto(item["id"]),
    }


def leer_desde(desde: Annotated[datetime | None, Query()] = None) -> str:
    """Convierte una fecha en el comienzo de id que le corresponde."""
    if desde is None:
        return ""
    if desde.tzinfo is None:
        raise HTTPException(422, "La fecha debe llevar zona horaria.")
    return f"{desde.astimezone(UTC):%Y%m%dT%H%M%S}"


def abrir_foto(datos: bytes) -> Image.Image:
    if not datos:
        raise HTTPException(400, "No llegó ninguna foto.")
    if len(datos) > MAX_BYTES:
        raise HTTPException(413, "La foto pesa más de 4 MB.")
    try:
        imagen = Image.open(io.BytesIO(datos), formats=["JPEG", "PNG", "WEBP"])
        if imagen.width * imagen.height > MAX_PIXELES:
            raise HTTPException(413, "La foto tiene demasiada resolución.")
        return ImageOps.exif_transpose(imagen).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(415, "No pude leer la foto. Usa JPG, PNG o WEBP.") from exc


def a_jpeg(imagen: Image.Image) -> bytes:
    """Se guarda recodificada: más liviana y sin los metadatos del celular (p. ej. la ubicación)."""
    copia = imagen.copy()
    copia.thumbnail((LADO_GUARDADO, LADO_GUARDADO))
    salida = io.BytesIO()
    copia.save(salida, "JPEG", quality=88)
    return salida.getvalue()


app = FastAPI(title="VisionQC Panetones", version="0.2.0", docs_url=None, redoc_url=None, openapi_url=None)
privado = APIRouter(dependencies=[Depends(exigir_clave)])


@lru_cache
def pagina(nombre: str) -> str:
    """Una sola respuesta por pantalla: lo común (estilo, clave, llamadas) se inserta aquí."""
    html = (AQUI / "static" / f"{nombre}.html").read_text(encoding="utf-8")
    for parte in PARTES:
        html = html.replace(f"{{{{{parte}}}}}", (AQUI / "static" / parte).read_text(encoding="utf-8"))
    return html


def origen_ws() -> str:
    url = avisos().url
    return " " + "/".join(url.split("/")[:3]) if url else ""


def servir(nombre: str) -> HTMLResponse:
    return HTMLResponse(
        pagina(nombre),
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                f"connect-src 'self'{origen_ws()}; img-src 'self' data: blob: https://*.amazonaws.com; "
                "media-src 'self' blob:; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            ),
            "Permissions-Policy": "camera=(self), microphone=(), geolocation=()",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-cache",
        },
    )


@app.get("/")
def pantalla_inicio() -> HTMLResponse:
    return servir("index")


@app.get("/camara")
def pantalla_camara() -> HTMLResponse:
    """El celular fijo de la estación."""
    return servir("camara")


@app.get("/dashboard")
def pantalla_dashboard() -> HTMLResponse:
    """El otro dispositivo: se actualiza solo."""
    return servir("dashboard")


@app.get("/salud")
def salud() -> dict:
    return {"estado": "ok"}


@privado.get("/modelo")
def modelo(clf: Annotated[Clasificador, Depends(clasificador)]) -> dict:
    u = umbrales()
    return {**clf.ficha, "umbral_defecto": u.defecto, "umbral_ok": u.ok}


@privado.post("/inspecciones", status_code=201)
async def inspeccionar(
    request: Request,
    response: Response,
    id_: Annotated[str, Depends(leer_id)],
    canal: Annotated[object, Depends(avisos)],
    clf: Annotated[Clasificador, Depends(clasificador)],
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    camara: Annotated[str | None, Depends(leer_camara)],
) -> dict:
    """El cuerpo es la foto tal cual (image/jpeg, image/png o image/webp)."""
    datos = await request.body()
    if repetida := alm.obtener(id_):
        response.status_code = 200
        return repetida
    inicio = time.perf_counter()
    imagen = abrir_foto(datos)
    probabilidades = clf.probabilidades(imagen)
    item = {
        "id": id_,
        "fecha": fecha_de(id_).isoformat(timespec="seconds"),
        "recibida": datetime.now(UTC).isoformat(timespec="seconds"),
        "lote": lote or "SIN-LOTE",
        "camara": camara or "MANUAL",
        "resultado": decidir(probabilidades, umbrales()),
        "probabilidades": {k: round(p, 4) for k, p in probabilidades.items()},
        "ms": round((time.perf_counter() - inicio) * 1000),
    }
    if not alm.guardar(item, a_jpeg(imagen)):  # llegó dos veces a la vez
        response.status_code = 200
        return alm.obtener(id_)
    canal.avisar("inspeccion", id_)
    log.info("inspeccion %(id)s lote=%(lote)s resultado=%(resultado)s ms=%(ms)s", item)
    return item


@privado.get("/resultados")
def resultados(
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    limite: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[dict]:
    return [{**i, "foto": alm.url_foto(i["id"])} for i in alm.listar(lote, limite)]


@privado.get("/resumen")
def resumen(
    alm: Annotated[object, Depends(almacen)], lote: Annotated[str | None, Depends(leer_lote)]
) -> dict:
    """Indicadores de las últimas inspecciones. Los aciertos salen solo de lo que confirmó una persona."""
    items = alm.listar(lote, RESUMEN_MAX)
    # "revisar" no es una respuesta del modelo, así que no cuenta como acierto ni como error
    juzgados = [i for i in items if i.get("revision") and i["resultado"] not in ("revisar", SIN_MODELO)]
    con_moho = [i for i in items if i.get("revision") == "moho"]
    return {
        "lote": lote,
        "total": len(items),
        "por_resultado": dict(Counter(i["resultado"] for i in items)),
        "confirmados": len(juzgados),
        "aciertos": sum(i["revision"] == i["resultado"] for i in juzgados),
        "moho_confirmado": len(con_moho),
        "moho_no_visto": sum(i["resultado"] == "ok" for i in con_moho),
        "tope": RESUMEN_MAX,
    }


@privado.put("/inspecciones/{id_}/revision")
def revisar(
    id_: str,
    etiqueta: Annotated[str, Query(pattern="^(ok|moho|deforme)$")],
    alm: Annotated[object, Depends(almacen)],
    canal: Annotated[object, Depends(avisos)],
) -> dict:
    """La persona dice qué era en realidad. Sirve para medir el modelo y para armar el dataset propio."""
    return anotar(id_, etiqueta, None, alm, canal)


@privado.put("/inspecciones/{id_}/accion")
def accionar(
    id_: str,
    que: Literal["ok", "moho", "deforme", "reconocida", "resuelta", "falsa_alarma"],
    version: Annotated[int, Query(ge=0)],
    alm: Annotated[object, Depends(almacen)],
    canal: Annotated[object, Depends(avisos)],
) -> dict:
    """Confirmar un panetón o atender su alerta. `version` es cuántas acciones veía quien pulsó: si otro
    dispositivo se adelantó, responde 409 y no pisa nada. No se guarda quién: hay una sola clave."""
    return anotar(id_, que, version, alm, canal)


def anotar(id_: str, que: str, version: int | None, alm, canal) -> dict:
    accion = {"que": que, "fecha": datetime.now(UTC).isoformat(timespec="seconds")}
    # Una falsa alarma dice que el panetón estaba sano; reconocer o resolver no dice qué era
    revision = {"ok": "ok", "falsa_alarma": "ok", "moho": "moho", "deforme": "deforme"}.get(que)
    try:
        item = alm.anotar(id_, accion, revision, version) if ID.fullmatch(id_) else None
    except Desactualizado:
        raise HTTPException(409, "Otro dispositivo la actualizó primero. Mira cómo quedó.") from None
    if item is None:
        raise HTTPException(404, "No existe esa inspección.")
    canal.avisar("accion", id_)
    return con_detalle(item, alm)


@privado.get("/tablero")
def tablero(
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    desde: Annotated[str, Depends(leer_desde)],
    por: Literal["hora", "dia"] = "dia",
    minutos_utc: Annotated[int, Query(ge=-840, le=840)] = 0,
    limite: Annotated[int, Query(ge=1, le=50)] = 12,
) -> dict:
    """Todo lo que el dashboard necesita, en una sola llamada: se consulta cada pocos segundos."""
    items = alm.listar(lote, RESUMEN_MAX, desde)
    limite_vida = datetime.now(UTC) - CAMARA_VIVA
    return {
        **indicadores(items, por, minutos_utc),
        "tope": RESUMEN_MAX,
        "camaras": [
            {**c, "activa": datetime.fromisoformat(c["visto"]) > limite_vida} for c in alm.camaras()
        ],
        "abiertas": [con_detalle(i, alm) for i in abiertas(items)[:limite]],
        "ultimas": [con_detalle(i, alm) for i in items[:limite]],
    }


@privado.put("/camaras/{nombre}", status_code=204)
def latido(
    nombre: str,
    alm: Annotated[object, Depends(almacen)],
    pendientes: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> None:
    """El celular avisa que sigue encendido y cuántas fotos tiene por enviar."""
    nombre = leer_nombre(nombre, "El nombre de la cámara")
    if nombre:
        alm.latido(nombre, datetime.now(UTC).isoformat(timespec="seconds"), pendientes)


@privado.post("/ticket")
def ticket(canal: Annotated[object, Depends(avisos)]) -> dict:
    """Permiso de un solo uso para abrir el WebSocket. Sin WebSocket, el dashboard sigue consultando."""
    return {"url": canal.url, "ticket": canal.crear_ticket()}


@privado.get("/reporte")
def reporte(
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    desde: Annotated[str, Depends(leer_desde)],
    minutos_utc: Annotated[int, Query(ge=-840, le=840)] = 0,
) -> Response:
    """CSV de trazabilidad: qué se inspeccionó, qué dijo el modelo y qué hicieron las personas."""

    def local(fecha: str) -> str:
        if not fecha:
            return ""
        return f"{datetime.fromisoformat(fecha) + timedelta(minutes=minutos_utc):%Y-%m-%d %H:%M:%S}"

    salida = io.StringIO()
    hoja = csv.writer(salida)
    hoja.writerow(
        "id fecha recibida lote camara modelo prob_moho persona estado riesgo alerta acciones ms".split()
    )
    for i in alm.listar(lote, RESUMEN_MAX, desde):
        historia = " | ".join(f"{a['que']} {local(a['fecha'])}".strip() for a in acciones(i))
        hoja.writerow([
            i["id"], local(i["fecha"]), local(i.get("recibida", i["fecha"])), i["lote"],
            i.get("camara", ""), i["resultado"],
            i["probabilidades"].get("moho", ""), i.get("revision", ""), estado(i), riesgo(i) or "",
            estado_alerta(i) or "", historia, i["ms"],
        ])  # fmt: skip
    # La marca inicial hace que Excel lea bien las tildes
    return Response("\ufeff" + salida.getvalue(), media_type="text/csv; charset=utf-8")


@app.get("/fotos/{id_}")
def foto_local(id_: str, alm: Annotated[object, Depends(almacen)], firma: str = "") -> Response:
    """Solo en la PC. En AWS las fotos salen de S3 con una dirección firmada."""
    datos = alm.foto(id_, firma) if hasattr(alm, "foto") else None
    if datos is None:
        raise HTTPException(404, "No existe esa foto.")
    return Response(datos, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


app.include_router(privado)
http = Mangum(app, lifespan="off")


def handler(evento: dict, contexto) -> dict:
    if "connectionId" in evento.get("requestContext", {}):  # viene del WebSocket
        return avisos().atender(evento)
    return http(evento, contexto)


if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    clasificador()  # se carga al arrancar: así la primera foto no espera a que se lea el modelo
