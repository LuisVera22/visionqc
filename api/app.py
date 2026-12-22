"""API del piloto: recibe la foto de un panetón, la clasifica y guarda la inspección.

En AWS corre en Lambda (imagen Docker) detrás de API Gateway. En la PC:

    VISIONQC_LOCAL=1 CLAVE_ACCESO=prueba uvicorn api.app:app
"""

from __future__ import annotations

import hmac
import io
import logging
import os
import re
import secrets
import time
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from mangum import Mangum
from PIL import Image, ImageOps, UnidentifiedImageError

from api.storage import AlmacenAWS, AlmacenMemoria
from visionqc.inference import Clasificador, Umbrales, decidir

AQUI = Path(__file__).parent
MAX_BYTES = 4_000_000  # Lambda recibe 6 MB como máximo y la foto llega en base64 (un tercio más)
MAX_PIXELES = 40_000_000
LADO_GUARDADO = 1600
RESUMEN_MAX = 1000
LOTE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,39}")
ID = r"^\d{8}T\d{12}Z-[0-9a-f]{8}$"

log = logging.getLogger("visionqc")
log.setLevel(logging.INFO)


@lru_cache
def clasificador() -> Clasificador:
    return Clasificador(Path(os.environ.get("CARPETA_MODELO", AQUI / "pesos")))


@lru_cache
def almacen():
    if os.environ.get("VISIONQC_LOCAL") == "1":
        return AlmacenMemoria()
    return AlmacenAWS(os.environ["TABLA"], os.environ["BUCKET"], os.environ["AWS_REGION"])


def umbrales() -> Umbrales:
    return Umbrales(
        defecto=float(os.environ.get("UMBRAL_DEFECTO", Umbrales.defecto)),
        ok=float(os.environ.get("UMBRAL_OK", Umbrales.ok)),
    )


def exigir_clave(x_clave: Annotated[str, Header()] = "") -> None:
    esperada = os.environ.get("CLAVE_ACCESO", "")
    if not esperada:  # mal configurada: se cierra, no se abre
        raise HTTPException(503, "La API no tiene clave de acceso configurada.")
    if not hmac.compare_digest(x_clave.encode(), esperada.encode()):
        raise HTTPException(401, "Clave de acceso incorrecta.")


def leer_lote(lote: Annotated[str | None, Query()] = None) -> str | None:
    if lote is None or not lote.strip():
        return None
    lote = lote.strip().upper()
    if not LOTE.fullmatch(lote):
        raise HTTPException(422, "El lote solo puede tener letras, números, guion y guion bajo (máximo 40).")
    return lote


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


@app.get("/", response_class=HTMLResponse)
def pantalla() -> HTMLResponse:
    return HTMLResponse(
        (AQUI / "static" / "index.html").read_text(encoding="utf-8"),
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data: blob: https://*.amazonaws.com; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            ),
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-cache",
        },
    )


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
    juzgados = [i for i in items if i.get("revision") and i["resultado"] != "revisar"]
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


app.include_router(privado)
handler = Mangum(app, lifespan="off")
