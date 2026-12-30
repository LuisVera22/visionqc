"""Indicadores del dashboard. Todo sale de las inspecciones guardadas: aquí no hay ninguna cifra fija."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from visionqc.inference import REVISAR, SIN_MODELO

MOHO_SEGURO = 0.85  # desde aquí la alerta es crítica; por debajo es preventiva
NIVELES = ("bajo", "medio", "alto")
SIN_VEREDICTO = (REVISAR, SIN_MODELO)


def estado(item: dict) -> str:
    """Lo que dijo una persona manda sobre lo que dijo el modelo."""
    return item.get("revision") or item["resultado"]


def riesgo(item: dict) -> str | None:
    """bajo, medio o alto. None cuando nadie, ni el modelo ni una persona, ha dado un veredicto."""
    e = estado(item)
    if e == SIN_MODELO:
        return None
    if e == "ok":
        return "bajo"
    if e == "moho":
        seguro = "revision" in item or item["probabilidades"].get("moho", 0) >= MOHO_SEGURO
        return "alto" if seguro else "medio"
    return "medio"  # deforme o revisar


def es_alerta(item: dict) -> bool:
    """El modelo marcó un defecto o dudó, o una persona encontró un defecto."""
    return item["resultado"] not in ("ok", SIN_MODELO) or item.get("revision") not in (None, "ok")


def indicadores(items: list[dict], por: str, minutos_utc: int) -> dict:
    niveles = [NIVELES.index(r) for r in map(riesgo, items) if r]
    juzgados = [i for i in items if i.get("revision") and i["resultado"] not in SIN_VEREDICTO]
    alertas = [i for i in items if es_alerta(i)]
    analizados = [i["ms"] for i in items if i["resultado"] != SIN_MODELO]  # sin modelo no hay qué medir
    formato = "%Y-%m-%dT%H" if por == "hora" else "%Y-%m-%d"
    zona = timedelta(minutes=minutos_utc)
    serie = Counter((datetime.fromisoformat(i["fecha"]) + zona).strftime(formato) for i in items)
    return {
        "total": len(items),
        "por_estado": dict(Counter(map(estado, items))),
        "alertas": len(alertas),
        "alertas_activas": sum("revision" not in i for i in alertas),
        "riesgo_promedio": NIVELES[int(sum(niveles) / len(niveles) + 0.5)] if niveles else None,
        "con_veredicto": len(niveles),
        "ms_promedio": round(sum(analizados) / len(analizados)) if analizados else None,
        "confirmados": len(juzgados),
        "aciertos": sum(i["revision"] == i["resultado"] for i in juzgados),
        "serie": dict(sorted(serie.items())),
    }
