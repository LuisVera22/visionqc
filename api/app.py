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

from api.storage import AlmacenAWS, AlmacenLocal
from api.tablero import es_alerta, estado, indicadores, riesgo
from visionqc.inference import SIN_MODELO, Clasificador, SinModelo, Umbrales, decidir

AQUI = Path(__file__).parent
MAX_BYTES = 4_000_000  # Lambda recibe 6 MB como máximo y la foto llega en base64 (un tercio más)
MAX_PIXELES = 40_000_000
LADO_GUARDADO = 1600
RESUMEN_MAX = 1000
CAMARA_VIVA = timedelta(seconds=75)  # el celular avisa cada 30 s
NOMBRE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,39}")
ID = r"^\d{8}T\d{12}Z-[0-9a-f]{8}$"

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
    for parte in ("comun.css", "comun.js", "entrada.html"):
        html = html.replace(f"{{{{{parte}}}}}", (AQUI / "static" / parte).read_text(encoding="utf-8"))
    return html


def servir(nombre: str) -> HTMLResponse:
    return HTMLResponse(
        pagina(nombre),
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data: blob: https://*.amazonaws.com; "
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
    clf: Annotated[Clasificador, Depends(clasificador)],
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    camara: Annotated[str | None, Depends(leer_camara)],
) -> dict:
    """El cuerpo es la foto tal cual (image/jpeg, image/png o image/webp)."""
    inicio = time.perf_counter()
    imagen = abrir_foto(await request.body())
    probabilidades = clf.probabilidades(imagen)
    ahora = datetime.now(UTC)
    item = {
        "id": f"{ahora:%Y%m%dT%H%M%S%f}Z-{secrets.token_hex(4)}",
        "fecha": ahora.isoformat(timespec="seconds"),
        "lote": lote or "SIN-LOTE",
        "camara": camara or "MANUAL",
        "resultado": decidir(probabilidades, umbrales()),
        "probabilidades": {k: round(p, 4) for k, p in probabilidades.items()},
        "ms": round((time.perf_counter() - inicio) * 1000),
    }
    alm.guardar(item, a_jpeg(imagen))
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
) -> dict:
    """La persona dice qué era en realidad. Sirve para medir el modelo y para armar el dataset propio."""
    item = alm.revisar(id_, etiqueta) if re.match(ID, id_) else None
    if item is None:
        raise HTTPException(404, "No existe esa inspección.")
    return item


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
            {"nombre": n, "visto": v, "activa": datetime.fromisoformat(v) > limite_vida}
            for n, v in sorted(alm.camaras().items())
        ],
        "ultimas": [
            {**i, "riesgo": riesgo(i), "alerta": es_alerta(i), "foto": alm.url_foto(i["id"])}
            for i in items[:limite]
        ],
    }


@privado.put("/camaras/{nombre}", status_code=204)
def latido(nombre: str, alm: Annotated[object, Depends(almacen)]) -> None:
    """El celular avisa que sigue encendido."""
    nombre = leer_nombre(nombre, "El nombre de la cámara")
    if nombre:
        alm.latido(nombre, datetime.now(UTC).isoformat(timespec="seconds"))


@privado.get("/reporte")
def reporte(
    alm: Annotated[object, Depends(almacen)],
    lote: Annotated[str | None, Depends(leer_lote)],
    desde: Annotated[str, Depends(leer_desde)],
    minutos_utc: Annotated[int, Query(ge=-840, le=840)] = 0,
) -> Response:
    """CSV de trazabilidad: qué se inspeccionó, qué dijo el modelo y qué confirmó una persona."""
    salida = io.StringIO()
    hoja = csv.writer(salida)
    hoja.writerow("id fecha lote camara modelo prob_moho persona estado riesgo ms".split())
    for i in alm.listar(lote, RESUMEN_MAX, desde):
        fecha = datetime.fromisoformat(i["fecha"]) + timedelta(minutes=minutos_utc)
        hoja.writerow([
            i["id"], f"{fecha:%Y-%m-%d %H:%M:%S}", i["lote"], i.get("camara", ""), i["resultado"],
            i["probabilidades"].get("moho", ""), i.get("revision", ""), estado(i), riesgo(i) or "", i["ms"],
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
handler = Mangum(app, lifespan="off")
