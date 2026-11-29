# Databricks notebook source
# MAGIC %md
# MAGIC # 04 · Publicación en GitHub
# MAGIC
# MAGIC **Objetivo:** llevar la carga aprobada a la web pública, o avisar si quedó bloqueada.
# MAGIC
# MAGIC | | |
# MAGIC |---|---|
# MAGIC | **Entrada** | Tablas de oro, archivos del volumen `bronze.raw_files` y los *task values* de los pasos 01 y 03 |
# MAGIC | **Salida** | Un commit en cada repositorio, o un *issue* en el repositorio del proyecto |
# MAGIC
# MAGIC **Qué hace según el caso**
# MAGIC
# MAGIC | Calidad | ¿Cambió la fuente? | Acción |
# MAGIC |---|---|---|
# MAGIC | Bloqueada | — | Abre un *issue* con las reglas que fallaron y termina con error (el job queda en rojo) |
# MAGIC | Aprobada | No | Termina sin publicar |
# MAGIC | Aprobada | Sí (o `force_publish = true`) | Sube los archivos que cambiaron en un solo commit por repositorio |
# MAGIC
# MAGIC **Archivos que publica**
# MAGIC
# MAGIC | Repositorio | Archivos |
# MAGIC |---|---|
# MAGIC | `digesett-road-safety-intelligence` | `data/raw/*.xlsx` (copia de la fuente), `data/validation/*.csv`, `data/gold/*.csv`, `web/data.json`, `data/pipeline/last_run.json` |
# MAGIC | `stanly06.github.io` | `digesett/data.json` |
# MAGIC
# MAGIC Al recibir el commit, **GitHub Actions** vuelve a correr la prueba de calidad de la web (14,000+ comprobaciones) y
# MAGIC **GitHub Pages** publica la web actualizada. Power BI toma los mismos archivos de `data/raw` al pulsar *Actualizar*.
# MAGIC
# MAGIC **Seguridad:** el token de GitHub vive en el scope de secretos `digesett` (clave `github_token`) y se lee con
# MAGIC `dbutils.secrets.get`; nunca está en el código ni se imprime. Es un token *fine-grained* limitado a estos dos
# MAGIC repositorios y a «Contents: read and write» (más «Issues: read and write» para los avisos).

# COMMAND ----------

# MAGIC %pip install openpyxl==3.1.5 --quiet

# COMMAND ----------

# MAGIC %run ./_common

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. Resultado de los pasos anteriores

# COMMAND ----------

import json

import pandas as pd

from digesett_etl import run
from digesett_etl.gold import GitHub
from digesett_etl.sources import SOURCES

report = json.loads(dbutils.jobs.taskValues.get("gold_quality", "report", debugValue="{}"))
passed = dbutils.jobs.taskValues.get("gold_quality", "passed", debugValue=False)
changed = dbutils.jobs.taskValues.get("bronze_ingest", "changed", debugValue=[])
print(f"Calidad aprobada: {passed} · fuentes nuevas: {changed or 'ninguna'} · forzar: {FORCE}")

token = dbutils.secrets.get(SCOPE, "github_token")
import re
_t = token.strip()
if not re.fullmatch(r"(github_pat_|ghp_)[A-Za-z0-9_]+", _t):
    # Diagnóstico sin revelar el token: longitud, prefijo y tipos de caracteres raros
    raros = sorted({f"U+{ord(ch):04X}" for ch in _t if not (ch.isascii() and (ch.isalnum() or ch == "_"))})
    raise ValueError(f"El secreto github_token no tiene formato de token de GitHub (longitud {len(_t)}, "
                     f"empieza con '{_t[:4]}', caracteres no válidos: {raros[:10]}). Vuelve a guardarlo.")
AUTHOR = {"name": "Stanly06", "email": "sffernandez06@gmail.com"}
project = GitHub(token, "Stanly06/digesett-road-safety-intelligence")
portfolio = GitHub(token, "Stanly06/Stanly06.github.io")
for gh in (project, portfolio):  # verifica el token antes de tocar nada
    gh._j("GET", "")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Si la calidad falló: abrir un *issue* y detener

# COMMAND ----------

if not passed:
    body = "La carga semanal quedó bloqueada por la compuerta de calidad y no se publicó nada.\n\n" + "\n".join(
        f"- **{i['severity']}** `{i['code']}`: {i['message']}" for i in report.get("issues", []))
    n = project.open_issue(f"Pipeline: carga bloqueada ({report.get('violations_last_month')})", body)
    raise Exception(f"Calidad no aprobada; se abrió el issue #{n}. No se publicó nada.")

if not changed and not FORCE:
    dbutils.notebook.exit("Sin archivos nuevos en la fuente: nada que publicar.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. Armar los archivos de oro
# MAGIC Se reconstruyen desde las tablas de oro (lo aprobado) y los archivos originales del volumen.
# MAGIC `run.build_outputs` produce exactamente el mismo formato que la web y las pruebas esperan.

# COMMAND ----------

latest = {
    r.source: r.f
    for r in spark.sql(f"""
        SELECT source, max_by(struct(volume_path, url, sha256), ingested_at) AS f
        FROM {REGISTER} GROUP BY source
    """).collect()
}
stable = {s.key: s.stable_name for s in SOURCES}
raw = {k: {"bytes": open(f.volume_path, "rb").read(), "url": f.url, "sha256": f.sha256, "stable_name": stable[k]}
       for k, f in latest.items()}

silver = {
    "fact": spark.table(f"{GOLD}.fact_traffic_violations").toPandas(),
    "fat": spark.table(f"{GOLD}.fact_road_fatalities").toPandas(),
    "fat_transport": spark.table(f"{GOLD}.fatalities_by_transport").toPandas(),
    "fat_province": spark.table(f"{GOLD}.fatalities_by_province").toPandas(),
}
for k in ("fact", "fat"):
    silver[k]["MonthStartDate"] = pd.to_datetime(silver[k].MonthStartDate)
silver["fact"] = silver["fact"].sort_values(["MonthStartDate", "InfractionID"]).reset_index(drop=True)
silver["fat"] = silver["fat"].sort_values("MonthStartDate").reset_index(drop=True)

project_files, portfolio_files = run.build_outputs(raw, silver, run.load_reference(), report)
print("Archivos preparados:", sorted(project_files) + sorted(portfolio_files))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. Publicar
# MAGIC `GitHub.commit` compara cada archivo con el que ya está en el repositorio y sube solo los que cambiaron,
# MAGIC en un único commit firmado como Stanly06.

# COMMAND ----------

msg = f"Data update: violations to {report['violations_last_month']}, fatalities to {report['fatalities_last_month']}"
sha_project = project.commit(project_files, msg, AUTHOR)
sha_portfolio = portfolio.commit(portfolio_files, "DIGESETT web report: " + msg[0].lower() + msg[1:], AUTHOR)
print("Proyecto:", sha_project or "sin cambios", "| Portafolio:", sha_portfolio or "sin cambios")
