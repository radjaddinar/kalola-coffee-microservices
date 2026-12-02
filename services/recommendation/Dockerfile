# Build context: root repositori (lihat docker-compose.yml)
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=5005
WORKDIR /app
COPY services/recommendation/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY common /opt/common
RUN pip install --no-cache-dir /opt/common
COPY services/recommendation/ ./
RUN useradd --create-home --uid 10001 appuser && mkdir -p /app/data && chown -R appuser /app/data
USER appuser
EXPOSE 5005
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://localhost:'+os.environ['PORT']+'/health')"
# 1 worker + thread: worker latar (outbox relay / konsumen event) tidak terduplikasi
CMD gunicorn --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 30 "app:create_app()"
