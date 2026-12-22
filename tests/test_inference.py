import pytest
from onnx_minimo import escribir
from PIL import Image

from visionqc.cli import main
from visionqc.inference import Clasificador, Umbrales, decidir

EXTERNO = {
    "test_externo": {
        "per_class": {"moho": {"recall": 0.9, "precision": 0.8}},
        "confusion_matrix": [[8, 2], [1, 9]],
    }
}


@pytest.mark.parametrize(
    ("probabilidades", "esperado"),
    [
        ({"ok": 0.90, "moho": 0.10}, "ok"),
        ({"ok": 0.80, "moho": 0.20}, "revisar"),  # ganaría ok, pero no con seguridad suficiente
        ({"ok": 0.50, "moho": 0.50}, "moho"),
        ({"ok": 0.40, "moho": 0.35, "deforme": 0.25}, "moho"),  # los defectos suman
        ({"ok": 0.10, "moho": 0.20, "deforme": 0.70}, "deforme"),
    ],
)
def test_decision_rule(probabilidades, esperado):
    assert decidir(probabilidades, Umbrales()) == esperado


def test_classifier_runs_onnx_and_reports_what_it_was_measured_with(tmp_path):
    clf = Clasificador(escribir(tmp_path / "m", EXTERNO))
    assert clf.probabilidades(Image.new("RGB", (80, 60), (200, 120, 60)))["ok"] > 0.9
    assert clf.probabilidades(Image.new("RGB", (80, 60), (90, 160, 90)))["moho"] > 0.9
    assert clf.ficha["medido_con"] == "pan_publico"
    assert (clf.ficha["fotos_de_prueba"], clf.ficha["recall_moho"]) == (20, 0.9)


def test_publish_refuses_unmeasured_or_useless_model(tmp_path, capsys):
    destino = tmp_path / "pesos"
    args = ["--config", "x", "publicar", "--destino", str(destino), "--corrida"]
    assert main([*args, str(escribir(tmp_path / "sin", {"history": []}))]) == 1
    todo_ok = {"test_externo": {"per_class": {"moho": {"recall": 0.0, "precision": 0.0}},
                                "confusion_matrix": [[9, 0], [9, 0]]}}
    assert main([*args, str(escribir(tmp_path / "malo", todo_ok))]) == 1
    assert not destino.exists()
    assert main([*args, str(escribir(tmp_path / "con", EXTERNO))]) == 0
    assert sorted(p.name for p in destino.iterdir()) == ["labels.json", "metrics.json", "model.onnx"]
    assert "pan_publico" in capsys.readouterr().out
