"""Melatih model rekomendasi ringan (statistik, tanpa pustaka ML berat).

Metode:
1. Popularitas: proporsi pesanan yang memuat suatu menu.
2. Asosiasi (market basket): untuk pasangan A->B dihitung support, confidence
   P(B|A), dan lift = confidence / P(B). Rekomendasi "sering dibeli bersama"
   diurutkan menurut confidence x lift dengan syarat jumlah kemunculan minimum.

Evaluasi: 80/20 split per pesanan. Untuk pesanan uji berisi >= 2 item, satu
item disembunyikan; diukur apakah item itu muncul di top-3 rekomendasi dari
item lain (hit rate@3), dibandingkan baseline popularitas.

Pemakaian: python train.py --version v1
"""
import argparse
import csv
import json
import os
import random
from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import permutations

HERE = os.path.dirname(os.path.abspath(__file__))
MIN_PAIR_COUNT = 5


def load_baskets(path):
    baskets, meta = defaultdict(set), {}
    with open(path, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            baskets[row["order_id"]].add(row["menu_id"])
            meta[row["menu_id"]] = {"name": row["name"], "category": row["category"]}
    return list(baskets.values()), meta


def fit(baskets):
    n = len(baskets)
    item_count, pair_count = Counter(), Counter()
    for b in baskets:
        item_count.update(b)
        pair_count.update(permutations(sorted(b), 2))
    popularity = {i: round(c / n, 4) for i, c in item_count.most_common()}
    assoc = defaultdict(dict)
    for (a, b), c in pair_count.items():
        if c < MIN_PAIR_COUNT:
            continue
        conf = c / item_count[a]
        lift = conf / (item_count[b] / n)
        if lift > 1.0:
            assoc[a][b] = {"count": c, "confidence": round(conf, 3), "lift": round(lift, 2)}
    return popularity, dict(assoc)


def recommend(popularity, assoc, anchor, k=3, exclude=()):
    cands = sorted(assoc.get(anchor, {}).items(), key=lambda kv: -kv[1]["confidence"] * kv[1]["lift"])
    out = [b for b, _ in cands if b not in exclude][:k]
    for item in popularity:  # isi sisa dengan item populer
        if len(out) >= k:
            break
        if item not in out and item not in exclude and item != anchor:
            out.append(item)
    return out


def evaluate(train, test, k=3):
    pop, assoc = fit(train)
    hits = base_hits = trials = 0
    rnd = random.Random(7)
    for b in test:
        if len(b) < 2:
            continue
        items = sorted(b)
        hidden = rnd.choice(items)
        anchor = rnd.choice([i for i in items if i != hidden])
        trials += 1
        hits += hidden in recommend(pop, assoc, anchor, k, exclude={anchor})
        base_hits += hidden in [i for i in pop if i != anchor][:k]
    return {"k": k, "trials": trials, "hit_rate": round(hits / max(trials, 1), 3),
            "baseline_popularity_hit_rate": round(base_hits / max(trials, 1), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="v1")
    ap.add_argument("--data", default=os.path.join(HERE, "data", "sample_orders.csv"))
    args = ap.parse_args()
    baskets, meta = load_baskets(args.data)
    rnd = random.Random(1)
    shuffled = baskets[:]
    rnd.shuffle(shuffled)
    cut = int(len(shuffled) * 0.8)
    metrics = evaluate(shuffled[:cut], shuffled[cut:])
    popularity, assoc = fit(baskets)  # model final dilatih pada seluruh data
    model = {
        "model_version": args.version,
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "method": "popularity + association rules (confidence x lift)",
        "training_data": {"source": os.path.basename(args.data), "orders": len(baskets),
                          "synthetic": True},
        "params": {"min_pair_count": MIN_PAIR_COUNT},
        "evaluation": metrics,
        "items": meta,
        "popularity": popularity,
        "associations": assoc,
        "limitations": [
            "Dilatih pada data pesanan sintetis, bukan data penjualan Kalola.",
            "Tidak personal: tidak memakai riwayat atau preferensi pelanggan.",
            "Tidak mengetahui stok; ketersediaan disaring oleh gateway lewat Catalog.",
            "Menu baru tidak punya data asosiasi (cold start) dan jatuh ke popularitas.",
        ],
    }
    out = os.path.join(HERE, "models", f"recommender-{args.version}.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, indent=1)
    print(json.dumps({"model": out, "evaluation": metrics, "rules": sum(len(v) for v in assoc.values())}))


if __name__ == "__main__":
    main()
