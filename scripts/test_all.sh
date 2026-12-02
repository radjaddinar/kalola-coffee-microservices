#!/usr/bin/env bash
# Menjalankan tes setiap layanan secara terpisah (setiap layanan punya modul app.py
# sendiri) dan mengukur cakupan tes. Dipakai lokal maupun oleh CI.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PYTHONPATH="$ROOT/common"
mkdir -p "$ROOT/reports"
status=0
for dir in common services/catalog services/order services/payment services/notification \
           services/recommendation gateway; do
  name=$(basename "$dir")
  echo "=================== $name ==================="
  cov="--cov=. --cov-config=$ROOT/.coveragerc"
  [ "$name" = common ] && cov="--cov=kalola_common"
  (cd "$ROOT/$dir" && python -m pytest -q -p no:cacheprovider $cov --cov-report=term \
      --junitxml="$ROOT/reports/junit-$name.xml" tests) | tee "$ROOT/reports/test-$name.txt" || status=1
  [ "${PIPESTATUS[0]}" -ne 0 ] && status=1
done
exit $status
