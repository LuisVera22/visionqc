"""Dónde se guardan las inspecciones: DynamoDB + S3 en AWS, o una carpeta (o la memoria) en la PC."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from decimal import Decimal
from pathlib import Path

PK = "INSPECCION"  # una sola partición: de sobra para un piloto, y permite listar por fecha
PK_CAMARA = "CAMARA"
INDICE_LOTE = "por_lote"


class AlmacenLocal:
    """Para la PC. Con carpeta, el historial y las fotos siguen ahí al volver a abrir."""

    def __init__(self, carpeta: Path | None = None):
        self._carpeta = carpeta
        self._items: dict[str, dict] = {}
        self._fotos: dict[str, bytes] = {}
        self._camaras: dict[str, str] = {}
        self._secreto = secrets.token_bytes(16)
        if carpeta:
            carpeta.mkdir(parents=True, exist_ok=True)
            for f in carpeta.glob("*.json"):
                self._items[f.stem] = json.loads(f.read_text(encoding="utf-8"))

    def _escribir(self, item: dict) -> None:
        self._items[item["id"]] = item
        if self._carpeta:
            (self._carpeta / f"{item['id']}.json").write_text(
                json.dumps(item, ensure_ascii=False), encoding="utf-8"
            )

    def guardar(self, item: dict, foto: bytes) -> None:
        if self._carpeta:
            (self._carpeta / f"{item['id']}.jpg").write_bytes(foto)
        else:
            self._fotos[item["id"]] = foto
        self._escribir(dict(item))

    def listar(self, lote: str | None, limite: int, desde: str = "") -> list[dict]:
        items = [i for i in self._items.values() if lote in (None, i["lote"]) and i["id"] >= desde]
        return [dict(i) for i in sorted(items, key=lambda i: i["id"], reverse=True)[:limite]]

    def revisar(self, id_: str, etiqueta: str) -> dict | None:
        if id_ not in self._items:
            return None
        self._escribir({**self._items[id_], "revision": etiqueta})
        return dict(self._items[id_])

    def latido(self, camara: str, fecha: str) -> None:
        self._camaras[camara] = fecha

    def camaras(self) -> dict[str, str]:
        return dict(self._camaras)

    # Una etiqueta <img> no puede enviar la clave: la dirección lleva una firma, como las de S3
    def _firma(self, id_: str) -> str:
        return hmac.new(self._secreto, id_.encode(), hashlib.sha256).hexdigest()[:32]

    def url_foto(self, id_: str) -> str:
        return f"fotos/{id_}?firma={self._firma(id_)}"

    def foto(self, id_: str, firma: str) -> bytes | None:
        if id_ not in self._items or not hmac.compare_digest(firma.encode(), self._firma(id_).encode()):
            return None
        return (self._carpeta / f"{id_}.jpg").read_bytes() if self._carpeta else self._fotos[id_]


class AlmacenAWS:
    def __init__(self, tabla: str, bucket: str, region: str):
        import boto3
        from botocore.config import Config

        self._tabla = boto3.resource("dynamodb", region_name=region).Table(tabla)
        self._s3 = boto3.client(
            "s3",
            region_name=region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )
        self._bucket = bucket

    @staticmethod
    def _clave(id_: str) -> str:
        return f"inspecciones/{id_[:8]}/{id_}.jpg"

    def guardar(self, item: dict, foto: bytes) -> None:
        # Primero la foto: si algo falla a la mitad, no queda un registro sin imagen
        self._s3.put_object(
            Bucket=self._bucket, Key=self._clave(item["id"]), Body=foto, ContentType="image/jpeg"
        )
        self._tabla.put_item(Item={"pk": PK, **_a_dynamo(item)})

    def listar(self, lote: str | None, limite: int, desde: str = "") -> list[dict]:
        """`desde` es el comienzo de un id: los ids empiezan con la fecha, así que ordenan por tiempo."""
        from boto3.dynamodb.conditions import Key

        llave = Key("pk").eq(PK) if lote is None else Key("lote").eq(lote)
        if desde:
            llave &= Key("id").gte(desde)
        consulta = {"KeyConditionExpression": llave, "ScanIndexForward": False}
        if lote is not None:
            consulta["IndexName"] = INDICE_LOTE
        items: list[dict] = []
        while len(items) < limite:  # cada página trae 1 MB como máximo
            pagina = self._tabla.query(Limit=limite - len(items), **consulta)
            items += pagina["Items"]
            if "LastEvaluatedKey" not in pagina:
                break
            consulta["ExclusiveStartKey"] = pagina["LastEvaluatedKey"]
        return [_de_dynamo(i) for i in items]

    def revisar(self, id_: str, etiqueta: str) -> dict | None:
        try:
            r = self._tabla.update_item(
                Key={"pk": PK, "id": id_},
                UpdateExpression="SET revision = :r",
                ConditionExpression="attribute_exists(id)",
                ExpressionAttributeValues={":r": etiqueta},
                ReturnValues="ALL_NEW",
            )
        except self._tabla.meta.client.exceptions.ConditionalCheckFailedException:
            return None
        return _de_dynamo(r["Attributes"])

    def latido(self, camara: str, fecha: str) -> None:
        self._tabla.put_item(Item={"pk": PK_CAMARA, "id": camara, "visto": fecha})

    def camaras(self) -> dict[str, str]:
        from boto3.dynamodb.conditions import Key

        r = self._tabla.query(KeyConditionExpression=Key("pk").eq(PK_CAMARA), Limit=20)
        return {i["id"]: i["visto"] for i in r["Items"]}

    def url_foto(self, id_: str) -> str:
        return self._s3.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": self._clave(id_)}, ExpiresIn=3600
        )


def _a_dynamo(v):
    """DynamoDB no acepta float: se guardan como Decimal."""
    if isinstance(v, dict):
        return {k: _a_dynamo(x) for k, x in v.items()}
    return Decimal(str(v)) if isinstance(v, float) else v


def _de_dynamo(v):
    if isinstance(v, dict):
        return {k: _de_dynamo(x) for k, x in v.items() if k != "pk"}
    return float(v) if isinstance(v, Decimal) else v
