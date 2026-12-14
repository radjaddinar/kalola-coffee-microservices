"""Skenario demo ujung ke ujung lewat gateway (dipakai untuk demo Checkpoint 2).

Pemakaian:
  python scripts/demo_e2e.py                 # skenario normal (1-7, termasuk SOAP)
  python scripts/demo_e2e.py --payment-down  # jalankan SETELAH: docker compose stop payment
  python scripts/demo_e2e.py --reco-down     # jalankan SETELAH: docker compose stop recommendation

Kredensial dibaca dari .env (DEMO_USERS), tidak ditulis di kode.
"""
import argparse
import json
import os
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GW = os.getenv("GATEWAY_URL", "http://localhost:8080")
S = requests.Session()
S.trust_env = False
RESULTS = []


def env_users():
    raw = os.getenv("DEMO_USERS")
    if not raw and os.path.exists(os.path.join(ROOT, ".env")):
        for line in open(os.path.join(ROOT, ".env"), encoding="utf-8"):
            if line.startswith("DEMO_USERS="):
                raw = line.split("=", 1)[1].strip()
    return {p.split(":")[2]: (p.split(":")[0], p.split(":")[1]) for p in (raw or "").split(",") if p}


def check(name, cond, detail=""):
    RESULTS.append(cond)
    print(f"  [{'LULUS' if cond else 'GAGAL'}] {name}" + (f"  -> {detail}" if detail else ""))


def login(role):
    user, pwd = env_users()[role]
    r = S.post(f"{GW}/api/v1/auth/token", json={"username": user, "password": pwd})
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def stock(menu_id):
    return S.get(f"{GW}/api/v1/menu/{menu_id}").json()["stock"]


def order(h, items, simulate="success"):
    r = S.post(f"{GW}/api/v1/orders", headers=h,
               json={"items": items, "customer_note": "less sugar", "payment": {"simulate": simulate}})
    return r


def normal():
    cust = login("customer")
    print("\n1) Endpoint komposit /home-summary (tanpa login)")
    hs = S.get(f"{GW}/api/v1/home-summary").json()
    check("menu per kategori tersedia", len(hs["menu_by_category"]) >= 6, f"{len(hs['menu_by_category'])} kategori")
    check("rekomendasi dari model AI", hs["recommendation_source"].startswith("model"), hs["recommendation_source"])

    print("\n2) Pesanan sukses (Saga: reservasi -> bayar -> commit)")
    s0 = stock("M-001")
    r = order(cust, [{"menu_id": "M-001", "quantity": 2}, {"menu_id": "M-016", "quantity": 1}])
    o = r.json()
    trace = r.headers.get("X-Trace-Id")
    check("status CONFIRMED", o.get("status") == "CONFIRMED", f"{o.get('order_id')} total Rp{o.get('total')}")
    check("stok M-001 berkurang 2", stock("M-001") == s0 - 2)
    print(f"     trace_id untuk ditelusuri di log: {trace}")
    time.sleep(3)
    tr = S.get(f"{GW}/api/v1/orders/{o['order_id']}/tracking", headers=cust).json()
    check("tracking: pembayaran SUCCESS", (tr.get("payment") or {}).get("status") == "SUCCESS")
    check("notifikasi terkirim lewat event", len(tr["notifications"]) >= 2,
          ", ".join(n["event_type"] for n in tr["notifications"]))

    print("\n3) Pembayaran gagal -> compensating transaction (stok dikembalikan)")
    s0 = stock("M-014")
    o = order(cust, [{"menu_id": "M-014", "quantity": 1}], simulate="fail").json()
    check("status CANCELLED", o.get("status") == "CANCELLED", o.get("failure_reason"))
    check("stok M-014 kembali seperti semula", stock("M-014") == s0, f"stok {s0}")
    check("riwayat status lengkap", [h["status"] for h in o["history"]] ==
          ["PENDING", "STOCK_RESERVED", "PAYMENT_PENDING", "CANCELLED"])

    print("\n4) Stok tidak cukup -> ditolak sebelum pembayaran")
    r = order(cust, [{"menu_id": "M-015", "quantity": 20}])
    check("HTTP 409 ITEMS_NOT_AVAILABLE", r.status_code == 409, r.json()["error"]["code"])

    print("\n5) Pembatalan pesanan terkonfirmasi -> refund + stok kembali")
    s0 = stock("M-007")
    o = order(cust, [{"menu_id": "M-007", "quantity": 1}]).json()
    c = S.post(f"{GW}/api/v1/orders/{o['order_id']}/cancel", headers=cust).json()
    pay = S.get(f"{GW}/api/v1/orders/{o['order_id']}/tracking", headers=cust).json()["payment"]
    check("pesanan CANCELLED_BY_CUSTOMER", c.get("failure_reason") == "CANCELLED_BY_CUSTOMER")
    check("pembayaran REFUNDED", pay["status"] == "REFUNDED")
    check("stok M-007 kembali", stock("M-007") == s0)

    print("\n6) Keamanan gateway")
    r = S.post(f"{GW}/api/v1/orders", json={"items": [{"menu_id": "M-001", "quantity": 1}]})
    check("tanpa token -> 401", r.status_code == 401)
    r = S.patch(f"{GW}/api/v1/menu/M-001", headers=cust, json={"price": 1})
    check("pelanggan ubah harga -> 403", r.status_code == 403)
    r = S.post(f"{GW}/api/v1/orders", headers={**cust, "X-User-Role": "admin"},
               json={"items": [{"menu_id": "M-001", "quantity": 1}]})
    check("header X-User-Role palsu diabaikan", r.status_code == 201 and r.json()["customer_id"] != "admin")
    soap_check()


