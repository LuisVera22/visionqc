"""Escribe un .onnx diminuto sin depender del paquete `onnx`, para probar la API de punta a punta.

NO detecta moho: solo compara el promedio de verde contra el de rojo. Sirve para que las pruebas
pasen por ONNX Runtime de verdad y se sepa de antemano qué debe responder.
"""

import json
import struct
from pathlib import Path


def _varint(n: int) -> bytes:
    out = b""
    while n > 0x7F:
        out, n = out + bytes([n & 0x7F | 0x80]), n >> 7
    return out + bytes([n])


def _campo(num: int, valor) -> bytes:
    if isinstance(valor, int):
        return _varint(num << 3) + _varint(valor)
    datos = valor.encode() if isinstance(valor, str) else valor
    return _varint(num << 3 | 2) + _varint(len(datos)) + datos


def _nodo(op: str, entradas: list[str], salida: str) -> bytes:
    return b"".join(_campo(1, e) for e in entradas) + _campo(2, salida) + _campo(4, op)


def _tensor(nombre: str, dims: list[int], valores: list[float]) -> bytes:
    crudo = struct.pack(f"<{len(valores)}f", *valores)
    return b"".join(_campo(1, d) for d in dims) + _campo(2, 1) + _campo(8, nombre) + _campo(9, crudo)


def _valor(nombre: str, dims: list) -> bytes:
    forma = b"".join(_campo(1, _campo(1 if isinstance(d, int) else 2, d)) for d in dims)
    return _campo(1, nombre) + _campo(2, _campo(1, _campo(1, 1) + _campo(2, forma)))


def escribir(carpeta: Path, metrics: dict | None = None, size: int = 32) -> Path:
    """logits = [rojo, verde] * 4 (canales normalizados): rojizo -> ok, verdoso -> moho."""
    grafo = (
        _campo(1, _nodo("GlobalAveragePool", ["image"], "prom"))
        + _campo(1, _nodo("Flatten", ["prom"], "plano"))
        + _campo(1, _nodo("MatMul", ["plano", "W"], "logits"))
        + _campo(2, "prueba")
        + _campo(5, _tensor("W", [3, 2], [4, 0, 0, 4, 0, 0]))
        + _campo(11, _valor("image", ["batch", 3, size, size]))
        + _campo(12, _valor("logits", ["batch", 2]))
    )
    carpeta.mkdir(parents=True, exist_ok=True)
    (carpeta / "model.onnx").write_bytes(_campo(1, 8) + _campo(7, grafo) + _campo(8, _campo(2, 17)))
    meta = {"labels": ["ok", "moho"], "arch": "prueba", "image_size": size}
    (carpeta / "labels.json").write_text(json.dumps(meta))
    if metrics is not None:
        (carpeta / "metrics.json").write_text(json.dumps(metrics))
    return carpeta
