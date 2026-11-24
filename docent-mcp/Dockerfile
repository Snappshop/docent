ARG BASE_IMAGE=docker.io/library/python:3.11-slim-bookworm
FROM ${BASE_IMAGE}

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml ./
COPY docent_mcp/ docent_mcp/
RUN pip install --no-cache-dir . && python -m compileall -q docent_mcp

USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["docent-mcp"]
