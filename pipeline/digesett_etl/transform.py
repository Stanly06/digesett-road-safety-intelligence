"""Transformaciones puras (pandas) equivalentes a powerquery/01, 04 y 05a.

Se usan igual en Databricks (capa plata) y en las pruebas locales, para que haya
una sola definición de la lógica.
"""
from __future__ import annotations

import io
import unicodedata

import pandas as pd

MESES = ["ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO",
         "JULIO", "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE"]


def _clean(s: str) -> str:
    """Text.Trim(Text.Clean(x)): quita caracteres de control y espacios al inicio y al final."""
    s = "".join(ch for ch in str(s) if unicodedata.category(ch)[0] != "C")
    return s.strip()


def _find_sheet(xls: pd.ExcelFile, required: set[str]) -> pd.DataFrame:
    """Busca la hoja por su encabezado y no por su nombre: la DIGESETT ha cambiado
    el nombre de la hoja entre publicaciones (p. ej. 'INFRACCIONES 2018-2026' →
    'Infracciones de Tránsito, DIGES')."""
    for name in xls.sheet_names:
        df = xls.parse(name, header=0)
        cols = {_clean(c).upper() for c in df.columns}
        if required <= cols:
            df.columns = [_clean(c).upper() for c in df.columns]
            return df
    raise ValueError(f"Ninguna hoja tiene las columnas {sorted(required)}: {xls.sheet_names}")


def stg_infracciones(xlsx: bytes | str) -> pd.DataFrame:
    """Formato ancho (INFRACCIONES | ENERO..DICIEMBRE | AÑO) → largo. Las celdas vacías
    no generan fila (como UnpivotOtherColumns); un 0 escrito sí."""
    src = io.BytesIO(xlsx) if isinstance(xlsx, (bytes, bytearray)) else xlsx
    df = _find_sheet(pd.ExcelFile(src), {"INFRACCIONES", "AÑO", *MESES})
    df = df[df["INFRACCIONES"].notna() & df["AÑO"].notna()].copy()
    df["INFRACCIONES"] = df["INFRACCIONES"].map(_clean)
    long = df.melt(id_vars=["INFRACCIONES", "AÑO"], value_vars=MESES,
                   var_name="MesNombre", value_name="ViolationCount").dropna(subset=["ViolationCount"])
    long["Year"] = long["AÑO"].astype(int)
    long["MonthNumber"] = long["MesNombre"].map(lambda m: MESES.index(m) + 1)
    long["MonthStartDate"] = pd.to_datetime(dict(year=long.Year, month=long.MonthNumber, day=1))
    long["ViolationCount"] = long["ViolationCount"].astype("int64")
    return long.rename(columns={"INFRACCIONES": "InfractionNameRaw"})[
        ["InfractionNameRaw", "Year", "MonthNumber", "MonthStartDate", "ViolationCount"]]


def fact_traffic_violations(stg: pd.DataFrame, mapping: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Devuelve (hecho, nombres_sin_mapear). Reglas de powerquery/04:
    - SinFuturo: se descartan meses posteriores al último mes con algún conteo > 0.
    - SinNoAplica: en ene–may 2019 se descartan los tipos que suman 0 en ese tramo
      (aún no existían en el catálogo; su 0 significa «no aplica», no «cero»)."""
    m = mapping[["InfractionNameRaw", "InfractionID"]].copy()
    m["InfractionNameRaw"] = m["InfractionNameRaw"].map(_clean)
    j = stg.merge(m, on="InfractionNameRaw", how="left")
    unmapped = j[j.InfractionID.isna()][["InfractionNameRaw"]].drop_duplicates()
    last = j.loc[j.ViolationCount > 0, "MonthStartDate"].max()
    j = j[j.MonthStartDate <= last]
    win = (j.Year == 2019) & (j.MonthNumber <= 5)
    sums = j[win].groupby("InfractionID").ViolationCount.sum()
    no_aplica = set(sums[sums == 0].index)
    j = j[~(win & j.InfractionID.isin(no_aplica))]
    out = j[["MonthStartDate", "InfractionID", "ViolationCount", "InfractionNameRaw"]].copy()
    out["InfractionID"] = out["InfractionID"].astype("Int64")
    return out.reset_index(drop=True), unmapped


def fact_road_fatalities(xlsx: bytes | str) -> pd.DataFrame:
    src = io.BytesIO(xlsx) if isinstance(xlsx, (bytes, bytearray)) else xlsx
    df = _find_sheet(pd.ExcelFile(src), {"MES", "FALLECIDOS", "AÑO"})
    df = df[df["MES"].notna()].copy()
    df["MES"] = df["MES"].map(lambda s: _clean(s).upper()).replace({"NOVIEMBRES": "NOVIEMBRE"})
    df["MonthNumber"] = df["MES"].map(lambda m: MESES.index(m) + 1)
    df["MonthStartDate"] = pd.to_datetime(dict(year=df["AÑO"].astype(int), month=df.MonthNumber, day=1))
    return df.rename(columns={"FALLECIDOS": "Fatalities"})[["MonthStartDate", "Fatalities"]].astype({"Fatalities": "int64"}).reset_index(drop=True)


def fatalities_by_dimension(xlsx: bytes | str, dim_col: str, dim_name: str) -> pd.DataFrame:
    """Archivos «Fallecimientos según X»: columnas X | FALLECIDOS | AÑO → (Year, <dim_name>, Fatalities)."""
    src = io.BytesIO(xlsx) if isinstance(xlsx, (bytes, bytearray)) else xlsx
    df = _find_sheet(pd.ExcelFile(src), {dim_col, "FALLECIDOS", "AÑO"})
    df = df[df[dim_col].notna() & df["AÑO"].notna()].copy()
    df[dim_col] = df[dim_col].map(lambda s: _clean(s).upper())
    return pd.DataFrame({"Year": df["AÑO"].astype(int), dim_name: df[dim_col],
                         "Fatalities": df["FALLECIDOS"].astype("int64")}).reset_index(drop=True)
