FROM python:3.11.12-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends antiword \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir uv==0.9.5 \
    && addgroup --system app \
    && adduser --system --ingroup app app

WORKDIR /app
COPY pyproject.toml uv.lock /app/
RUN uv sync --frozen --no-dev --no-install-project

COPY . /app
RUN uv sync --frozen --no-dev \
    && mkdir -p /app/data \
    && chown -R app:app /app
ENV PYTHONPATH=/app
ENV PATH="/app/.venv/bin:/root/.local/bin:${PATH}"

USER app
EXPOSE 8000
CMD ["uvicorn", "services.orchestrator.app:app", "--host", "0.0.0.0", "--port", "8000"]
