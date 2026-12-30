"""Guarda una copia de las imágenes de una corrida, separadas por el uso que tuvieron.

Deja en la carpeta de destino:
    entrenamiento.zip, validacion.zip, prueba.zip   descomprimidos en data/ reconstruyen lo que se usó
    imagenes.csv    una fila por imagen del catálogo: su uso, su clase, su fuente y su huella SHA-256
    LEEME.txt       crédito y licencia de cada fuente (también va dentro de cada zip)
    resumen.json    cuántas hay, cuánto pesan y qué falta
"""

from __future__ import annotations

import csv
import hashlib
import json
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from visionqc.catalog import OWN_SOURCE, Record
from visionqc.roboflow import ExternalDataset
from visionqc.split import de_etapa, de_validacion

USOS = ("entrenamiento", "validacion", "prueba")
SIN_USAR = "sin_usar"  # estaban en el catálogo, pero el tope por clase las dejó fuera


def usos(records: list[Record], cfg: dict) -> dict[str, str]:
    """Para qué sirvió cada imagen, con las mismas reglas que usa el entrenamiento."""
    uso = dict.fromkeys((r.image_path for r in records), SIN_USAR)
    for etapa in cfg["stages"]:
        uso.update((r.image_path, "entrenamiento") for r in de_etapa(records, etapa, cfg["split"]["seed"]))
    uso.update((r.image_path, "validacion") for r in de_validacion(records))
    uso.update((r.image_path, "prueba") for r in records if r.split in ("test", "test_externo"))
    return uso


def creditos(records: list[Record], fuentes: list[ExternalDataset]) -> str:
    presentes = {r.source for r in records}
    partes = [
        "Imágenes usadas para entrenar y medir el modelo de VisionQC.",
        "",
        "Las públicas son recortes de las fotos originales, una por cada caja etiquetada. Se renombraron las",
        "clases a ok y moho. Al usarlas o compartirlas hay que mantener este crédito.",
    ]
    for f in fuentes:
        if f.name in presentes:
            partes += ["", f"{f.project}, de {f.workspace} (Roboflow Universe), versión {f.version}",
                       f"  {f.url}", f"  Licencia: {f.license}"]
            if f.license == "CC BY 4.0":
                partes.append("  https://creativecommons.org/licenses/by/4.0/")
    if OWN_SOURCE in presentes:
        partes += ["", "Fotos propias del proyecto."]
    return "\n".join(partes) + "\n"


def guardar(
    records: list[Record], cfg: dict, data_root: Path, fuentes: list[ExternalDataset], destino: Path
) -> dict:
    """Arma los zip y devuelve el resumen. Lo que falte en disco se anota; no se inventa ni se calla."""
    destino.mkdir(parents=True, exist_ok=True)
    uso, leeme = usos(records, cfg), creditos(records, fuentes)
    (destino / "LEEME.txt").write_text(leeme, encoding="utf-8")
    # Las fotos ya vienen comprimidas en JPEG: el zip solo las junta
    zips = {u: zipfile.ZipFile(destino / f"{u}.zip", "w", zipfile.ZIP_STORED) for u in USOS}
    cuenta, faltan = {u: Counter() for u in USOS}, []
    try:
        for z in zips.values():
            z.writestr("LEEME.txt", leeme)
            for meta in sorted((data_root / "external").glob("*/source.json")):  # el catálogo los necesita
                z.write(meta, meta.relative_to(data_root).as_posix())
        with (destino / "imagenes.csv").open("w", newline="", encoding="utf-8") as f:
            tabla = csv.writer(f)
            tabla.writerow(["uso", "clase", "fuente", "licencia", "split", "sha256", "archivo"])
            for r in records:
                u, huella = uso[r.image_path], ""
                if u != SIN_USAR:
                    archivo = data_root / r.image_path
                    if archivo.exists():
                        datos = archivo.read_bytes()
                        huella = hashlib.sha256(datos).hexdigest()
                        zips[u].writestr(r.image_path, datos)
                        cuenta[u][r.label] += 1
                    else:
                        faltan.append(r.image_path)
                        huella = "FALTA"
                tabla.writerow([u, r.label, r.source, r.license, r.split, huella, r.image_path])
    finally:
        for z in zips.values():
            z.close()
    return {
        "imagenes": {u: dict(c) for u, c in cuenta.items()},
        "total": sum(sum(c.values()) for c in cuenta.values()),
        "sin_usar": sum(1 for u in uso.values() if u == SIN_USAR),
        "faltan": faltan,
        "bytes": sum(p.stat().st_size for p in destino.iterdir()),
    }


def volver_a_medir(records: list[Record], data_root: Path, corrida: Path) -> dict:
    """Pasa el modelo guardado por las imágenes de prueba: si son las mismas, da los mismos aciertos."""
    from visionqc.inference import Clasificador

    clf = Clasificador(corrida)
    medido = json.loads((corrida / "metrics.json").read_text(encoding="utf-8"))
    parte = "test" if medido.get("test") else "test_externo"
    matriz = np.zeros((len(clf.labels), len(clf.labels)), dtype=int)
    for r in records:
        if r.split == parte and (data_root / r.image_path).exists():
            with Image.open(data_root / r.image_path) as im:
                p = clf.probabilidades(ImageOps.exif_transpose(im))
            matriz[clf.labels.index(r.label), clf.labels.index(max(p, key=p.get))] += 1
    antes = medido[parte]["confusion_matrix"]
    return {"clases": clf.labels, "antes": antes, "ahora": matriz.tolist(), "igual": matriz.tolist() == antes}
