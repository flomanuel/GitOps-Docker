# Update the pins, refresh constraints.txt and match the local image tag in compose.yaml.
# Back up Postgres before upgrades. Existing tracking schemas may need `mlflow db upgrade`.
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ARG MLFLOW_VERSION=3.18.0
ARG OIDC_AUTH_VERSION=11.7.1
ARG PSYCOPG2_VERSION=2.9.13
ARG BOTO3_VERSION=1.44.19

COPY constraints.txt /opt/mlflow/constraints.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: \
      --constraint /opt/mlflow/constraints.txt \
      "mlflow==${MLFLOW_VERSION}" "mlflow-oidc-auth[full]==${OIDC_AUTH_VERSION}" \
      "psycopg2-binary==${PSYCOPG2_VERSION}" "boto3==${BOTO3_VERSION}" \
    && python -m pip check

RUN useradd --create-home --uid 10001 --user-group mlflow
USER mlflow
WORKDIR /home/mlflow
EXPOSE 5000
