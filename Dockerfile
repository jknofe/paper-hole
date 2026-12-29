# syntax=docker/dockerfile:1
FROM node:26-trixie-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim-trixie AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils poppler-data \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install -r requirements.txt

FROM base AS test
COPY backend/requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
COPY backend/ ./
CMD ["sh", "-c", "ruff check && ruff format --check && pytest"]

FROM base AS runtime
RUN useradd --system --uid 10001 --no-create-home app \
    && install -d -o app -g app /data
COPY backend/paper_hole ./paper_hole
COPY --from=frontend /frontend/dist ./static
USER app
EXPOSE 8080
CMD ["uvicorn", "--factory", "paper_hole.api:app", "--host", "0.0.0.0", "--port", "8080"]
