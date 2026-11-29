"""Compuerta de calidad: decide si una carga nueva se puede publicar.

Bloquean la publicación (severity='error'):
  - nombres de infracción sin mapear al catálogo de 106 tipos;
  - meses faltantes (huecos) en la serie;
  - un mes nuevo cuyo total se sale de 0.3–3 veces la mediana de los 12 meses previos;
  - 10 o más tipos con alerta de valor atípico en un mismo mes nuevo
    (señal de columnas desplazadas, como ocurrió en septiembre de 2026);
  - menos filas o meses que la carga anterior (la fuente no debe encogerse).
Solo se informan (severity='warning'):
  - correcciones de meses ya publicados (la DIGESETT a veces corrige su archivo).
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def outlier_alerts(fact: pd.DataFrame) -> pd.DataFrame:
    """Tipo con caída a ≤5 % o pico ≥5× su mediana de los 12 meses previos (mediana ≥200).
    Misma regla que la página «Calidad del dato» de la web."""
    rows = []
    f = fact.sort_values("MonthStartDate")
    for tid, g in f.groupby("InfractionID"):
        v, d = g.ViolationCount.to_numpy(), g.MonthStartDate.to_numpy()
        for i in range(6, len(v)):
            md = float(np.median(v[max(0, i - 12):i]))
            if md >= 200 and (v[i] <= 0.05 * md or v[i] >= 5 * md):
                rows.append({"MonthStartDate": pd.Timestamp(d[i]), "InfractionID": int(tid), "value": int(v[i]),
                             "median12": md, "kind": "Caída abrupta" if v[i] <= 0.05 * md else "Pico"})
    return pd.DataFrame(rows, columns=["MonthStartDate", "InfractionID", "value", "median12", "kind"])


def _gaps(months: pd.Series) -> list[str]:
    m = pd.to_datetime(months).dt.to_period("M").drop_duplicates().sort_values()
    full = pd.period_range(m.min(), m.max(), freq="M")
    return [str(p) for p in full.difference(pd.PeriodIndex(m))]


def check(new_fact: pd.DataFrame, unmapped: pd.DataFrame, new_fat: pd.DataFrame,
          old_fact: pd.DataFrame | None, old_fat: pd.DataFrame | None) -> dict:
    issues: list[dict] = []
    add = lambda sev, code, msg: issues.append({"severity": sev, "code": code, "message": msg})

    if len(unmapped):
        add("error", "unmapped", f"{len(unmapped)} nombres sin mapear: " + "; ".join(unmapped.InfractionNameRaw.head(10)))
    for name, df in (("infracciones", new_fact), ("fallecimientos", new_fat)):
        g = _gaps(df.MonthStartDate)
        if g:
            add("error", "gaps", f"{name}: meses faltantes {g}")

    monthly = new_fact.groupby("MonthStartDate").ViolationCount.sum().sort_index()
    old_last = old_fact.MonthStartDate.max() if old_fact is not None and len(old_fact) else None
    new_months = [m for m in monthly.index if old_last is None or m > old_last]
    alerts = outlier_alerts(new_fact)
    for m in new_months:
        prev = monthly[monthly.index < m].tail(12)
        if len(prev) >= 6:
            ratio = monthly[m] / prev.median()
            if not 0.3 <= ratio <= 3:
                add("error", "month_total", f"{m:%Y-%m}: total {monthly[m]:,} es {ratio:.2f}× la mediana de 12 meses")
        n = int((alerts.MonthStartDate == m).sum()) if len(alerts) else 0
        if n >= 10:
            add("error", "shifted_columns", f"{m:%Y-%m}: {n} tipos con alerta de valor atípico (posible desplazamiento de columnas)")

    changed = pd.DataFrame()
    if old_fact is not None and len(old_fact):
        k = ["MonthStartDate", "InfractionID"]
        c = new_fact.merge(old_fact, on=k, how="outer", suffixes=("_new", "_old"), indicator=True)
        lost = c[c._merge == "right_only"]
        if len(lost):
            add("error", "rows_removed", f"{len(lost)} filas de cargas anteriores ya no están en la fuente")
        changed = c[(c._merge == "both") & (c.ViolationCount_new != c.ViolationCount_old)]
        if len(changed):
            by = changed.groupby(changed.MonthStartDate.dt.strftime("%Y-%m")).size().to_dict()
            add("warning", "revised_history", f"La fuente corrigió {len(changed)} celdas de meses ya publicados: {by}")
    if old_fat is not None and len(old_fat) and len(new_fat) < len(old_fat):
        add("error", "rows_removed", "La serie de fallecimientos tiene menos meses que la carga anterior")

    return {
        "passed": not any(i["severity"] == "error" for i in issues),
        "issues": issues,
        "violations_last_month": f"{monthly.index.max():%Y-%m}",
        "violations_total": int(monthly.sum()),
        "violations_rows": int(len(new_fact)),
        "new_months": [f"{m:%Y-%m}" for m in new_months],
        "fatalities_last_month": f"{new_fat.MonthStartDate.max():%Y-%m}",
        "fatalities_total": int(new_fat.Fatalities.sum()),
        "revised_cells": int(len(changed)),
    }
