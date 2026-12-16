#!/usr/bin/env bash
# Menjalankan seluruh layanan TANPA Docker (untuk pengembangan/debug).
# Butuh: redis-server dan dependensi Python (pip install -r requirements-dev.txt).
# Pemakaian: ./scripts/run_local.sh start|stop
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="$ROOT/.run"
mkdir -p "$RUN"
[ -f "$ROOT/.env" ] && set -a && . "$ROOT/.env" && set +a
export PYTHONPATH="$ROOT/common" REDIS_URL="${REDIS_URL_LOCAL:-redis://localhost:6379/0}" START_WORKERS=1 PYTHONUNBUFFERED=1
export CATALOG_URL=http://localhost:5001 ORDER_URL=http://localhost:5002 PAYMENT_URL=http://localhost:5003 \
       NOTIFICATION_URL=http://localhost:5004 RECOMMENDATION_URL=http://localhost:5005

start_svc() { # nama dir port
  # gunicorn seperti di Docker (1 worker, 8 thread); fallback ke server Flask bila tidak ada
  if command -v gunicorn >/dev/null 2>&1; then
    (cd "$ROOT/$2"; nohup gunicorn --bind 0.0.0.0:$3 --workers 1 --threads 8 --timeout 30 "app:create_app()" \
      >"$RUN/$1.log" 2>&1 & echo $! >"$RUN/$1.pid")
  else
    (cd "$ROOT/$2"; PORT=$3 nohup python3 app.py >"$RUN/$1.log" 2>&1 & echo $! >"$RUN/$1.pid")
  fi
}

case "${1:-start}" in
  start)
    redis-cli ping >/dev/null 2>&1 || (redis-server --port 6379 --daemonize yes --save "" >/dev/null)
    export CATALOG_DB="$RUN/catalog.db" ORDER_DB="$RUN/order.db" PAYMENT_DB="$RUN/payment.db" \
           NOTIFICATION_DB="$RUN/notification.db"
    start_svc catalog services/catalog 5001
    start_svc order services/order 5002
    start_svc payment services/payment 5003
    start_svc notification services/notification 5004
    start_svc recommendation services/recommendation 5005
    start_svc gateway gateway 8080
    sleep 2; echo "Gateway: http://localhost:8080  (log di $RUN/*.log)";;
  stop)
    for f in "$RUN"/*.pid; do [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; done;;
  stop-svc)   # matikan satu layanan, mis. ./scripts/run_local.sh stop-svc payment
    kill "$(cat "$RUN/$2.pid")" 2>/dev/null || true; rm -f "$RUN/$2.pid";;
  start-svc)  # nyalakan lagi satu layanan
    export CATALOG_DB="$RUN/catalog.db" ORDER_DB="$RUN/order.db" PAYMENT_DB="$RUN/payment.db" \
           NOTIFICATION_DB="$RUN/notification.db"
    case "$2" in
      catalog) start_svc catalog services/catalog 5001;; order) start_svc order services/order 5002;;
      payment) start_svc payment services/payment 5003;; notification) start_svc notification services/notification 5004;;
      recommendation) start_svc recommendation services/recommendation 5005;; gateway) start_svc gateway gateway 8080;;
    esac;;
  *) echo "pakai: $0 start|stop|stop-svc <layanan>|start-svc <layanan>"; exit 1;;
esac
