FROM python:3.11.12-bookworm

RUN addgroup --system app \
    && python -m pip install --no-cache-dir uv==0.9.5 \
    && adduser --system --ingroup app app

WORKDIR /app
COPY pyproject.toml uv.lock /app/
RUN uv sync --frozen --no-dev --extra matching --no-install-project

COPY . /app
RUN uv sync --frozen --no-dev --extra matching \
    && chown -R app:app /app
ENV PYTHONPATH=/app
ENV PATH="/app/.venv/bin:/root/.local/bin:${PATH}"

USER app
EXPOSE 8003
CMD ["uvicorn", "services.matching.app:app", "--host", "0.0.0.0", "--port", "8003"]
