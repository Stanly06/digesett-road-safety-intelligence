# Databricks notebook source
# MAGIC %md
# MAGIC # 01 · Bronce: ingesta desde datos.gob.do
# MAGIC
# MAGIC **Objetivo:** traer los archivos que publica la DIGESETT **sin modificarlos** y dejar constancia de cada descarga.
# MAGIC
# MAGIC | | |
# MAGIC |---|---|
# MAGIC | **Entrada** | API CKAN del portal de datos abiertos (`https://datos.gob.do/api/3/action/package_show`) |
# MAGIC | **Salida** | Archivos `.xlsx` en el volumen `bronze.raw_files` (una carpeta por fecha) y la tabla `metadata.extraction_register` |
# MAGIC | **Siguiente paso** | `02_silver_transform` |
# MAGIC
# MAGIC **Fuentes que se descargan** (definidas en `digesett_etl/sources.py`):
# MAGIC
# MAGIC | Clave | Conjunto de datos en el portal | Contenido |
# MAGIC |---|---|---|
# MAGIC | `infracciones` | Infracciones de Tránsito, DIGESETT, 2018 – actualidad | Infracciones por tipo y mes |
# MAGIC | `fallecimientos_meses` | Fallecimientos según meses | Fallecimientos por mes |
# MAGIC | `fallecimientos_transporte` | Fallecidos según medio de transporte | Fallecimientos por año y vehículo |
# MAGIC | `fallecimientos_provincias` | Fallecimientos según provincias | Fallecimientos por año y provincia |
# MAGIC
# MAGIC **Decisiones de diseño**
# MAGIC - **El recurso se busca por nombre, no por URL fija.** La DIGESETT ha cambiado el nombre del archivo entre publicaciones
# MAGIC   (por ejemplo, `...2018-2026.xlsx` pasó a `...2018-2026-1.xlsx`); la API devuelve siempre el enlace vigente.
# MAGIC - **El cambio se detecta con el hash SHA-256 del archivo.** El campo `last_modified` del portal suele venir vacío,
# MAGIC   así que la fecha no sirve. Si el hash es distinto al de la última descarga, el archivo es nuevo (`is_new = true`).
# MAGIC - **Se guarda todo, cambie o no.** El volumen conserva cada versión descargada: si la DIGESETT corrige un mes,
# MAGIC   queda la evidencia de qué decía antes.

# COMMAND ----------

# MAGIC %pip install openpyxl==3.1.5 --quiet

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Crear el catálogo, los esquemas, el volumen y el registro (solo la primera vez)
# MAGIC `metadata.extraction_register` es la bitácora de descargas: una fila por archivo y por ejecución.

# COMMAND ----------

from datetime import datetime, timezone

from pyspark.sql import Row

from digesett_etl import run

spark.sql(f"CREATE CATALOG IF NOT EXISTS {CATALOG} COMMENT 'DIGESETT Road Safety Intelligence: infracciones y fallecimientos de tránsito en RD'")
for schema, comment in [
    ("bronze", "Archivos de la DIGESETT tal como se publican en datos.gob.do"),
    ("silver", "Infracciones y fallecimientos limpios, en formato largo y mapeados al catálogo de 106 tipos"),
    ("gold", "Última carga aprobada por la compuerta de calidad, lista para la web y Power BI"),
    ("metadata", "Registro de extracciones"),
    ("quality", "Resultado de la compuerta de calidad por ejecución"),
]:
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{schema} COMMENT '{comment}'")
spark.sql(f"CREATE VOLUME IF NOT EXISTS {BRONZE}.raw_files COMMENT 'Cada versión descargada de los Excel, por fecha'")
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {REGISTER} (
  ingested_at      TIMESTAMP COMMENT 'Momento de la descarga (UTC)',
  source           STRING    COMMENT 'Clave de la fuente en digesett_etl/sources.py',
  dataset          STRING    COMMENT 'Conjunto de datos en datos.gob.do',
  dataset_modified STRING    COMMENT 'Fecha de modificación del conjunto según el portal',
  resource_name    STRING    COMMENT 'Nombre del recurso en el portal',
  url              STRING    COMMENT 'Enlace de descarga usado',
  sha256           STRING    COMMENT 'Huella del archivo descargado',
  size_bytes       BIGINT    COMMENT 'Tamaño del archivo',
  volume_path      STRING    COMMENT 'Ruta del archivo guardado en el volumen bronze.raw_files',
  is_new           BOOLEAN   COMMENT 'true si el hash cambió respecto a la descarga anterior'
) COMMENT 'Bitácora de archivos descargados de datos.gob.do (capa bronce)'
""")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Hash de la última descarga de cada fuente
# MAGIC `max_by(sha256, ingested_at)` devuelve el hash de la fila más reciente de cada fuente. En la primera ejecución
# MAGIC la tabla está vacía y todas las fuentes cuentan como nuevas.

# COMMAND ----------

previous_hash = {
    r.source: r.sha256
    for r in spark.sql(f"""
        SELECT source, max_by(sha256, ingested_at) AS sha256
        FROM {REGISTER} GROUP BY source
    """).collect()
}
previous_hash

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Descargar y guardar
# MAGIC `run.extract()` consulta la API, elige el recurso `.xlsx` que coincide con cada fuente, lo descarga y comprueba que
# MAGIC de verdad sea un Excel (un `.xlsx` empieza con los bytes `PK`; una página de error no). Cada archivo se guarda con un
# MAGIC **nombre estable** dentro de una carpeta con la fecha del día.

# COMMAND ----------

last_path = {
    r.source: r.volume_path
    for r in spark.sql(f"SELECT source, max_by(volume_path, ingested_at) AS volume_path FROM {REGISTER} GROUP BY source").collect()
}

def last_copy(key):
    """Última versión guardada en el volumen, por si el sitio de la DIGESETT no responde."""
    p = last_path.get(key)
    if p and os.path.exists(p):
        with open(p, "rb") as fh:
            return fh.read()
    return None

raw = run.extract(fallback=last_copy)
now = datetime.now(timezone.utc)
rows = []
for key, f in raw.items():
    path = f"{VOLUME}/{now:%Y-%m-%d}/{f['stable_name']}"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(f["bytes"])
    rows.append(Row(
        ingested_at=now, source=key, dataset=f["dataset"], dataset_modified=f["dataset_modified"],
        resource_name=f["resource_name"], url=f["url"], sha256=f["sha256"], size_bytes=f["size"],
        volume_path=path, is_new=previous_hash.get(key) != f["sha256"],
    ))

spark.createDataFrame(rows).write.mode("append").saveAsTable(REGISTER)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Informar qué cambió
# MAGIC La lista de fuentes nuevas se pasa al último paso con **task values**: si no cambió nada, `04_publish` no publica.

# COMMAND ----------

changed = [r.source for r in rows if r.is_new]
print("Archivos nuevos o modificados:", changed or "ninguno")
dbutils.jobs.taskValues.set("changed", changed)

display(spark.table(REGISTER).orderBy("ingested_at", ascending=False).limit(8))
