# Pipeline de datos · Databricks + GitHub

Mantiene la plataforma al día sin intervención manual: cada lunes revisa si la DIGESETT publicó datos nuevos en
[datos.gob.do](https://datos.gob.do); si los hay y pasan la compuerta de calidad, los publica en GitHub y la
[web](https://stanly06.github.io/digesett/) se actualiza sola.

```
datos.gob.do (API CKAN)
        │  01_bronze_ingest   descarga los .xlsx tal cual · detecta cambios por SHA-256
        ▼
bronze.raw_files + metadata.extraction_register   (catálogo digesett_intelligence)
        │  02_silver_transform despivotar · limpiar · mapear a 106 tipos
        ▼
silver.*                      infracciones por tipo y mes · fallecimientos por mes, vehículo y provincia
        │  03_gold_quality    compuerta de calidad contra lo ya publicado
        ▼
gold.* + quality.check_runs
        │  04_publish         commit en GitHub (o issue si la calidad falló)
        ▼
GitHub ── Actions (QA de la web) ── Pages (web del proyecto y del portafolio) ── Power BI (Actualizar)
```

## Contenido

| Ruta | Qué es |
|---|---|
| `digesett_etl/sources.py` | Fuentes en datos.gob.do, resolución del recurso vigente y descarga |
| `digesett_etl/transform.py` | Transformaciones (equivalentes a `powerquery/01`, `04` y `05a`) |
| `digesett_etl/quality.py` | Compuerta de calidad |
| `digesett_etl/gold.py` | Archivos de salida y publicación en GitHub (API Git Data) |
| `digesett_etl/run.py` | Orquestación; también se ejecuta en local sin Databricks |
| `notebooks/` | Los cuatro pasos del job, documentados celda por celda |
| `databricks.yml`, `resources/` | Bundle (Declarative Automation Bundle) con el job programado |

## Tablas en Unity Catalog (catálogo `digesett_intelligence`)

Misma organización que los proyectos MLB y RD Intelligence: un esquema por capa.

| Esquema | Objeto | Contenido |
|---|---|---|
| `bronze` | volumen `raw_files` | Cada versión descargada de los Excel, por fecha |
| `metadata` | `extraction_register` | Bitácora de descargas: fuente, URL, hash, ruta en el volumen, si cambió |
| `silver` | `traffic_violations` | Infracciones por tipo y mes (formato largo) |
| `silver` | `road_fatalities` | Fallecimientos por mes |
| `silver` | `fatalities_by_transport` | Fallecimientos por año y medio de transporte |
| `silver` | `fatalities_by_province` | Fallecimientos por año y provincia |
| `silver` | `unmapped_names` | Nombres sin mapear (debe estar vacía) |
| `gold` | `fact_*`, `fatalities_by_*`, `dim_infraction` | Última carga aprobada |
| `quality` | `check_runs` | Resultado de la compuerta en cada ejecución |

## Compuerta de calidad

Bloquean la publicación: nombres sin mapear, meses faltantes, un mes nuevo con total fuera de 0.3–3× la mediana de
12 meses, 10 o más tipos atípicos en un mes nuevo (columnas desplazadas) y filas publicadas que desaparecen.
Solo avisa: correcciones de meses ya publicados. Probada con el caso real de septiembre de 2026: la primera versión
habría quedado bloqueada (23 tipos atípicos); la versión corregida pasa con un aviso de 84 celdas revisadas.

## Ejecutar en local (sin Databricks)

```bash
pip install pandas openpyxl requests
cd pipeline
python -m digesett_etl.run --repo-root .. --dry-run --out ../pipeline_out
```

## Desplegar

```bash
# 1. Guardar el token de GitHub como secreto (fine-grained: estos 2 repos, Contents e Issues read/write)
databricks secrets create-scope digesett --profile <perfil>
databricks secrets put-secret digesett github_token --profile <perfil>     # lo pide sin mostrarlo

# 2. Validar, desplegar y correr
cd pipeline
databricks bundle validate --strict -t prod --profile <perfil>
databricks bundle deploy -t prod --profile <perfil>
databricks bundle run digesett_pipeline -t prod --profile <perfil>
```

El job corre cada lunes a las 7:15 a. m. (hora de Santo Domingo) en cómputo serverless.
