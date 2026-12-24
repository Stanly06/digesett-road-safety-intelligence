"""Descubrimiento y descarga de las fuentes en datos.gob.do (API CKAN).

Los recursos del portal apuntan a archivos en digesett.gob.do. Su campo
`last_modified` suele venir vacío, así que el cambio se detecta con el hash
SHA-256 del archivo descargado, no con la fecha.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

import requests

CKAN = "https://datos.gob.do/api/3/action"
UA = {"User-Agent": "digesett-road-safety-intelligence/2.0 (+https://github.com/Stanly06/digesett-road-safety-intelligence)"}


@dataclass(frozen=True)
class Source:
    key: str            # nombre estable dentro del proyecto
    dataset: str        # id/nombre del dataset en CKAN
    pattern: str        # regex sobre el nombre del recurso
    stable_name: str    # nombre fijo con el que se guarda en data/raw


SOURCES = [
    Source("infracciones", "estadisticas-de-infracciones-de-transito",
           r"Infracciones de Tr.nsito, DIGESETT, 2018", "Infracciones-de-Transito-DIGESETT-2018-2026.xlsx"),
    Source("fallecimientos_meses", "estadistica-de-fallecimientos-por-accidentes-de-transito",
           r"Fallecimientos seg.n meses", "Fallecimientos-segun-Meses-DIGESETT-2016-2025.xlsx"),
    Source("fallecimientos_transporte", "estadistica-de-fallecimientos-por-accidentes-de-transito",
           r"Fallecidos seg.n medio de transporte", "Fallecimientos-segun-Medio-de-Transporte-DIGESETT.xlsx"),
    Source("fallecimientos_provincias", "estadistica-de-fallecimientos-por-accidentes-de-transito",
           r"Fallecimientos seg.n provincias", "Fallecimientos-segun-Provincias-DIGESETT.xlsx"),
]


def resolve(src: Source, session: requests.Session | None = None) -> dict:
    """Devuelve el recurso XLSX del dataset cuyo nombre coincide con el patrón."""
    s = session or requests.Session()
    r = s.get(f"{CKAN}/package_show", params={"id": src.dataset}, headers=UA, timeout=60)
    r.raise_for_status()
    pkg = r.json()["result"]
    cands = [x for x in pkg["resources"]
             if re.search(src.pattern, x.get("name", ""), re.I) and (x.get("format", "").upper().strip(".") == "XLSX" or x["url"].lower().endswith(".xlsx"))]
    if not cands:
        raise LookupError(f"{src.key}: no hay recurso XLSX que coincida con {src.pattern!r} en {src.dataset}")
    res = max(cands, key=lambda x: x.get("last_modified") or x.get("created") or "")
    # Carpetas de subida que usan los demás recursos del mismo archivo (ods/csv): sirven de respaldo si el enlace falla
    stem = re.sub(r"(-\d+)?\.[a-z]+$", "", res["url"].rsplit("/", 1)[-1], flags=re.I)
    folders = []
    for x in pkg["resources"]:
        u = x.get("url", "")
        if re.sub(r"(-\d+)?\.[a-z]+$", "", u.rsplit("/", 1)[-1], flags=re.I) == stem:
            folders.append(u.rsplit("/", 1)[0])
    return {"alt_folders": list(dict.fromkeys(folders)),"source": src.key, "dataset": src.dataset, "dataset_modified": pkg.get("metadata_modified"),
            "resource_name": res.get("name"), "url": res["url"], "resource_modified": res.get("last_modified")}


def candidates(url: str, alt_folders: list[str] | None = None) -> list[str]:
    """Enlaces a probar, en orden. El portal a veces apunta a una copia "-1.xlsx" que ya no existe en el sitio
    de la DIGESETT, o a otra carpeta de subida; se prueba el enlace publicado y luego sus variantes."""
    folder, name = url.rsplit("/", 1)
    base = re.sub(r"(-\d+)?\.xlsx$", "", name, flags=re.I)
    names = [name, f"{base}.xlsx"] + [f"{base}-{i}.xlsx" for i in range(1, 6)]
    out = []
    for f in [folder] + list(alt_folders or []):
        for n in names:
            out.append(f"{f}/{n}")
    return list(dict.fromkeys(out))


def download_any(meta: dict, session: requests.Session | None = None) -> tuple[bytes, str, str]:
    """Descarga el primer enlace candidato que responda con un XLSX. Devuelve (bytes, sha256, url_usada)."""
    s = session or requests.Session()
    errors = []
    for u in candidates(meta["url"], meta.get("alt_folders")):
        try:
            data, sha = download(u, s)
            return data, sha, u
        except (requests.RequestException, ValueError) as e:
            errors.append(f"{u}: {e.__class__.__name__}")
    raise LookupError(f"{meta['source']}: ningún enlace respondió con un XLSX ({len(errors)} intentos; primero: {errors[0]})")


def download(url: str, session: requests.Session | None = None) -> tuple[bytes, str]:
    s = session or requests.Session()
    r = s.get(url, headers=UA, timeout=120)
    r.raise_for_status()
    if not r.content.startswith(b"PK"):  # un .xlsx es un ZIP; una página de error no
        raise ValueError(f"La descarga de {url} no es un archivo XLSX")
    return r.content, hashlib.sha256(r.content).hexdigest()
