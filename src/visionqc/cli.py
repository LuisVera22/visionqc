"""Línea de comandos: `visionqc externos | catalogo | guardar | entrenar | probar | publicar | estacion`."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import yaml
from PIL import Image, ImageOps

from visionqc import catalog as cat
from visionqc import roboflow as rf
from visionqc.split import assign_splits, check_split, hold_out_external, summarize


def _load_train_config(path: str) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def cmd_externos(args: argparse.Namespace) -> int:
    cfg = _load_train_config(args.config)
    data_root = Path(cfg["data_root"])
    priority = cfg["defect_labels"] + [lbl for lbl in cfg["labels"] if lbl not in cfg["defect_labels"]]
    fallas = 0
    for ds in rf.load_config(Path(args.datasets)):
        if args.solo and ds.name not in args.solo:
            continue
        raw_dir = data_root / "external" / "_descargas" / ds.name
        out_dir = data_root / "external" / ds.name
        print(f"\n== {ds.name} ({ds.license})")
        if not args.solo_adaptar:
            rf.download(ds, raw_dir)
        result = rf.adapt_yolo(raw_dir, out_dir, ds, priority=priority)
        print(f"   imágenes generadas por clase: {dict(result.counts)}")
        if result.skipped_small:
            print(f"   recortes descartados por pequeños: {result.skipped_small}")
        if result.unmapped:
            print(f"   AVISO clases sin mapear (agrégalas a class_map si sirven): {dict(result.unmapped)}")
        vacias = sorted(set(ds.class_map.values()) - set(result.counts))
        if vacias:  # sin esto se entrenaría con una sola clase de esta fuente, o con ninguna
            print(f"   ERROR sin imágenes de: {', '.join(vacias)}. Corrige class_map antes de entrenar.")
            fallas += 1
    return 1 if fallas else 0


def cmd_catalogo(args: argparse.Namespace) -> int:
    cfg = _load_train_config(args.config)
    data_root, labels = Path(cfg["data_root"]), cfg["labels"]
    records = cat.scan_own_photos(data_root, labels) + cat.scan_external(data_root, labels)
    if not records:
        print(f"No hay imágenes en {data_root}/raw/propia ni en {data_root}/external.")
        return 1
    s = cfg["split"]
    assign_splits(records, s["val_frac"], s["test_frac"], s["seed"], cfg["defect_labels"])
    if s.get("holdout_externo"):
        hold_out_external(records, s["holdout_externo"], s["seed"], cfg["defect_labels"])
    errors, warnings = check_split(records, labels)
    cat.write_catalog(records, Path(cfg["catalog"]))

    own = {r.panetone_id for r in records if r.source == cat.OWN_SOURCE}
    sources = sorted({r.source for r in records})
    print(f"Catálogo: {cfg['catalog']}  ·  {len(records)} imágenes  ·  {len(own)} panetones propios")
    print(f"Fuentes: {', '.join(sources)}\n")
    summary = summarize(records)
    print(f"{'split':<13}" + "".join(f"{lbl:>10}" for lbl in labels))
    for split, counts in summary.items():
        print(f"{split:<13}" + "".join(f"{counts[lbl]:>10}" for lbl in labels))
    for w in warnings:
        print(f"AVISO: {w}")
    for e in errors:
        print(f"ERROR: {e}")
    return 1 if errors else 0


def cmd_guardar(args: argparse.Namespace) -> int:
    """Junta las imágenes de la corrida en zips por uso, con su lista y sus créditos."""
    from visionqc.imagenes import guardar, volver_a_medir

    cfg = _load_train_config(args.config)
    data_root, destino = Path(cfg["data_root"]), Path(args.destino)
    records = cat.read_catalog(Path(args.catalogo or cfg["catalog"]))
    resumen = guardar(records, cfg, data_root, rf.load_config(Path(args.datasets)), destino)
    if args.catalogo:  # corrida anterior: ¿lo descargado hoy es lo mismo que se usó entonces?
        hoy = {(r.image_path, r.label, r.split) for r in cat.read_catalog(Path(cfg["catalog"]))}
        antes = {(r.image_path, r.label, r.split) for r in records}
        resumen["catalogo"] = {"antes": len(antes), "hoy": len(hoy), "coinciden": len(antes & hoy)}
    if args.corrida:
        resumen["modelo"] = volver_a_medir(records, data_root, Path(args.corrida))
    (destino / "resumen.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), "utf-8")
    print(f"Imágenes guardadas en {destino}: {resumen['total']} · {resumen['bytes'] / 1e6:.0f} MB")
    for uso, clases in resumen["imagenes"].items():
        print(f"   {uso}: {clases}")
    if resumen["faltan"]:
        print(f"AVISO: faltan {len(resumen['faltan'])}; están marcadas como FALTA en imagenes.csv")
    for clave in ("catalogo", "modelo"):
        if clave in resumen:
            print(f"   {clave}: {resumen[clave]}")
    return 0 if resumen["total"] else 1


def cmd_entrenar(args: argparse.Namespace) -> int:
    try:
        from visionqc.train import train
    except ImportError as exc:
        print(f'Falta instalar el extra de entrenamiento: pip install -e ".[train]"  ({exc})')
        return 1
    cfg = _load_train_config(args.config)
    run_dir = train(cfg, epochs_override=args.epocas, pretrained=not args.sin_pesos)
    print(f"\nListo: {run_dir}")
    return 0


def _ultima_corrida(cfg: dict) -> Path:
    corridas = sorted(Path(cfg["output_dir"]).glob("*/model.onnx"))
    if not corridas:
        raise SystemExit("No hay modelos en runs/: corre `visionqc entrenar` primero.")
    return corridas[-1].parent


def cmd_probar(args: argparse.Namespace) -> int:
    """Clasifica las fotos de una carpeta con la misma regla que usa la API."""
    from visionqc.inference import Clasificador, Umbrales, decidir

    run = Path(args.corrida) if args.corrida else _ultima_corrida(_load_train_config(args.config))
    clf = Clasificador(run)
    fotos = [p for p in sorted(Path(args.carpeta).rglob("*")) if p.suffix.lower() in cat.IMAGE_EXTS]
    if not fotos:
        print(f"No hay fotos en {args.carpeta}")
        return 1
    print(f"Modelo: {run}")
    for foto in fotos:
        with Image.open(foto) as im:
            p = clf.probabilidades(ImageOps.exif_transpose(im))
        detalle = " · ".join(f"{k} {v:.0%}" for k, v in p.items())
        print(f"{decidir(p, Umbrales()):<9}{detalle:<32}{foto.relative_to(args.carpeta)}")
    return 0


def cmd_publicar(args: argparse.Namespace) -> int:
    """Copia el modelo elegido a api/pesos/, de donde lo toma la imagen Docker."""
    from visionqc.inference import Clasificador

    run = Path(args.corrida) if args.corrida else _ultima_corrida(_load_train_config(args.config))
    ficha = Clasificador(run).ficha
    if ficha["medido_con"] == "sin_medir" or ficha["recall_moho"] is None:
        print(f"ERROR: {run} no tiene medición de moho en metrics.json; no se publica un modelo sin medir.")
        return 1
    if min(ficha["recall_moho"], ficha["precision_moho"]) < 0.6:
        print(f"ERROR: recall de moho {ficha['recall_moho']:.0%} y precisión {ficha['precision_moho']:.0%}: "
              "casi no distingue moho. Revisa los datos y vuelve a entrenar.")
        return 1
    destino = Path(args.destino)
    destino.mkdir(parents=True, exist_ok=True)
    for nombre in ("model.onnx", "labels.json", "metrics.json"):
        shutil.copy2(run / nombre, destino / nombre)
    print(f"Copiado {run} -> {destino}")
    print(f"Medido con {ficha['medido_con']} ({ficha['fotos_de_prueba']} fotos): "
          f"recall de moho {ficha['recall_moho']:.0%}, precisión {ficha['precision_moho']:.0%}")
    return 0


def cmd_estacion(args: argparse.Namespace) -> int:
    try:
        from visionqc.estacion import abrir

        return abrir(Path(args.carpeta), args.puerto)
    except ModuleNotFoundError as exc:
        print(f'Falta {exc.name}. Instala con: pip install -e ".[api]"')
        return 1


def main(argv: list[str] | None = None) -> int:
    # La consola de Windows usa cp1252: sin esto los acentos salen mal y algunas librerías fallan
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="visionqc", description="Herramientas de datos y entrenamiento")
    parser.add_argument("--config", default="configs/train.yaml")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("externos", help="Descarga y adapta datasets públicos de Roboflow")
    p.add_argument("--datasets", default="configs/external_datasets.yaml")
    p.add_argument("--solo", nargs="*", help="nombres de dataset a procesar (por defecto todos)")
    p.add_argument("--solo-adaptar", action="store_true", help="no descarga; solo re-adapta lo ya descargado")
    p.set_defaults(func=cmd_externos)

    p = sub.add_parser("catalogo", help="Genera data/catalog.csv con el split por panetón")
    p.set_defaults(func=cmd_catalogo)

    p = sub.add_parser("guardar", help="Guarda en zips las imágenes de la corrida, con su lista y créditos")
    p.add_argument("--destino", default="imagenes")
    p.add_argument("--datasets", default="configs/external_datasets.yaml")
    p.add_argument("--catalogo", help="catalog.csv de una corrida anterior, para guardar las suyas")
    p.add_argument("--corrida", help="carpeta con model.onnx: comprueba que las de prueba dan lo mismo")
    p.set_defaults(func=cmd_guardar)

    p = sub.add_parser("entrenar", help="Entrena en dos etapas y exporta a ONNX")
    p.add_argument("--epocas", type=int, help="fuerza N épocas por etapa (útil para pruebas rápidas)")
    p.add_argument("--sin-pesos", action="store_true", help="no descarga pesos de ImageNet (pruebas)")
    p.set_defaults(func=cmd_entrenar)

    p = sub.add_parser("probar", help="Clasifica las fotos de una carpeta con un modelo ya entrenado")
    p.add_argument("carpeta")
    p.add_argument("--corrida", help="carpeta runs/<fecha-hora> (por defecto la última)")
    p.set_defaults(func=cmd_probar)

    p = sub.add_parser("publicar", help="Copia el modelo elegido a api/pesos/ para desplegarlo")
    p.add_argument("--corrida", help="carpeta runs/<fecha-hora> (por defecto la última)")
    p.add_argument("--destino", default="api/pesos")
    p.set_defaults(func=cmd_publicar)

    p = sub.add_parser("estacion", help="Abre la cámara fija y el dashboard en la red local, sin AWS")
    p.add_argument("--carpeta", default="estacion", help="dónde quedan las fotos, los resultados y la clave")
    p.add_argument("--puerto", type=int, default=8443)
    p.set_defaults(func=cmd_estacion)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
