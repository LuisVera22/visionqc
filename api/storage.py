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


class Desactualizado(Exception):
    """Otro dispositivo cambió la inspección después de que este la leyó."""


class AlmacenLocal:
    """Para la PC. Con carpeta, el historial y las fotos siguen ahí al volver a abrir."""

    def __init__(self, carpeta: Path | None = None):
        self._carpeta = carpeta
        self._items: dict[str, dict] = {}
        self._fotos: dict[str, bytes] = {}
        self._camaras: dict[str, dict] = {}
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

    def guardar(self, item: dict, foto: bytes) -> bool:
        """False si esa inspección ya estaba: una foto reenviada no se guarda dos veces."""
        if item["id"] in self._items:
            return False
        if self._carpeta:
            (self._carpeta / f"{item['id']}.jpg").write_bytes(foto)
        else:
            self._fotos[item["id"]] = foto
        self._escribir(dict(item))
        return True

    def obtener(self, id_: str) -> dict | None:
        return dict(self._items[id_]) if id_ in self._items else None

    def listar(self, lote: str | None, limite: int, desde: str = "") -> list[dict]:
        items = [i for i in self._items.values() if lote in (None, i["lote"]) and i["id"] >= desde]
        return [dict(i) for i in sorted(items, key=lambda i: i["id"], reverse=True)[:limite]]

    def anotar(self, id_: str, accion: dict, revision: str | None, version: int | None) -> dict | None:
        if id_ not in self._items:
            return None
        acciones = self._items[id_].get("acciones", [])
        if version is not None and version != len(acciones):
            raise Desactualizado
        nuevo = {**self._items[id_], "acciones": [*acciones, accion]}
        if revision:
            nuevo["revision"] = revision
        self._escribir(nuevo)
        return dict(nuevo)

    def latido(self, camara: str, fecha: str, pendientes: int) -> None:
        self._camaras[camara] = {"nombre": camara, "visto": fecha, "pendientes": pendientes}

    def camaras(self) -> list[dict]:
        return [dict(self._camaras[n]) for n in sorted(self._camaras)]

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

    def guardar(self, item: dict, foto: bytes) -> bool:
        """False si esa inspección ya estaba: una foto reenviada no se guarda dos veces."""
        # Primero la foto: si algo falla a la mitad, no queda un registro sin imagen
        self._s3.put_object(
            Bucket=self._bucket, Key=self._clave(item["id"]), Body=foto, ContentType="image/jpeg"
        )
        try:
            self._tabla.put_item(
                Item={"pk": PK, **_a_dynamo(item)}, ConditionExpression="attribute_not_exists(id)"
            )
        except self._tabla.meta.client.exceptions.ConditionalCheckFailedException:
            return False
        return True

    def obtener(self, id_: str) -> dict | None:
        from boto3.dynamodb.conditions import Key

        r = self._tabla.query(
            KeyConditionExpression=Key("pk").eq(PK) & Key("id").eq(id_), ConsistentRead=True
        )
        return _de_dynamo(r["Items"][0]) if r["Items"] else None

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

    def anotar(self, id_: str, accion: dict, revision: str | None, version: int | None) -> dict | None:
        """Agrega al historial de la inspección. Con `version`, solo si nadie agregó nada mientras tanto."""
        cambio = "SET acciones = list_append(if_not_exists(acciones, :vacia), :a)"
        condicion = "attribute_exists(id)"
        valores = {":vacia": [], ":a": [accion]}
        if revision:
            cambio += ", revision = :r"
            valores[":r"] = revision
        if version == 0:
            condicion += " AND attribute_not_exists(acciones)"
        elif version is not None:
            condicion += " AND size(acciones) = :v"
            valores[":v"] = version
        try:
            r = self._tabla.update_item(
                Key={"pk": PK, "id": id_},
                UpdateExpression=cambio,
                ConditionExpression=condicion,
                ExpressionAttributeValues=valores,
                ReturnValues="ALL_NEW",
            )
        except self._tabla.meta.client.exceptions.ConditionalCheckFailedException:
            if self.obtener(id_) is None:
                return None
            raise Desactualizado from None
        return _de_dynamo(r["Attributes"])

    def latido(self, camara: str, fecha: str, pendientes: int) -> None:
        self._tabla.put_item(
            Item={"pk": PK_CAMARA, "id": camara, "visto": fecha, "pendientes": pendientes}
        )

    def camaras(self) -> list[dict]:
        from boto3.dynamodb.conditions import Key

        r = self._tabla.query(KeyConditionExpression=Key("pk").eq(PK_CAMARA), Limit=20)
        return [
            {"nombre": i["id"], "visto": i["visto"], "pendientes": int(i.get("pendientes", 0))}
            for i in r["Items"]
        ]

    def url_foto(self, id_: str) -> str:
        return self._s3.generate_presigned_url(
            "get_object", Params={"Bucket": self._bucket, "Key": self._clave(id_)}, ExpiresIn=3600
        )


def _a_dynamo(v):
    """DynamoDB no acepta float: se guardan como Decimal."""
    if isinstance(v, dict):
        return {k: _a_dynamo(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_a_dynamo(x) for x in v]
    return Decimal(str(v)) if isinstance(v, float) else v


def _de_dynamo(v):
    if isinstance(v, dict):
        return {k: _de_dynamo(x) for k, x in v.items() if k != "pk"}
    if isinstance(v, list):
        return [_de_dynamo(x) for x in v]
    return float(v) if isinstance(v, Decimal) else v
