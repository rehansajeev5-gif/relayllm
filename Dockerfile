FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py gateway.py providers.py ./
COPY static ./static
RUN useradd --create-home relay && mkdir /app/data && chown relay:relay /app/data
USER relay
ENV RELAY_DB=/app/data/relay.db
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s --start-period=10s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).close()"
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
