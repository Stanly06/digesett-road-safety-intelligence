# Databricks notebook source
# MAGIC %md
# MAGIC # 03 · Oro: compuerta de calidad y tablas finales
# MAGIC
# MAGIC **Objetivo:** decidir si la carga nueva es confiable antes de mostrársela a cualquier persona.
# MAGIC
# MAGIC | | |
# MAGIC |---|---|
# MAGIC | **Entrada** | Tablas de plata + los datos **ya publicados** en GitHub (`data/validation/`) |
# MAGIC | **Salida** | `quality.check_runs` (siempre) y, si pasa, en el esquema `gold`: `fact_traffic_violations`, `fact_road_fatalities`, `fatalities_by_transport`, `fatalities_by_province`, `dim_infraction` |
# MAGIC | **Siguiente paso** | `04_publish` |
# MAGIC
# MAGIC **Reglas** (en `digesett_etl/quality.py`):
# MAGIC
# MAGIC | Código | Bloquea | Qué revisa |
# MAGIC |---|---|---|
# MAGIC | `unmapped` | Sí | Ningún nombre de infracción puede quedar sin tipo del catálogo |
# MAGIC | `gaps` | Sí | No puede faltar ningún mes entre el primero y el último |
# MAGIC | `month_total` | Sí | El total de cada mes nuevo debe estar entre 0.3 y 3 veces la mediana de los 12 meses previos |
# MAGIC | `shifted_columns` | Sí | Un mes nuevo no puede tener 10 o más tipos con valores atípicos (caída a ≤5 % o pico ≥5× su mediana) |
# MAGIC | `rows_removed` | Sí | La fuente no puede perder filas o meses que ya estaban publicados |
# MAGIC | `revised_history` | No (aviso) | La DIGESETT corrigió celdas de meses ya publicados |
# MAGIC
# MAGIC **Caso real que motivó la regla `shifted_columns`:** en la primera publicación de septiembre de 2026, 23 tipos
# MAGIC cayeron a casi cero o se dispararon mientras el total del mes era normal: columnas desplazadas en el Excel de origen.
# MAGIC Con esta compuerta esa carga no se habría publicado. La DIGESETT corrigió el archivo después y la regla
# MAGIC `revised_history` registró la corrección (84 celdas) como aviso.

# COMMAND ----------

# MAGIC %pip install openpyxl==3.1.5 --quiet

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Lo ya publicado (la referencia para comparar)
# MAGIC Se compara con lo que está en GitHub, no con la ejecución anterior de Databricks: lo que importa es lo que ve el
# MAGIC público. El repositorio es público, así que la lectura no necesita token.

# COMMAND ----------

import io
import json
from datetime import datetime, timezone

import pandas as pd
import requests

from digesett_etl import quality

PUBLISHED = "https://raw.githubusercontent.com/Stanly06/digesett-road-safety-intelligence/main/data/validation/"


def published(name: str) -> pd.DataFrame | None:
    r = requests.get(PUBLISHED + name, timeout=60)
    return pd.read_csv(io.StringIO(r.text), parse_dates=["MonthStartDate"]) if r.ok else None


old_fact = published("FactTrafficViolations_expected.csv")
old_fat = published("FactRoadFatalities_expected.csv")
print("Publicado:", old_fact.MonthStartDate.max().date() if old_fact is not None else "nada")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Ejecutar la compuerta

# COMMAND ----------

fact = spark.table(f"{SILVER}.traffic_violations").toPandas()
fat = spark.table(f"{SILVER}.road_fatalities").toPandas()
unmapped = spark.table(f"{SILVER}.unmapped_names").toPandas()
for df in (fact, fat):
    df["MonthStartDate"] = pd.to_datetime(df.MonthStartDate)

report = quality.check(fact.astype({"InfractionID": "Int64"}), unmapped, fat, old_fact, old_fat)
print("APROBADA" if report["passed"] else "BLOQUEADA")
print(json.dumps(report, ensure_ascii=False, indent=2))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Registrar el resultado (siempre)
# MAGIC `quality.check_runs` guarda el informe de cada ejecución, apruebe o no: es el historial de calidad del pipeline.

# COMMAND ----------

spark.sql(f"""
CREATE TABLE IF NOT EXISTS {QUALITY}.check_runs (
  run_at TIMESTAMP, passed BOOLEAN, violations_last_month STRING, fatalities_last_month STRING,
  new_months STRING, report STRING
) COMMENT 'Resultado de la compuerta de calidad en cada ejecución'
""")
spark.createDataFrame(
    [(datetime.now(timezone.utc), report["passed"], report["violations_last_month"], report["fatalities_last_month"],
      ",".join(report["new_months"]), json.dumps(report, ensure_ascii=False))],
    "run_at timestamp, passed boolean, violations_last_month string, fatalities_last_month string, new_months string, report string",
).write.mode("append").saveAsTable(f"{QUALITY}.check_runs")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Promover a oro (solo si aprobó)
# MAGIC Si la carga queda bloqueada, las tablas de oro conservan la última versión buena.

# COMMAND ----------

if report["passed"]:
    for s_, g in [("traffic_violations", "fact_traffic_violations"), ("road_fatalities", "fact_road_fatalities"),
                  ("fatalities_by_transport", "fatalities_by_transport"), ("fatalities_by_province", "fatalities_by_province")]:
        spark.table(f"{SILVER}.{s_}").write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{GOLD}.{g}")
    # Dimensión de tipos de infracción, para consultar el oro con SQL sin depender del repositorio
    from digesett_etl import run
    spark.createDataFrame(run.load_reference()["dim"]).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{GOLD}.dim_infraction")
    print("Tablas de oro actualizadas.")
else:
    print("Oro sin cambios: se conserva la última carga aprobada.")

dbutils.jobs.taskValues.set("passed", report["passed"])
dbutils.jobs.taskValues.set("report", json.dumps(report, ensure_ascii=False))

# COMMAND ----------

display(spark.table(f"{QUALITY}.check_runs").orderBy("run_at", ascending=False).limit(10))
