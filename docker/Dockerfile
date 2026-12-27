# syntax=docker/dockerfile:1
# Two images from one wheel: `serving` (FastAPI + mlflow-skinny) and
# `pipeline` (full MLflow, Evidently; also runs the MLflow server).
# Both install the same `mpp` package, so feature code cannot differ.

FROM python:3.12-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./

FROM build AS serving-build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra serving
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --extra serving

FROM build AS pipeline-build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra pipeline --extra server
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --extra pipeline --extra server

FROM python:3.12-slim-bookworm AS runtime
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR=false
RUN useradd --uid 10001 --create-home mpp
WORKDIR /home/mpp
USER 10001

FROM runtime AS serving
COPY --from=serving-build /app/.venv /app/.venv
EXPOSE 8080
CMD ["uvicorn", "--factory", "mpp.serving.app:create_app", "--host", "0.0.0.0", "--port", "8080"]

FROM runtime AS pipeline
COPY --from=pipeline-build /app/.venv /app/.venv
ENTRYPOINT ["python", "-m", "mpp.cli"]
