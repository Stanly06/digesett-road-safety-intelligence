# Databricks notebook source
# MAGIC %md
# MAGIC # 02 · Plata: limpieza y modelo largo
# MAGIC
# MAGIC **Objetivo:** convertir los Excel de la DIGESETT en tablas limpias, con una fila por tipo de infracción y mes.
# MAGIC
# MAGIC | | |
# MAGIC |---|---|
# MAGIC | **Entrada** | El archivo más reciente de cada fuente según `metadata.extraction_register` + el catálogo de referencia publicado en GitHub |
# MAGIC | **Salida** | En el esquema `silver`: `traffic_violations`, `road_fatalities`, `fatalities_by_transport`, `fatalities_by_province`, `unmapped_names` |
# MAGIC | **Siguiente paso** | `03_gold_quality` |
# MAGIC
# MAGIC **Reglas** (en `digesett_etl/transform.py`, idénticas a las consultas de Power Query del proyecto):
# MAGIC
# MAGIC | # | Regla | Por qué |
# MAGIC |---|---|---|
# MAGIC | 1 | Buscar la hoja por sus columnas (`INFRACCIONES`, `ENERO`…`DICIEMBRE`, `AÑO`), no por su nombre | La DIGESETT renombró la hoja entre publicaciones |
# MAGIC | 2 | Limpiar el nombre de la infracción (caracteres de control y espacios sobrantes) | Siete nombres traían espacios que los harían contar como tipos distintos |
# MAGIC | 3 | Despivotar: los 12 meses pasan de columnas a filas | Un modelo de análisis necesita una columna de período y una de valor |
# MAGIC | 4 | Una celda vacía **no** genera fila; un `0` escrito **sí** | Distinguir «sin dato» de «cero registrado» |
# MAGIC | 5 | Mapear cada nombre al catálogo de 106 tipos (`MapInfraction.csv`) | La fuente usa 41 nombres en 2018 y más de 100 después, con variantes de escritura |
# MAGIC | 6 | Descartar meses posteriores al último mes con datos | El archivo trae los meses futuros del año en curso en 0 |
# MAGIC | 7 | En ene–may 2019, descartar los tipos que suman 0 en ese tramo | Aún no existían en el catálogo: su 0 significa «no aplica» |
# MAGIC
# MAGIC **Validación del código:** aplicado al archivo histórico, el paquete reproduce exactamente las 9,580 filas y los 120
# MAGIC meses de fallecimientos validados en el repositorio (`data/validation/`).

# COMMAND ----------

# MAGIC %pip install openpyxl==3.1.5 --quiet

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Leer el archivo más reciente de cada fuente
# MAGIC Se toma la última descarga de la bitácora, haya cambiado o no: así la capa plata siempre refleja la fuente vigente.

# COMMAND ----------

import pandas as pd

from digesett_etl import run

latest_path = {
    r.source: r.volume_path
    for r in spark.sql(f"""
        SELECT source, max_by(volume_path, ingested_at) AS volume_path
        FROM {REGISTER} GROUP BY source
    """).collect()
}
raw = {key: {"bytes": open(path, "rb").read()} for key, path in latest_path.items()}
latest_path

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Catálogo de referencia
# MAGIC El mapeo de nombres y el catálogo de 106 tipos se leen de la rama publicada del repositorio, para que Databricks,
# MAGIC Power BI y la web usen siempre la misma versión.

# COMMAND ----------

ref = run.load_reference()  # por defecto, la rama main de GitHub
print({k: len(v) for k, v in ref.items()})

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Transformar

# COMMAND ----------

silver = run.transform_all(raw, ref["mapping"])

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Guardar las tablas de plata
# MAGIC Se sobrescriben completas en cada ejecución: la fuente se publica entera (no por incrementos) y puede corregir meses
# MAGIC anteriores, así que reconstruir es más seguro que anexar.

# COMMAND ----------

def save(df: pd.DataFrame, name: str, comment: str) -> None:
    if df.empty:  # p. ej. unmapped_names cuando todo está mapeado: Spark no infiere esquema de 0 filas
        sdf = spark.createDataFrame([], ", ".join(f"`{c}` string" for c in df.columns))
    else:
        sdf = spark.createDataFrame(df)
    sdf.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{SILVER}.{name}")
    spark.sql(f"COMMENT ON TABLE {SILVER}.{name} IS '{comment}'")
    print(f"{name}: {len(df):,} filas")


save(silver["fact"].astype({"InfractionID": "int64"}), "traffic_violations",
     "Infracciones por tipo y mes; un 0 es un cero registrado (plata)")
save(silver["fat"], "road_fatalities", "Fallecimientos por mes (plata)")
save(silver["fat_transport"], "fatalities_by_transport", "Fallecimientos por año y medio de transporte (plata)")
save(silver["fat_province"], "fatalities_by_province", "Fallecimientos por año y provincia (plata)")

# Debe quedar vacía; si tiene filas, la compuerta de calidad bloquea la publicación.
unmapped = silver["unmapped"] if len(silver["unmapped"]) else pd.DataFrame({"InfractionNameRaw": pd.Series(dtype=str)})
save(unmapped, "unmapped_names", "Nombres de infracción sin mapear al catálogo; debe estar vacía")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. Control rápido: totales por año

# COMMAND ----------

display(spark.sql(f"""
    SELECT year(MonthStartDate) AS anio, count(*) AS filas, sum(ViolationCount) AS infracciones,
           count(DISTINCT InfractionID) AS tipos
    FROM {SILVER}.traffic_violations GROUP BY 1 ORDER BY 1
"""))
