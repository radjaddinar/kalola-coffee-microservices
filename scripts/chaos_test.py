"""Uji ketahanan ala Chaos Monkey (Tahap 3; MOD 3.5 design for failure, 6.2 kegagalan parsial).

Untuk setiap layanan (dan Redis): matikan -> jalankan probe lewat gateway ->
nyalakan lagi -> ukur waktu pulih. Setiap probe dinilai:
  - TIDAK terkait layanan yang mati  -> harus tetap 2xx dan tidak terdegradasi
  - TERKAIT layanan yang mati        -> harus gagal TERKENDALI: tidak ada 500,
    tidak menggantung > 3 detik, dan memakai 503 / fallback / pembatalan aman.

Pemakaian:
  python scripts/chaos_test.py                 # Docker Compose (bawaan)
  python scripts/chaos_test.py --mode local    # proses lokal dari run_local.sh
  python scripts/chaos_test.py -o reports/chaos.json
"""
import argparse
import json
import os
import subprocess
import sys
import time

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from demo_e2e import env_users  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GW = os.getenv("GATEWAY_URL", "http://localhost:8080")
TARGETS = ["catalog", "order", "payment", "notification", "recommendation", "redis"]
# layanan yang dibutuhkan agar probe berhasil PENUH (tanpa degradasi)
NEEDS = {
    "menu": {"catalog"},
    "home-summary": {"catalog", "recommendation", "order"},
    "create-order": {"catalog", "order", "payment"},
    "tracking": {"order", "payment", "notification"},
    "recommendations": {"recommendation"},
    "soap": {"catalog"},
}
SLOW_MS = 3000
S = requests.Session()
S.trust_env = False


