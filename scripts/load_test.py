"""Uji beban ringan dari gateway (Tahap 3, MOD 6.2: latensi bersifat aditif).

Mengirim N permintaan per skenario dengan K klien serentak, lalu mencetak
p50/p95/p99, rata-rata, throughput, dan tingkat galat dalam format JSON.

Pemakaian:
  python scripts/load_test.py                      # bawaan: 300 permintaan, 10 klien
  python scripts/load_test.py -n 500 -c 20 -o reports/load.json
  INTERNAL_TOKEN=... python scripts/load_test.py --direct-catalog http://localhost:5001

--direct-catalog mengukur Catalog tanpa gateway untuk melihat biaya satu
lompatan jaringan tambahan.
"""
import argparse
import concurrent.futures as cf
import json
import os
import statistics
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from demo_e2e import env_users  # noqa: E402

GW = os.getenv("GATEWAY_URL", "http://localhost:8080")


def percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def run(name, fn, n, conc):
    session_pool = [requests.Session() for _ in range(conc)]
    for s in session_pool:
        s.trust_env = False

    def one(i):
        s = session_pool[i % conc]
        t0 = time.perf_counter()
        try:
            r = fn(s, i)
            code = r.status_code
        except requests.RequestException:
            code = 0
        return (time.perf_counter() - t0) * 1000, code

    t_start = time.perf_counter()
    with cf.ThreadPoolExecutor(conc) as ex:
        res = list(ex.map(one, range(n)))
    wall = time.perf_counter() - t_start
    lat = sorted(x for x, _ in res)
    errors = sum(1 for _, c in res if c == 0 or c >= 500)
    out = {"scenario": name, "requests": n, "concurrency": conc,
           "p50_ms": round(percentile(lat, .50), 1), "p95_ms": round(percentile(lat, .95), 1),
           "p99_ms": round(percentile(lat, .99), 1), "mean_ms": round(statistics.mean(lat), 1),
           "max_ms": round(lat[-1], 1), "throughput_rps": round(n / wall, 1),
           "error_rate": round(errors / n, 4),
           "status_codes": {str(c): sum(1 for _, x in res if x == c) for c in sorted({c for _, c in res})}}
    print(json.dumps(out), flush=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=300, help="permintaan per skenario baca")
    ap.add_argument("-c", type=int, default=10, help="klien serentak")
    ap.add_argument("--orders", type=int, default=60, help="jumlah pesanan yang dibuat")
    ap.add_argument("--direct-catalog", help="URL Catalog langsung (butuh INTERNAL_TOKEN)")
    ap.add_argument("-o", "--out", help="simpan hasil JSON ke berkas")
    a = ap.parse_args()

    s = requests.Session()
    s.trust_env = False
    user, pwd = env_users()["customer"]
    tok = s.post(f"{GW}/api/v1/auth/token", json={"username": user, "password": pwd}).json()["access_token"]
    H = {"Authorization": f"Bearer {tok}"}
    # admin menambah stok menu uji agar uji pesanan tidak gagal karena stok habis
    adm_user, adm_pwd = env_users()["admin"]
    adm = s.post(f"{GW}/api/v1/auth/token", json={"username": adm_user, "password": adm_pwd}).json()["access_token"]
    s.patch(f"{GW}/api/v1/menu/M-007", headers={"Authorization": f"Bearer {adm}"}, json={"stock": 100000})
    order_items = [{"menu_id": "M-007", "quantity": 1}]
    first = s.post(f"{GW}/api/v1/orders", headers=H, json={"items": order_items}).json()
    order_id = first.get("order_id")

    results = [
        run("GET /api/v1/menu (gateway -> catalog)",
            lambda ss, i: ss.get(f"{GW}/api/v1/menu"), a.n, a.c),
        run("GET /api/v1/home-summary (komposit 3 layanan)",
            lambda ss, i: ss.get(f"{GW}/api/v1/home-summary", headers=H), a.n, a.c),
        run("GET /api/v1/orders/{id}/tracking (komposit 3 layanan)",
            lambda ss, i: ss.get(f"{GW}/api/v1/orders/{order_id}/tracking", headers=H), a.n, a.c),
        run("POST /api/v1/orders (Saga 3 langkah)",
            lambda ss, i: ss.post(f"{GW}/api/v1/orders", headers=H, json={"items": order_items}),
            a.orders, min(a.c, 5)),
    ]
    if a.direct_catalog:
        tok_int = os.environ["INTERNAL_TOKEN"]
        results.insert(1, run("GET /catalog/v1/menu (langsung, tanpa gateway)",
                              lambda ss, i: ss.get(f"{a.direct_catalog}/catalog/v1/menu",
                                                   headers={"X-Internal-Token": tok_int}), a.n, a.c))
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"gateway": GW, "results": results}, f, indent=1)


if __name__ == "__main__":
    main()