def soap_check():
    print("\n7) Adaptor SOAP/WSDL (bonus) lewat gateway")
    r = S.get(f"{GW}/soap/catalog/v1?wsdl")
    check("WSDL tersedia", r.status_code == 200 and "CheckAvailability" in r.text)
    env = ('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" '
           'xmlns:k="urn:kalola:catalog:v1"><soap:Body><k:GetMenuItem><k:menuId>M-014</k:menuId>'
           '</k:GetMenuItem></soap:Body></soap:Envelope>')
    r = S.post(f"{GW}/soap/catalog/v1", data=env, headers={"Content-Type": "text/xml",
                                                           "SOAPAction": "urn:kalola:catalog:v1#GetMenuItem"})
    check("GetMenuItem M-014 -> Spicy Gyu-don", r.status_code == 200 and "Spicy Gyu-don" in r.text)


def payment_down():
    cust = login("customer")
    print("\n8) Payment mati: Saga memberi kompensasi, circuit breaker terbuka")
    s0 = stock("M-009")
    for i in range(4):
        t0 = time.time()
        o = order(cust, [{"menu_id": "M-009", "quantity": 1}]).json()
        print(f"     percobaan {i + 1}: {o.get('status')} {o.get('failure_reason')} "
              f"({(time.time() - t0) * 1000:.0f} ms)")
    check("pesanan dibatalkan dengan alasan PAYMENT_UNAVAILABLE", o.get("failure_reason") == "PAYMENT_UNAVAILABLE")
    check("stok M-009 tetap utuh (reservasi dilepas)", stock("M-009") == s0)
    hs = S.get(f"{GW}/api/v1/home-summary").json()
    check("fungsi lain tetap jalan: /home-summary", bool(hs["menu_by_category"]))
    admin = login("admin")
    sh = S.get(f"{GW}/api/v1/system/health", headers=admin).json()
    print("     " + json.dumps(sh["services"]))


def reco_down():
    print("\n9) Recommendation mati: gateway memakai fallback")
    t0 = time.time()
    hs = S.get(f"{GW}/api/v1/home-summary").json()
    check("recommendation_source = fallback", hs["recommendation_source"] == "fallback",
          f"{(time.time() - t0) * 1000:.0f} ms, degraded={list(hs['degraded'])}")
    check("menu tetap tampil", bool(hs["menu_by_category"]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--payment-down", action="store_true")
    ap.add_argument("--reco-down", action="store_true")
    a = ap.parse_args()
    if a.payment_down:
        payment_down()
    elif a.reco_down:
        reco_down()
    else:
        normal()
    print(f"\nRingkasan: {sum(RESULTS)}/{len(RESULTS)} pemeriksaan lulus")
    sys.exit(0 if all(RESULTS) else 1)
