# Databricks notebook source
# MAGIC %md
# MAGIC # _common · Configuración compartida del job
# MAGIC
# MAGIC Este notebook **no se ejecuta solo**: cada notebook del pipeline lo carga al inicio con `%run ./_common`.
# MAGIC Así los cuatro pasos usan los mismos parámetros y las mismas rutas.
# MAGIC
# MAGIC | Qué define | Valor por defecto | Para qué |
# MAGIC |---|---|---|
# MAGIC | `CATALOG` | `workspace` | Catálogo de Unity Catalog donde se crean las tablas |
# MAGIC | `SCHEMA` | `digesett` | Esquema del proyecto (bronce, plata y oro viven aquí) |
# MAGIC | `FQ` | `workspace.digesett` | Nombre completo para usar en SQL |
# MAGIC | `VOLUME` | `/Volumes/workspace/digesett/raw` | Volumen donde se guardan los archivos originales |
# MAGIC | `SCOPE` | `digesett` | Scope de secretos donde está `github_token` |
# MAGIC | `FORCE` | `false` | Si es `true`, publica aunque la fuente no haya cambiado |
# MAGIC
# MAGIC Los valores llegan como **parámetros del job** (`resources/digesett_pipeline.job.yml`); al abrir un notebook a mano
# MAGIC aparecen como *widgets* arriba de la página y se pueden cambiar para pruebas.

# COMMAND ----------

import os
import sys

# Parámetros del job (o widgets si el notebook se ejecuta a mano)
dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema", "digesett")
dbutils.widgets.text("secret_scope", "digesett")
dbutils.widgets.text("force_publish", "false")

CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
SCOPE = dbutils.widgets.get("secret_scope")
FORCE = dbutils.widgets.get("force_publish").lower() == "true"
FQ = f"{CATALOG}.{SCHEMA}"
VOLUME = f"/Volumes/{CATALOG}/{SCHEMA}/raw"

# COMMAND ----------

# MAGIC %md
# MAGIC ### Dónde está el código
# MAGIC La lógica no está escrita dentro de los notebooks: vive en el paquete `digesett_etl` (carpeta `pipeline/`
# MAGIC del repositorio), que el bundle sube al workspace junto con los notebooks. Esta celda agrega esa carpeta al
# MAGIC `sys.path` para poder hacer `from digesett_etl import ...`.
# MAGIC
# MAGIC **Por qué así:** el mismo paquete se prueba en local y en GitHub Actions sin Databricks, así que hay una sola
# MAGIC definición de cada regla (la misma que las consultas de Power Query del proyecto).

# COMMAND ----------

_nb = dbutils.notebook.entry_point.getDbutils().notebook().getContext().notebookPath().get()
PIPELINE_DIR = "/Workspace" + os.path.dirname(os.path.dirname(_nb))
if PIPELINE_DIR not in sys.path:
    sys.path.insert(0, PIPELINE_DIR)
print(f"Tablas en {FQ} · archivos en {VOLUME} · código en {PIPELINE_DIR}")
