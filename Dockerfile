FROM node:20-alpine AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    AGENT_LIBRARY_DB=/app/data/library.sqlite3
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY --chown=10001:10001 agent_models.py api.py connection_models.py connections.py credential_store.py external_runtime.py library.py main.py orchestrator.py result_rendering.py specialists.py tool_catalog.py tool_execution.py tools.py workflows.py ./
COPY --from=frontend-build --chown=10001:10001 /build/frontend/dist /app/frontend/dist
RUN mkdir -p /app/data && chown 10001:10001 /app/data
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
