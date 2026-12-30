"""Lo que no se ve hasta abrir la página: íconos que no existen, ids sin elemento y el crédito del diseño."""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "api" / "static"
PARTES = {p.name: p.read_text(encoding="utf-8") for p in STATIC.iterdir()}


def armar(nombre: str) -> str:
    html = PARTES[nombre]
    while faltan := re.findall(r"\{\{([\w.]+)\}\}", html):
        for parte in faltan:
            html = html.replace(f"{{{{{parte}}}}}", PARTES[parte])
    return html


@pytest.mark.parametrize("nombre", ["index.html", "camara.html", "dashboard.html"])
def test_page_is_complete(nombre):
    html = armar(nombre)
    ids = re.findall(r'\bid="([\w-]+)"', html)
    assert len(ids) == len(set(ids))
    assert set(re.findall(r'\$\("([\w-]+)"\)', html)) <= set(ids)
    assert set(re.findall(r'href="#(i-[\w-]+)"', html)) <= set(ids)
    assert "https://snowui.byewind.com" in html.split("</style>")[-1]  # la licencia del kit pide el crédito
    # No carga nada de otros sitios: la política de seguridad lo bloquearía
    assert not re.search(r'(?:src|@import)\s*=?\s*["\']?https?://', html)


def test_icons_used_from_js_exist():
    dibujados = set(re.findall(r'<symbol id="i-([\w-]+)"', PARTES["iconos.html"]))
    usados = {"ok", "alerta", "ojo", "nada", "campana", "camara", "subir"}
    assert usados <= dibujados
