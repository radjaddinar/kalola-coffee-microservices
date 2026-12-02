"""AI Recommendation Service: rekomendasi menu dari model statistik berversi.

Model dimuat dari berkas JSON (MODEL_PATH), bukan dari basis data layanan lain.
"""
import json
import os

from flask import Flask, jsonify, request

from kalola_common import ApiError, init_service

HERE = os.path.dirname(os.path.abspath(__file__))


def create_app(config=None):
    app = Flask(__name__)
    app.config.update(
        MODEL_PATH=os.getenv("MODEL_PATH", os.path.join(HERE, "models", "recommender-v1.json")),
        INTERNAL_TOKEN=os.getenv("INTERNAL_TOKEN"),
    )
    app.config.update(config or {})
    with open(app.config["MODEL_PATH"], encoding="utf-8") as f:
        model = json.load(f)
    app.extensions["model"] = model
    items, pop, assoc = model["items"], model["popularity"], model["associations"]

    _logger, metrics = init_service(app, "recommendation", version=model["model_version"],
                                    health_check=lambda: {"model": "UP"})

    def entry(menu_id, score, reason):
        meta = items.get(menu_id, {})
        return {"menu_id": menu_id, "name": meta.get("name"), "category": meta.get("category"),
                "score": round(score, 3), "reason": reason}

    def popular(limit, category=None, exclude=()):
        out = []
        for menu_id, p in pop.items():
            if menu_id in exclude or (category and items.get(menu_id, {}).get("category") != category):
                continue
            out.append(entry(menu_id, p, f"Populer: ada di {p:.0%} pesanan contoh"))
            if len(out) >= limit:
                break
        return out

    @app.get("/recommendations/v1/menu")
    def recommend():
        try:
            limit = max(1, min(int(request.args.get("limit", 5)), 10))
        except ValueError:
            raise ApiError(400, "VALIDATION_ERROR", "limit harus bilangan bulat 1-10")
        menu_id, category = request.args.get("menu_id"), request.args.get("category")
        strategy = "popularity"
        if menu_id:
            if menu_id not in items:
                strategy = "popularity_fallback"  # cold start
                result = popular(limit, exclude={menu_id})
            else:
                strategy = "association"
                anchor = items[menu_id]["name"]
                ranked = sorted(assoc.get(menu_id, {}).items(),
                                key=lambda kv: -kv[1]["confidence"] * kv[1]["lift"])
                result = [entry(b, s["confidence"] * s["lift"],
                                f"Sering dipesan bersama {anchor} "
                                f"(confidence {s['confidence']:.2f}, lift {s['lift']:.1f})")
                          for b, s in ranked[:limit]]
                if len(result) < limit:
                    result += popular(limit - len(result), exclude={menu_id, *[r["menu_id"] for r in result]})
        else:
            result = popular(limit, category=category)
        metrics.inc("recommendations_served_total", strategy=strategy)
        return jsonify({"model_version": model["model_version"], "strategy": strategy, "items": result})

    @app.get("/recommendations/v1/model")
    def model_info():
        return jsonify({k: model[k] for k in ("model_version", "trained_at", "method", "training_data",
                                              "params", "evaluation", "limitations")})

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5005")))
