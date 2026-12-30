import json
import sys
import types
from pathlib import Path

import pytest
from conftest import make_image
from PIL import Image

from visionqc.cli import main
from visionqc.roboflow import ExternalDataset, adapt_yolo, download, load_config

PRIORITY = ["moho", "deforme", "ok"]


def yolo_export(root):
    root.mkdir(parents=True)
    (root / "data.yaml").write_text("names: ['bread', 'mold_bread', 'plate']\nnc: 3\n")
    make_image(root / "train/images/a.jpg", size=(200, 100))
    (root / "train/labels").mkdir(parents=True)
    (root / "train/labels/a.txt").write_text(
        "0 0.7 0.5 0.4 0.8\n"  # caja de pan sano, aparte del moho
        "1 0.1 0.1 0.4 0.1 0.4 0.6 0.1 0.6\n"  # polígono de moho
        "2 0.8 0.5 0.1 0.1\n"  # clase sin mapear
    )
    make_image(root / "valid/images/b.jpg", size=(200, 100))
    (root / "valid/labels").mkdir(parents=True)
    (root / "valid/labels/b.txt").write_text("1 0.5 0.5 0.01 0.01\n")  # caja diminuta


def ds(mode):
    return ExternalDataset(
        name="roboflow-test", workspace="w", project="p", version=1, license="CC BY 4.0",
        class_map={"bread": "ok", "mold_bread": "moho"}, mode=mode,
    )


def test_crop_mode(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    yolo_export(raw)

    result = adapt_yolo(raw, out, ds("crop"), PRIORITY)

    assert dict(result.counts) == {"ok": 1, "moho": 1}
    assert dict(result.unmapped) == {"plate": 1}
    assert result.skipped_small == 1
    with Image.open(out / "moho/a_1.jpg") as im:
        assert im.size == (72, 60)  # caja 60x50 px + 10 % de margen por lado
    assert json.loads((out / "source.json").read_text())["license"] == "CC BY 4.0"


def test_full_mode_uses_defect_priority(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    yolo_export(raw)

    result = adapt_yolo(raw, out, ds("full"), PRIORITY)

    assert dict(result.counts) == {"moho": 2}
    assert (out / "moho/a.jpg").exists() and not (out / "ok").exists()


def test_healthy_box_around_mold_is_not_ok(tmp_path):
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    (raw / "data.yaml").write_text("names: ['bread', 'mold_bread']\n")
    make_image(raw / "train/images/c.jpg", size=(400, 200))
    (raw / "train/labels").mkdir(parents=True)
    (raw / "train/labels/c.txt").write_text(
        "0 0.25 0.5 0.4 0.8\n"  # pan entero etiquetado como sano...
        "1 0.25 0.5 0.1 0.2\n"  # ...con una mancha de moho adentro
        "0 0.75 0.5 0.4 0.8\n"  # otro pan, este sí sano
    )

    adapt_yolo(raw, out, ds("crop"), PRIORITY)

    assert sorted(p.name for p in (out / "moho").iterdir()) == ["c_0.jpg", "c_1.jpg"]
    assert [p.name for p in (out / "ok").iterdir()] == ["c_2.jpg"]


def test_shipped_class_map_matches_dataset_pages():
    """Nombres publicados en la página de cada dataset (22-12-2026)."""
    publicados = {
        "roboflow-mold_bread": {"bread": "ok", "mold_bread": "moho"},
        "roboflow-mold-bread-b03lw": {"Normal_bread": "ok", "Mold_bread": "moho"},
    }
    config = load_config(Path(__file__).parent.parent / "configs/external_datasets.yaml")
    assert {d.name: d.class_map for d in config} == publicados


@pytest.mark.parametrize(("clases", "codigo"), [("['BREAD', 'Mold_Bread']", 0), ("['bread', 'fungus']", 1)])
def test_externos_fails_when_a_class_gets_no_images(tmp_path, monkeypatch, clases, codigo):
    monkeypatch.chdir(tmp_path)
    raw = tmp_path / "data/external/_descargas/roboflow-x"
    raw.mkdir(parents=True)
    (raw / "data.yaml").write_text(f"names: {clases}\n")
    make_image(raw / "train/images/a.jpg", size=(400, 200))
    (raw / "train/labels").mkdir()
    (raw / "train/labels/a.txt").write_text("0 0.25 0.5 0.4 0.8\n1 0.75 0.5 0.4 0.8\n")
    (tmp_path / "t.yaml").write_text("data_root: data\nlabels: [ok, moho]\ndefect_labels: [moho]\n")
    (tmp_path / "d.yaml").write_text(
        "datasets: [{name: roboflow-x, workspace: w, project: p, version: 1, license: x,"
        " class_map: {bread: ok, mold_bread: moho}}]\n"
    )
    args = ["--config", "t.yaml", "externos", "--datasets", "d.yaml", "--solo-adaptar"]
    assert main(args) == codigo


class RoboflowFalso:
    """Imita a la librería: si la carpeta existe y overwrite es False, vuelve sin descargar."""

    descargas = 0

    def __init__(self, api_key):
        pass

    def workspace(self, _):
        return self

    project = version = workspace

    def download(self, formato, location, overwrite):
        if Path(location).exists() and not overwrite:
            return
        type(self).descargas += 1
        Path(location).mkdir(exist_ok=True)
        (Path(location) / "data.yaml").write_text("names: [bread]\n")


@pytest.mark.parametrize("previa", [False, True])
def test_download_really_downloads_once(tmp_path, monkeypatch, previa):
    monkeypatch.setitem(sys.modules, "roboflow", types.SimpleNamespace(Roboflow=RoboflowFalso))
    monkeypatch.setenv("ROBOFLOW_API_KEY", "x")
    RoboflowFalso.descargas = 0
    dest = tmp_path / "external" / "fuente"
    if previa:  # quedó vacía de un intento anterior
        dest.mkdir(parents=True)
    assert (download(ds("crop"), dest) / "data.yaml").exists()
    download(ds("crop"), dest)
    assert RoboflowFalso.descargas == 1
