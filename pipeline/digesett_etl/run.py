"""Orquestación sin Spark: se usa en local (pruebas) y la reutilizan los notebooks de Databricks.

    python -m digesett_etl.run --repo-root .. --dry-run      # descarga, valida y genera, sin publicar
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

from . import gold, quality, sources, transform


def extract(fallback=None) -> dict:
    """Bronce: resuelve cada fuente en CKAN y descarga el archivo. Devuelve {key: {meta..., bytes, sha256}}.

    Si una fuente no se puede descargar y se pasa `fallback(key) -> bytes | None`, se reutiliza la última copia
    guardada (marcada con `stale=True`) para que una caída del sitio no detenga todo el pipeline.
    """
    out = {}
    s = requests.Session()
    for src in sources.SOURCES:
        meta = sources.resolve(src, s)
        try:
            data, sha, used = sources.download_any(meta, s)
            meta = {**meta, "url": used, "stale": False}
        except LookupError as e:
            prev = fallback(src.key) if fallback else None
            if prev is None:
                raise
            print(f"AVISO: {e}. Se usa la última copia guardada de {src.key}.")
            data, sha = prev, hashlib.sha256(prev).hexdigest()
            meta = {**meta, "stale": True, "error": str(e)}
        meta.pop("alt_folders", None)
        out[src.key] = {**meta, "stable_name": src.stable_name, "sha256": sha, "bytes": data, "size": len(data)}
    return out


def transform_all(raw: dict, mapping: pd.DataFrame) -> dict:
    """Plata."""
    stg = transform.stg_infracciones(raw["infracciones"]["bytes"])
    fact, unmapped = transform.fact_traffic_violations(stg, mapping)
    return {
        "fact": fact, "unmapped": unmapped,
        "fat": transform.fact_road_fatalities(raw["fallecimientos_meses"]["bytes"]),
        "fat_transport": transform.fatalities_by_dimension(raw["fallecimientos_transporte"]["bytes"], "MEDIO DE TRANSPORTE", "TransportMode"),
        "fat_province": transform.fatalities_by_dimension(raw["fallecimientos_provincias"]["bytes"], "PROVINCIA", "Province"),
    }


def build_outputs(raw: dict, silver: dict, ref: dict, report: dict) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """Oro: (archivos del repositorio del proyecto, archivos del portafolio)."""
    fact = silver["fact"].astype({"InfractionID": "int64"})
    run_meta = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "violations_last_month": report["violations_last_month"],
                "fatalities_last_month": report["fatalities_last_month"],
                "sources": {k: {"url": v["url"], "sha256": v["sha256"]} for k, v in raw.items()}}
    web = gold.json_bytes(gold.web_data(fact, silver["fat"], ref["dim"], ref["den"], ref["hr"], run_meta))
    project = {f"data/raw/{v['stable_name']}": v["bytes"] for v in raw.values()}
    project.update({
        "data/validation/FactTrafficViolations_expected.csv": gold.to_csv_bytes(fact[["MonthStartDate", "InfractionID", "ViolationCount", "InfractionNameRaw"]]),
        "data/validation/FactRoadFatalities_expected.csv": gold.to_csv_bytes(silver["fat"]),
        "data/gold/fatalities_by_transport.csv": gold.to_csv_bytes(silver["fat_transport"]),
        "data/gold/fatalities_by_province.csv": gold.to_csv_bytes(silver["fat_province"]),
        "web/data.json": web,
        "data/pipeline/last_run.json": json.dumps({**run_meta, "quality": report}, ensure_ascii=False, indent=2).encode("utf-8"),
    })
    return project, {"digesett/data.json": web}


REFERENCE_FILES = {"mapping": "MapInfraction.csv", "dim": "DimInfraction.csv",
                   "den": "denominators.csv", "hr": "high_risk_types.csv"}
PUBLISHED = "https://raw.githubusercontent.com/Stanly06/digesett-road-safety-intelligence/main/data/"


def load_reference(root: Path | str = PUBLISHED) -> dict:
    """Catálogo de 106 tipos, mapeo de nombres, denominadores y grupo de alto riesgo.
    `root` es la raíz del repositorio local o, en Databricks, la URL de la rama publicada."""
    if isinstance(root, str) and root.startswith("http"):
        return {k: pd.read_csv(root + "reference/" + f) for k, f in REFERENCE_FILES.items()}
    r = Path(root) / "data" / "reference"
    return {k: pd.read_csv(r / f) for k, f in REFERENCE_FILES.items()}


def load_previous(root: Path) -> tuple[pd.DataFrame | None, pd.DataFrame | None]:
    v = root / "data" / "validation"
    f = v / "FactTrafficViolations_expected.csv"
    x = v / "FactRoadFatalities_expected.csv"
    return (pd.read_csv(f, parse_dates=["MonthStartDate"]) if f.exists() else None,
            pd.read_csv(x, parse_dates=["MonthStartDate"]) if x.exists() else None)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default="pipeline_out")
    ap.add_argument("--report", help="Ruta donde guardar el informe de calidad en JSON")
    ap.add_argument("--skip-if-unchanged", action="store_true",
                    help="No genera nada si los archivos de la fuente tienen el mismo hash que en la última publicación")
    a = ap.parse_args()
    root = Path(a.repo_root).resolve()
    ref = load_reference(root)
    raw = extract()
    last = root / "data" / "pipeline" / "last_run.json"
    if a.skip_if_unchanged and last.exists():
        prev = json.loads(last.read_text(encoding="utf-8")).get("sources", {})
        if all(prev.get(k, {}).get("sha256") == v["sha256"] for k, v in raw.items()):
            print("La DIGESETT no publicó archivos nuevos: no hay nada que actualizar.")
            return
    silver = transform_all(raw, ref["mapping"])
    old_f, old_x = load_previous(root)
    report = quality.check(silver["fact"].astype({"InfractionID": "Int64"}), silver["unmapped"], silver["fat"], old_f, old_x)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if a.report:
        Path(a.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if not report["passed"] and not a.dry_run:
        raise SystemExit("Compuerta de calidad BLOQUEADA: no se publica nada.")
    project, portfolio = build_outputs(raw, silver, ref, report)
    out = Path(a.out)
    for path, data in {**project, **{"_portfolio/" + k: v for k, v in portfolio.items()}}.items():
        p = out / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    print(f"Archivos generados en {out} ({'sin publicar' if a.dry_run else 'listos'}); calidad: {'OK' if report['passed'] else 'BLOQUEADO'}")


if __name__ == "__main__":
    main()
