"""Split train/val/test por panetón.

Reglas:
  1. Todas las fotos de un mismo panetón quedan en el mismo split (evita que el modelo
     "memorice" una unidad y las métricas salgan infladas).
  2. Solo las fotos propias se reparten; las fuentes externas van siempre a train.
     Así val y test miden el rendimiento sobre panetones reales.
  3. Se estratifica por tipo de defecto del panetón para que val/test tengan cada clase.
"""

from __future__ import annotations

import fnmatch
import random
import re
from collections import Counter, defaultdict

from visionqc.catalog import OWN_SOURCE, Record

SPLITS = ("train", "val", "test")
EXTERNAL_HOLDOUT = ("val_externo", "test_externo")

# "IMG_1_jpg.rf.3f2a_0.jpg" -> "IMG_1": Roboflow exporta varias copias aumentadas de una misma foto
_ROBOFLOW_SUFFIX = re.compile(r"(_(jpe?g|png|webp|bmp))?\.rf\..*$", re.IGNORECASE)


def _group_key(labels: set[str], defect_labels: list[str]) -> tuple[str, ...]:
    """Panetones con el mismo conjunto de defectos se reparten juntos."""
    return tuple(sorted(labels & set(defect_labels)))


def assign_splits(
    records: list[Record],
    val_frac: float,
    test_frac: float,
    seed: int,
    defect_labels: list[str],
) -> list[Record]:
    labels_by_id: dict[str, set[str]] = defaultdict(set)
    for r in records:
        if r.source == OWN_SOURCE:
            labels_by_id[r.panetone_id].add(r.label)

    groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for pid in sorted(labels_by_id):
        groups[_group_key(labels_by_id[pid], defect_labels)].append(pid)

    rng = random.Random(seed)
    assignment: dict[str, str] = {}
    for key in sorted(groups):
        ids = groups[key][:]
        rng.shuffle(ids)
        n = len(ids)
        n_test, n_val = round(n * test_frac), round(n * val_frac)
        if n >= 3:  # con 3 o más panetones garantizamos al menos uno en val y en test
            n_test, n_val = max(n_test, 1), max(n_val, 1)
        for i, pid in enumerate(ids):
            assignment[pid] = "test" if i < n_test else "val" if i < n_test + n_val else "train"

    for r in records:
        r.split = assignment[r.panetone_id] if r.source == OWN_SOURCE else "train"
    return records


def origin_id(record: Record) -> str:
    """Foto original de una imagen externa (une sus copias aumentadas y sus recortes)."""
    return f"{record.source}/{_ROBOFLOW_SUFFIX.sub('', record.image_path.rsplit('/', 1)[-1])}"


def hold_out_external(
    records: list[Record], frac: float, seed: int, defect_labels: list[str]
) -> list[Record]:
    """Aparta una fracción de las fotos externas en val_externo y otra igual en test_externo.

    Solo para el piloto, mientras no haya fotos propias. Llevan nombre aparte a propósito: miden
    al modelo sobre PAN público, no sobre panetones, y no deben confundirse con val y test.
    """
    labels_by_origin: dict[str, set[str]] = defaultdict(set)
    for r in records:
        if r.source != OWN_SOURCE:
            labels_by_origin[origin_id(r)].add(r.label)
    groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for oid in sorted(labels_by_origin):
        groups[_group_key(labels_by_origin[oid], defect_labels)].append(oid)

    rng = random.Random(seed)
    assignment: dict[str, str] = {}
    for key in sorted(groups):
        ids = groups[key]
        rng.shuffle(ids)
        n = round(len(ids) * frac)
        assignment.update(dict.fromkeys(ids[:n], "test_externo"))
        assignment.update(dict.fromkeys(ids[n : 2 * n], "val_externo"))
    for r in records:
        if r.source != OWN_SOURCE:
            r.split = assignment.get(origin_id(r), "train")
    return records


def summarize(records: list[Record]) -> dict[str, Counter]:
    summary: dict[str, Counter] = {s: Counter() for s in SPLITS}
    for r in records:
        summary.setdefault(r.split, Counter())[r.label] += 1
    return summary


def check_split(records: list[Record], labels: list[str]) -> tuple[list[str], list[str]]:
    """Devuelve (errores, avisos). Un error significa que el split no es confiable."""
    errors: list[str] = []
    warnings: list[str] = []

    bad_external = [r.image_path for r in records if r.source != OWN_SOURCE and r.split in ("val", "test")]
    if bad_external:
        errors.append(f"{len(bad_external)} imagen(es) externas en val/test (p. ej. {bad_external[0]})")

    splits_by_id: dict[str, set[str]] = defaultdict(set)
    for r in records:
        if r.source == OWN_SOURCE:
            splits_by_id[r.panetone_id].add(r.split)
    leaked = sorted(pid for pid, s in splits_by_id.items() if len(s) > 1)
    if leaked:
        errors.append(f"panetones repartidos en más de un split: {', '.join(leaked)}")

    own_ids = defaultdict(set)
    for r in records:
        if r.source == OWN_SOURCE:
            own_ids[r.label].add(r.panetone_id)
    for label in labels:
        if len(own_ids[label]) < 3:
            warnings.append(
                f"clase '{label}': solo {len(own_ids[label])} panetón(es) propio(s); "
                "con menos de 3 no se puede validar ni probar esa clase"
            )

    summary = summarize(records)
    for split in ("val", "test"):
        missing = [lbl for lbl in labels if summary[split][lbl] == 0]
        if missing:
            warnings.append(f"{split} no tiene fotos de: {', '.join(missing)}")
    return errors, warnings


def limitar_por_clase(records: list, maximo: int | None, seed: int) -> list:
    """Deja como mucho `maximo` imágenes por clase, elegidas al azar y siempre las mismas para esa semilla.

    Los datasets públicos traen muchos recortes parecidos de la clase más numerosa: usarlos todos alarga
    el entrenamiento y lo desbalancea.
    """
    if not maximo:
        return records
    por_clase: dict[str, list] = {}
    for r in records:
        por_clase.setdefault(r.label, []).append(r)
    azar = random.Random(seed)
    return [r for grupo in por_clase.values() for r in azar.sample(grupo, min(maximo, len(grupo)))]


def de_etapa(records: list[Record], etapa: dict, seed: int) -> list[Record]:
    """Las imágenes con las que aprende una etapa del entrenamiento."""
    elegidas = [
        r for r in records
        if r.split == "train" and any(fnmatch.fnmatch(r.source, p) for p in etapa["sources"])
    ]
    return limitar_por_clase(elegidas, etapa.get("max_por_clase"), seed)


def de_validacion(records: list[Record]) -> list[Record]:
    """Las que eligen la mejor época. Sin fotos propias (piloto) se usa pan público apartado."""
    propias = [r for r in records if r.split == "val"]
    return propias or [r for r in records if r.split == "val_externo"]