def sh(cmd):
    subprocess.run(cmd, shell=True, cwd=ROOT, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop(mode, svc):
    if mode == "docker":
        sh(f"docker compose stop {svc}")
    elif svc == "redis":
        sh("redis-cli shutdown nosave")
    else:
        sh(f"./scripts/run_local.sh stop-svc {svc}")


def start(mode, svc):
    if mode == "docker":
        sh(f"docker compose start {svc}")
    elif svc == "redis":
        sh('redis-server --port 6379 --daemonize yes --save ""')
    else:
        sh(f"./scripts/run_local.sh start-svc {svc}")


def tokens():
    out = {}
    for role in ("customer", "admin"):
        u, p = env_users()[role]
        r = S.post(f"{GW}/api/v1/auth/token", json={"username": u, "password": p})
        out[role] = {"Authorization": "Bearer " + r.json()["access_token"]}
    return out


SOAP_ENV = ('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:k="urn:kalola:catalog:v1"><soap:Body><k:GetMenuItem><k:menuId>M-001</k:menuId>'
            '</k:GetMenuItem></soap:Body></soap:Envelope>')


def probe(name, H, order_id):
    """Kembalikan (ok_penuh, terkendali, kode, ms, catatan)."""
    t0 = time.perf_counter()
    try:
        if name == "menu":
            r = S.get(f"{GW}/api/v1/menu", timeout=10)
            full, note = r.status_code == 200, ""
        elif name == "home-summary":
            r = S.get(f"{GW}/api/v1/home-summary", headers=H, timeout=10)
            d = r.json() if r.status_code == 200 else {}
            full = r.status_code == 200 and not d.get("degraded")
            note = "degraded=" + ",".join(sorted(d.get("degraded", {}))) if d.get("degraded") else ""
            if d.get("recommendation_source") == "fallback":
                note += " (rekomendasi fallback)"
        elif name == "create-order":
            r = S.post(f"{GW}/api/v1/orders", headers=H, timeout=20,
                       json={"items": [{"menu_id": "M-007", "quantity": 1}]})
            d = r.json() if r.headers.get("Content-Type", "").startswith("application/json") else {}
            status = d.get("status") or (d.get("order") or {}).get("status")
            reason = d.get("failure_reason") or (d.get("order") or {}).get("failure_reason")
            full = r.status_code == 201 and status == "CONFIRMED"
            note = f"{status or ''} {reason or ''}".strip()
        elif name == "tracking":
            r = S.get(f"{GW}/api/v1/orders/{order_id}/tracking", headers=H, timeout=10)
            d = r.json() if r.status_code == 200 else {}
            full = r.status_code == 200 and not d.get("degraded")
            note = "degraded=" + ",".join(sorted(d.get("degraded", {}))) if d.get("degraded") else ""
        elif name == "recommendations":
            r = S.get(f"{GW}/api/v1/recommendations", headers=H, timeout=10)
            full, note = r.status_code == 200, ""
        else:  # soap
            r = S.post(f"{GW}/soap/catalog/v1", data=SOAP_ENV, headers={"Content-Type": "text/xml"}, timeout=10)
            full, note = r.status_code == 200, ""
        code = r.status_code
    except requests.RequestException as exc:
        code, full, note = 0, False, type(exc).__name__
    ms = (time.perf_counter() - t0) * 1000
    controlled = code not in (0, 500, 502) and ms < SLOW_MS
    if name == "soap" and code == 500:
        controlled = False
    return full, controlled, code, round(ms), note


def wait_recovered(H, order_id, svc, timeout=60):
    t0 = time.time()
    names = [n for n, needs in NEEDS.items() if svc in needs] or ["menu"]
    while time.time() - t0 < timeout:
        if all(probe(n, H, order_id)[0] for n in names):
            return round(time.time() - t0, 1)
        time.sleep(1)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["docker", "local"], default="docker")
    ap.add_argument("--repeat", type=int, default=3, help="pengulangan setiap probe")
    ap.add_argument("--targets", default=",".join(TARGETS))
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    tok = tokens()
    H = tok["customer"]
    # stok besar untuk menu uji agar probe pesanan tidak gagal karena stok habis
    S.patch(f"{GW}/api/v1/menu/M-007", headers=tok["admin"], json={"stock": 100000})
    order_id = S.post(f"{GW}/api/v1/orders", headers=H, json={"items": [{"menu_id": "M-007", "quantity": 1}]}
                      ).json()["order_id"]
    baseline = {n: probe(n, H, order_id) for n in NEEDS}
    print("baseline:", {n: v[2] for n, v in baseline.items()}, flush=True)

    rows, all_ok = [], True
    for svc in a.targets.split(","):
        stop(a.mode, svc)
        time.sleep(2)
        outage_order = None
        if svc == "redis":
            # pesanan dibuat SAAT broker mati; notifikasinya harus tetap sampai setelah pulih (outbox)
            outage_order = S.post(f"{GW}/api/v1/orders", headers=H,
                                  json={"items": [{"menu_id": "M-007", "quantity": 1}]}).json()
        for name, needs in NEEDS.items():
            results = [probe(name, H, order_id) for _ in range(a.repeat)]
            related = svc in needs
            full = all(r[0] for r in results)
            controlled = all(r[1] for r in results)
            verdict = (full or controlled) if related else full
            # Redis mati tidak boleh memengaruhi fungsi mana pun secara sinkron
            if svc == "redis":
                verdict = full
            all_ok &= verdict
            row = {"stopped": svc, "probe": name, "related": related, "codes": [r[2] for r in results],
                   "ms": [r[3] for r in results], "note": results[-1][4],
                   "result": "OK" if full else ("TERKENDALI" if controlled else "GAGAL"), "pass": verdict}
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        start(a.mode, svc)
        rec = wait_recovered(H, order_id, svc)
        extra = {}
        if svc == "redis":
            oid, t0, got = outage_order.get("order_id"), time.time(), []
            while time.time() - t0 < 30:
                got = S.get(f"{GW}/api/v1/orders/{oid}/tracking", headers=H).json()["notifications"]
                if len(got) >= 3:
                    break
                time.sleep(1)
            ok = outage_order.get("status") == "CONFIRMED" and len(got) >= 3
            all_ok &= ok
            extra = {"order_during_outage": outage_order.get("status"),
                     "notifications_delivered_after_recovery": [n["event_type"] for n in got],
                     "delivery_delay_s": round(time.time() - t0, 1), "pass": ok}
        rec_row = {"stopped": svc, "recovered_after_s": rec, **extra}
        rows.append(rec_row)
        all_ok &= rec is not None
        print(json.dumps(rec_row), flush=True)
        time.sleep(1)
    print(f"\nHASIL: {'SEMUA LULUS' if all_ok else 'ADA YANG GAGAL'}")
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump({"mode": a.mode, "baseline": baseline, "rows": rows, "all_pass": all_ok}, f, indent=1)
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
