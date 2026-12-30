"""Avisos al dashboard por WebSocket (API Gateway). Solo dicen qué cambió: los datos se piden a la API.

Si algo de esto falla, la inspección ya está guardada y el dashboard sigue consultando cada pocos segundos.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time

log = logging.getLogger("visionqc")

TICKET_S = 30  # sirve una sola vez y por poco tiempo: la clave de acceso nunca va en la dirección
CONEXION_S = 2 * 3600 + 600  # API Gateway corta a las 2 horas; el margen es para limpiar lo que quede
MAX_CONEXIONES = 50


def _huella(ticket: str) -> str:
    return hashlib.sha256(ticket.encode()).hexdigest()


class SinAvisos:
    """En la PC, o si no hay WebSocket configurado: el dashboard consulta por su cuenta."""

    url = None

    def crear_ticket(self) -> str | None:
        return None

    def avisar(self, tipo: str, id_: str) -> None:
        pass


class Avisos:
    def __init__(self, url: str, tabla: str, region: str, cliente=None):
        import boto3
        from botocore.config import Config

        self.url = url
        self._tabla = boto3.resource("dynamodb", region_name=region).Table(tabla)
        # Con prisa: un aviso lento no debe demorar la respuesta al celular
        prisa = Config(connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 1})
        self._cliente = cliente or boto3.client(
            "apigatewaymanagementapi",
            region_name=region,
            endpoint_url=url.replace("wss://", "https://", 1),
            config=prisa,
        )

    def crear_ticket(self) -> str:
        ticket = secrets.token_urlsafe(32)
        vence = int(time.time()) + TICKET_S
        self._tabla.put_item(Item={"pk": "TICKET", "id": _huella(ticket), "vence": vence})
        return ticket

    def _gastar(self, ticket: str) -> bool:
        """Borrar y comprobar en un solo paso: dos conexiones no pueden usar el mismo ticket."""
        if not ticket:
            return False
        viejo = self._tabla.delete_item(
            Key={"pk": "TICKET", "id": _huella(ticket)}, ReturnValues="ALL_OLD"
        ).get("Attributes")
        return bool(viejo) and int(viejo["vence"]) >= time.time()

    def avisar(self, tipo: str, id_: str) -> None:
        """Se llama después de guardar. Nunca lanza un error."""
        from boto3.dynamodb.conditions import Key

        try:
            vivas = self._tabla.query(
                KeyConditionExpression=Key("pk").eq("CONEXION"), Limit=MAX_CONEXIONES
            )["Items"]
            for c in vivas:
                self._enviar(c["id"], {"tipo": tipo, "id": id_})
        except Exception as exc:
            log.warning("no se pudo avisar de %s: %s", id_, type(exc).__name__)

    def _enviar(self, conexion: str, mensaje: dict) -> None:
        try:
            self._cliente.post_to_connection(ConnectionId=conexion, Data=json.dumps(mensaje).encode())
        except self._cliente.exceptions.GoneException:
            self._olvidar(conexion)
        except Exception as exc:
            log.warning("aviso no entregado: %s", type(exc).__name__)

    def _olvidar(self, conexion: str) -> None:
        self._tabla.delete_item(Key={"pk": "CONEXION", "id": conexion})

    def atender(self, evento: dict) -> dict:
        """Eventos $connect, $disconnect y mensajes. No se registra el evento: lleva el ticket."""
        contexto = evento["requestContext"]
        conexion, tipo = contexto["connectionId"], contexto["eventType"]
        if tipo == "CONNECT":
            if not self._gastar((evento.get("queryStringParameters") or {}).get("ticket", "")):
                return {"statusCode": 401}
            vence = int(time.time()) + CONEXION_S
            self._tabla.put_item(Item={"pk": "CONEXION", "id": conexion, "vence": vence})
        elif tipo == "DISCONNECT":
            self._olvidar(conexion)
        else:  # el único mensaje que envía la página es para saber si la conexión sigue viva
            self._enviar(conexion, {"tipo": "pong"})
        return {"statusCode": 200}
