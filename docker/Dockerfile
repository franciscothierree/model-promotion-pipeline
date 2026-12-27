# syntax=docker/dockerfile:1
# Two images from one wheel:
#   serving  - FastAPI + mlflow-skinny + scikit-learn + skops
#   pipeline - serving plus full MLflow and Evidently (also runs the MLflow server)
# `pipeline` is built FROM `serving` and only adds a layer, so both ship the
# same feature code and the pair costs one image's worth of disk.

FROM python:3.12-slim-bookworm AS serving
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR=false \
    MLFLOW_DISABLE_AGENT_HINT=1
RUN useradd --uid 10001 --create-home mpp
WORKDIR /app
RUN --mount=from=ghcr.io/astral-sh/uv:0.14.0,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=README.md,target=README.md \
    --mount=type=bind,source=src,target=src \
    uv sync --frozen --no-dev --no-editable --extra serving
USER 10001
WORKDIR /home/mpp
EXPOSE 8080
CMD ["uvicorn", "--factory", "mpp.serving.app:create_app", "--host", "0.0.0.0", "--port", "8080"]

FROM serving AS pipeline
USER root
WORKDIR /app
RUN --mount=from=ghcr.io/astral-sh/uv:0.14.0,source=/uv,target=/usr/local/bin/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=README.md,target=README.md \
    --mount=type=bind,source=src,target=src \
    uv sync --frozen --no-dev --no-editable --extra serving --extra pipeline --extra server
USER 10001
WORKDIR /home/mpp
ENTRYPOINT ["python", "-m", "mpp.cli"]
CMD []
