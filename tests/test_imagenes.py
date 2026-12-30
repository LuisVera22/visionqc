import csv
import json
import zipfile

import pytest
import yaml
from conftest import make_image

from visionqc.catalog import read_catalog
from visionqc.cli import main
from visionqc.imagenes import usos
from visionqc.split import de_etapa


@pytest.fixture
def proyecto(tmp_path, monkeypatch):
    """Dos fuentes públicas ya adaptadas, un catálogo y un tope de 8 imágenes por clase."""
    monkeypatch.chdir(tmp_path)
    for fuente in ("roboflow-a", "roboflow-b"):
        for clase, n in (("ok", 12), ("moho", 30)):
            for i in range(n):
                foto = tmp_path / f"data/external/{fuente}/{clase}/f{i}_jpg.rf.x_0.jpg"
                make_image(foto, color=(i, 90, 90))
        meta = {"name": fuente, "license": "CC BY 4.0"}
        (tmp_path / f"data/external/{fuente}/source.json").write_text(json.dumps(meta))
    cfg = {
        "labels": ["ok", "moho"], "defect_labels": ["moho"],
        "data_root": "data", "catalog": "data/catalog.csv",
        "split": {"val_frac": 0.15, "test_frac": 0.15, "seed": 42, "holdout_externo": 0.15},
        "stages": [{"name": "externo", "sources": ["roboflow-*"], "max_por_clase": 8}],
    }
    (tmp_path / "cfg.yaml").write_text(yaml.safe_dump(cfg))
    fuentes = [
        {"name": n, "workspace": f"autor-{n}", "project": n, "version": 1, "license": "CC BY 4.0",
         "class_map": {}, "url": f"https://ejemplo.pe/{n}"}
        for n in ("roboflow-a", "roboflow-b")
    ]
    (tmp_path / "fuentes.yaml").write_text(yaml.safe_dump({"datasets": fuentes}))
    assert main(["--config", "cfg.yaml", "catalogo"]) == 0
    return tmp_path, cfg


def guardar(*extra):
    return main(["--config", "cfg.yaml", "guardar", "--datasets", "fuentes.yaml", *extra])


def test_cada_zip_tiene_lo_que_se_uso(proyecto):
    base, cfg = proyecto
    assert guardar() == 0

    records = read_catalog(base / "data/catalog.csv")
    aprendio = {r.image_path for r in de_etapa(records, cfg["stages"][0], 42)}
    assert len(aprendio) == 16  # el tope por clase

    def fotos(uso):
        with zipfile.ZipFile(base / f"imagenes/{uso}.zip") as z:
            assert "autor-roboflow-a" in z.read("LEEME.txt").decode()  # el crédito viaja con las fotos
            return {n for n in z.namelist() if n.endswith(".jpg")}

    assert fotos("entrenamiento") == aprendio
    assert fotos("validacion") == {r.image_path for r in records if r.split == "val_externo"}
    assert fotos("prueba") == {r.image_path for r in records if r.split == "test_externo"}

    filas = list(csv.DictReader((base / "imagenes/imagenes.csv").open(encoding="utf-8")))
    assert {f["archivo"]: f["uso"] for f in filas} == usos(records, cfg)
    assert all(bool(f["sha256"]) == (f["uso"] != "sin_usar") for f in filas)
    resumen = json.loads((base / "imagenes/resumen.json").read_text())
    assert resumen["total"] + resumen["sin_usar"] == len(records) and resumen["faltan"] == []


def test_avisa_si_ya_no_estan_todas(proyecto, capsys):
    base, cfg = proyecto
    viejo = base / "corrida.csv"
    viejo.write_bytes((base / "data/catalog.csv").read_bytes())
    perdida = de_etapa(read_catalog(viejo), cfg["stages"][0], 42)[0].image_path
    (base / "data" / perdida).unlink()
    assert main(["--config", "cfg.yaml", "catalogo"]) == 0

    assert guardar("--catalogo", "corrida.csv") == 0

    assert "faltan 1" in capsys.readouterr().out
    resumen = json.loads((base / "imagenes/resumen.json").read_text())
    assert resumen["faltan"] == [perdida]
    assert resumen["catalogo"]["antes"] == 84 and resumen["catalogo"]["coinciden"] < 84


def test_el_zip_reconstruye_los_datos(proyecto):
    base, _ = proyecto
    assert guardar() == 0
    for uso in ("entrenamiento", "validacion", "prueba"):
        with zipfile.ZipFile(base / f"imagenes/{uso}.zip") as z:
            z.extractall(base / "otra/data")
    for r in read_catalog(base / "data/catalog.csv"):
        copia = base / "otra/data" / r.image_path
        assert not copia.exists() or copia.read_bytes() == (base / "data" / r.image_path).read_bytes()
    assert (base / "otra/data/external/roboflow-a/source.json").exists()
