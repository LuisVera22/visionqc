"""Dónde se guardan las inspecciones: DynamoDB + S3 en AWS, o en memoria para probar en la PC."""

from __future__ import annotations

import base64
from decimal import Decimal

PK = "INSPECCION"  # una sola partición: de sobra para un piloto, y permite listar por fecha
INDICE_LOTE = "por_lote"


class AlmacenMemoria:
    def __init__(self):
        self._items: dict[str, dict] = {}
        self._fotos: dict[str, bytes] = {}

    def guardar(self, item: dict, foto: bytes) -> None:
        self._fotos[item["id"]] = foto
        self._items[item["id"]] = dict(item)

    def listar(self, lote: str | None, limite: int) -> list[dict]:
        items = [i for i in self._items.values() if lote in (None, i["lote"])]
        return [dict(i) for i in sorted(items, key=lambda i: i["id"], reverse=True)[:limite]]

    def revisar(self, id_: str, etiqueta: str) -> dict | None:
        if id_ not in self._items:
            return None
        self._items[id_]["revision"] = etiqueta
        return dict(self._items[id_])

    def url_foto(self, id_: str) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(self._fotos[id_]).decode()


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

    def listar(self, lote: str | None, limite: int) -> list[dict]:
        from boto3.dynamodb.conditions import Key

        consulta = {"KeyConditionExpression": Key("pk").eq(PK), "ScanIndexForward": False}
        if lote is not None:
            consulta |= {"IndexName": INDICE_LOTE, "KeyConditionExpression": Key("lote").eq(lote)}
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
