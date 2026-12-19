# Airflow image with the crawler package installed.
# Build from the repository root:
#   docker build -f infra/airflow/Dockerfile -t crawler-airflow:local .
FROM apache/airflow:3.4.1

# Package metadata and code, installed like a normal Python package.
COPY --chown=airflow:0 pyproject.toml README.md /opt/crawler/
COPY --chown=airflow:0 src/ /opt/crawler/src/
RUN pip install --no-cache-dir /opt/crawler

# Source profiles and offline fixtures used by the DAG.
COPY --chown=airflow:0 configs/ /opt/crawler/configs/
COPY --chown=airflow:0 tests/fixtures/ /opt/crawler/fixtures/
