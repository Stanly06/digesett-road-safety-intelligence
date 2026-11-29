"""Capa oro: archivos que consume la web y Power BI, y su publicación en GitHub."""
from __future__ import annotations

import base64
import io
import json
from datetime import datetime, timezone

import pandas as pd
import requests


def web_data(fact: pd.DataFrame, fat: pd.DataFrame, dim: pd.DataFrame, den: pd.DataFrame,
             hr: pd.DataFrame, meta: dict | None = None) -> dict:
    """Mismo formato que web/data.json (ver scripts/build_web_data.py)."""
    fact = fact.copy()
    fact["MonthStartDate"] = pd.to_datetime(fact.MonthStartDate)
    fat = fat.copy()
    fat["MonthStartDate"] = pd.to_datetime(fat.MonthStartDate)
    y0 = int(fact.MonthStartDate.dt.year.min())
    out = {
        "y0": y0,
        "inf": [[int(r.InfractionID), r.InfractionType, None if pd.isna(r.LegalReference) else r.LegalReference, r.InfractionCategory]
                for r in dim.itertuples()],
        "v": [[(r.MonthStartDate.year - y0) * 12 + r.MonthStartDate.month - 1, int(r.InfractionID), int(r.ViolationCount)]
              for r in fact.itertuples()],
        "d": [[int(r.MonthStartDate.year), int(r.MonthStartDate.month), int(r.Fatalities)] for r in fat.itertuples()],
        "den": [[int(r.Year), int(r.Population), int(r.VehicleFleet), r.VehicleFleetPrecision] for r in den.itertuples()],
        "hr": [[int(r.InfractionID), r.RiskFactor] for r in hr.itertuples()],
    }
    if meta:
        out["meta"] = meta
    return out


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d")
    return d.to_csv(index=False, lineterminator="\n").encode("utf-8")


def json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


class GitHub:
    """Commit de varios archivos en un solo paso con la API Git Data de GitHub."""

    def __init__(self, token: str, repo: str, branch: str = "main"):
        self.repo, self.branch = repo, branch
        token = token.strip()  # el secreto puede llegar con espacios o saltos de línea al pegarlo
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                               "X-GitHub-Api-Version": "2022-11-28"})
        self.api = f"https://api.github.com/repos/{repo}"

    def _j(self, method: str, path: str, **kw):
        r = self.s.request(method, self.api + path, timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json()

    def read(self, path: str) -> bytes | None:
        r = self.s.get(f"{self.api}/contents/{path}", params={"ref": self.branch}, timeout=60)
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub GET contents/{path}: {r.status_code} {r.text[:300]}")
        j = r.json()
        if j.get("encoding") == "base64" and j.get("content"):
            return base64.b64decode(j["content"])
        return self.s.get(j["download_url"], timeout=60).content

    def commit(self, files: dict[str, bytes], message: str, author: dict) -> str | None:
        """Sube solo los archivos que cambiaron. Devuelve el SHA del commit o None si no hubo cambios."""
        changed = {p: b for p, b in files.items() if self.read(p) != b}
        if not changed:
            return None
        ref = self._j("GET", f"/git/ref/heads/{self.branch}")
        parent = ref["object"]["sha"]
        base_tree = self._j("GET", f"/git/commits/{parent}")["tree"]["sha"]
        tree = []
        for path, data in changed.items():
            blob = self._j("POST", "/git/blobs", json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
            tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
        t = self._j("POST", "/git/trees", json={"base_tree": base_tree, "tree": tree})
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        c = self._j("POST", "/git/commits", json={"message": message, "tree": t["sha"], "parents": [parent],
                                                  "author": {**author, "date": now}, "committer": {**author, "date": now}})
        self._j("PATCH", f"/git/refs/heads/{self.branch}", json={"sha": c["sha"]})
        return c["sha"]

    def open_issue(self, title: str, body: str) -> int:
        return self._j("POST", "/issues", json={"title": title, "body": body})["number"]
