FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app
ENV PYTHONPATH=/app

EXPOSE 8002
CMD ["uvicorn", "services.resume_analysis.app:app", "--host", "0.0.0.0", "--port", "8002"]
