"""Membuat DATA PESANAN SINTETIS untuk melatih model rekomendasi.

Data ini BUKAN data penjualan Kalola. Pola pasangan (kopi + snack, gyu-don +
teh, dst.) adalah asumsi kelompok untuk prototipe, sehingga model hanya
belajar kembali asumsi tersebut. Lihat bagian keterbatasan di README.
"""
import csv
import json
import os
import random

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 42
N_ORDERS = 600

# pasangan yang diasumsikan sering dibeli bersama: (item_a, item_b, peluang)
PAIRS = [
    ("M-001", "M-016", 0.45), ("M-002", "M-019", 0.40), ("M-007", "M-017", 0.35),
    ("M-014", "M-026", 0.50), ("M-015", "M-025", 0.45), ("M-010", "M-027", 0.40),
    ("M-012", "M-009", 0.35), ("M-018", "M-005", 0.30), ("M-020", "M-019", 0.30),
]
# bobot popularitas dasar (asumsi): seri kopi paling laku
WEIGHTS = {f"M-{i:03d}": w for i, w in zip(range(1, 29), [
    9, 10, 6, 7, 6, 5, 8, 6, 7, 5, 4, 5, 4, 4, 3, 5, 4, 3, 6, 4, 3, 3, 2, 3, 4, 4, 3, 2])}


def main():
    rnd = random.Random(SEED)
    seed = os.path.join(HERE, "..", "..", "catalog", "seed_menu.json")
    with open(seed, encoding="utf-8") as f:
        menu = {m["id"]: m for m in json.load(f)["items"]}
    ids, weights = list(WEIGHTS), list(WEIGHTS.values())
    rows = []
    for n in range(1, N_ORDERS + 1):
        basket = {rnd.choices(ids, weights)[0]}
        for a, b, p in PAIRS:
            if a in basket and rnd.random() < p:
                basket.add(b)
        if rnd.random() < 0.35:
            basket.add(rnd.choices(ids, weights)[0])
        for item in sorted(basket):
            rows.append({"order_id": f"S-{n:04d}", "menu_id": item, "name": menu[item]["name"],
                         "category": menu[item]["category"]})
    path = os.path.join(HERE, "sample_orders.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["order_id", "menu_id", "name", "category"])
        w.writeheader()
        w.writerows(rows)
    print(f"{N_ORDERS} pesanan sintetis, {len(rows)} baris -> {path}")


if __name__ == "__main__":
    main()
