FROM python:3.11.12-bookworm

RUN addgroup --system app \
    && adduser --system --ingroup app app

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app
RUN mkdir -p /app/data \
    && chown -R app:app /app
ENV PYTHONPATH=/app

USER app
EXPOSE 8103
CMD ["uvicorn", "services.verifier.app:app", "--host", "0.0.0.0", "--port", "8103"]
