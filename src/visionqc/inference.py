"""Modelo ONNX y regla de decisión. Solo usa numpy, Pillow y ONNX Runtime (nada de torch)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from visionqc.preprocess import preprocess

REVISAR = "revisar"
OK = "ok"
SIN_MODELO = "sin_modelo"


@dataclass(frozen=True)
class Umbrales:
    """Dejar pasar moho es el error caro, por eso pedir "ok" exige más seguridad que pedir "moho"."""

    defecto: float = 0.50  # desde aquí se marca como defecto
    ok: float = 0.85  # desde aquí se acepta como ok; entre ambos lo mira una persona


def decidir(probabilidades: dict[str, float], umbrales: Umbrales) -> str:
    """Devuelve la clase de defecto, "ok" o "revisar". Sin probabilidades no hay veredicto: "sin_modelo"."""
    if not probabilidades:
        return SIN_MODELO
    defectos = {k: p for k, p in probabilidades.items() if k != OK}
    peor = max(defectos, key=defectos.get)
    if sum(defectos.values()) >= umbrales.defecto:
        return peor
    return OK if probabilidades[OK] >= umbrales.ok else REVISAR


def softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


class Clasificador:
    """Carga model.onnx, labels.json y metrics.json, tal como los deja `visionqc entrenar`."""

    def __init__(self, carpeta: Path):
        import onnxruntime as ort

        meta = json.loads((carpeta / "labels.json").read_text(encoding="utf-8"))
        self.labels: list[str] = meta["labels"]
        self.size: int = meta["image_size"]
        self.session = ort.InferenceSession(str(carpeta / "model.onnx"), providers=["CPUExecutionProvider"])
        self.ficha = self._ficha(meta, carpeta / "metrics.json")

    def probabilidades(self, imagen: Image.Image) -> dict[str, float]:
        lote = preprocess(imagen, self.size)[None]
        logits = self.session.run(None, {"image": lote})[0][0]
        return {k: float(p) for k, p in zip(self.labels, softmax(logits), strict=True)}

    def _ficha(self, meta: dict, metrics: Path) -> dict:
        """Con qué se midió el modelo. La pantalla lo muestra para no prometer de más."""
        m = json.loads(metrics.read_text(encoding="utf-8")) if metrics.exists() else {}
        origen = "paneton" if m.get("test") else "pan_publico" if m.get("test_externo") else "sin_medir"
        test = m.get("test") or m.get("test_externo") or {}
        moho = test.get("per_class", {}).get("moho", {})
        return {
            "arquitectura": meta.get("arch", ""),
            "clases": self.labels,
            "medido_con": origen,
            "fotos_de_prueba": int(np.sum(test["confusion_matrix"])) if test else 0,
            "recall_moho": moho.get("recall"),
            "precision_moho": moho.get("precision"),
        }


class SinModelo:
    """Para probar cámara y dashboard antes de entrenar: guarda la foto y no opina sobre ella."""

    ficha = {
        "arquitectura": "",
        "clases": [],
        "medido_con": SIN_MODELO,
        "fotos_de_prueba": 0,
        "recall_moho": None,
        "precision_moho": None,
    }

    def probabilidades(self, imagen: Image.Image) -> dict[str, float]:
        return {}
