# Databricks notebook source
# MAGIC %md
# MAGIC # _common · Configuración compartida del job
# MAGIC
# MAGIC Este notebook **no se ejecuta solo**: cada notebook del pipeline lo carga al inicio con `%run ./_common`.
# MAGIC Así los cuatro pasos usan los mismos parámetros y las mismas rutas.
# MAGIC
# MAGIC | Qué define | Valor por defecto | Para qué |
# MAGIC |---|---|---|
# MAGIC | `CATALOG` | `digesett_intelligence` | Catálogo del proyecto en Unity Catalog |
# MAGIC | `BRONZE`, `SILVER`, `GOLD` | `digesett_intelligence.bronze` … | Un esquema por capa de la arquitectura medallón |
# MAGIC | `METADATA` | `digesett_intelligence.metadata` | Registro de extracciones (qué se descargó y cuándo) |
# MAGIC | `QUALITY` | `digesett_intelligence.quality` | Resultado de la compuerta de calidad en cada ejecución |
# MAGIC | `VOLUME` | `/Volumes/digesett_intelligence/bronze/raw_files` | Volumen con los archivos originales |
# MAGIC | `SCOPE` | `digesett` | Scope de secretos donde está `github_token` |
# MAGIC | `FORCE` | `false` | Si es `true`, publica aunque la fuente no haya cambiado |
# MAGIC
# MAGIC Los valores llegan como **parámetros del job** (`resources/digesett_pipeline.job.yml`); al abrir un notebook a mano
# MAGIC aparecen como *widgets* arriba de la página y se pueden cambiar para pruebas.

# COMMAND ----------

import os
import sys

# Parámetros del job (o widgets si el notebook se ejecuta a mano)
dbutils.widgets.text("catalog", "digesett_intelligence")
dbutils.widgets.text("secret_scope", "digesett")
dbutils.widgets.text("force_publish", "false")

CATALOG = dbutils.widgets.get("catalog")
SCOPE = dbutils.widgets.get("secret_scope")
FORCE = dbutils.widgets.get("force_publish").lower() == "true"
BRONZE, SILVER, GOLD = f"{CATALOG}.bronze", f"{CATALOG}.silver", f"{CATALOG}.gold"
METADATA, QUALITY = f"{CATALOG}.metadata", f"{CATALOG}.quality"
VOLUME = f"/Volumes/{CATALOG}/bronze/raw_files"
REGISTER = f"{METADATA}.extraction_register"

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
print(f"Catálogo {CATALOG} · archivos en {VOLUME} · código en {PIPELINE_DIR}")
