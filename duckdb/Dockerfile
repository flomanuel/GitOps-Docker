# DuckDB with the Quack server extension. Bump DUCKDB_VERSION and the image tag in compose.yaml together.
# Newer DuckDB versions may upgrade the storage format of the attached files: back them up first.
FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ARG DUCKDB_VERSION=2.0.1

ENV PYTHONUNBUFFERED=1 \
    HOME=/tmp

RUN python -m pip install --no-cache-dir --only-binary=:all: "duckdb==${DUCKDB_VERSION}"

# Baked in so start-up needs no internet. Owned by the runtime user, so clients can still
# INSTALL further signed extensions (they last until the container is recreated).
RUN mkdir -p /opt/duckdb/extensions \
    && python -c "import duckdb; c = duckdb.connect(config={'extension_directory': '/opt/duckdb/extensions'}); [c.install_extension(e) for e in ('quack', 'httpfs')]" \
    && chown -R 1000:1000 /opt/duckdb/extensions

COPY server.py healthcheck.py /opt/duckdb/

# UID 1000 is admin on debian-01, so files copied in with scp stay writable for the server.
USER 1000:1000
EXPOSE 9494
CMD ["python", "/opt/duckdb/server.py"]
