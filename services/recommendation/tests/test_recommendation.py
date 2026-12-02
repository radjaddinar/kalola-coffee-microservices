import os

import pytest

from app import HERE, create_app

H = {"X-Internal-Token": "t"}


@pytest.fixture
def c():
    return create_app({"INTERNAL_TOKEN": "t",
                       "MODEL_PATH": os.path.join(HERE, "models", "recommender-v1.json")}).test_client()


def test_default_is_popularity(c):
    d = c.get("/recommendations/v1/menu", headers=H).get_json()
    assert d["model_version"] == "v1" and d["strategy"] == "popularity" and len(d["items"]) == 5
    scores = [i["score"] for i in d["items"]]
    assert scores == sorted(scores, reverse=True)


def test_association_learned_from_data(c):
    d = c.get("/recommendations/v1/menu?menu_id=M-014&limit=3", headers=H).get_json()
    assert d["strategy"] == "association"
    assert d["items"][0]["menu_id"] == "M-026"  # Spicy Gyu-don -> Lemon Tea (pola data contoh)
    assert "Sering dipesan bersama" in d["items"][0]["reason"]


def test_category_filter(c):
    d = c.get("/recommendations/v1/menu?category=Tea Series", headers=H).get_json()
    assert d["items"] and all(i["category"] == "Tea Series" for i in d["items"])


def test_cold_start_falls_back(c):
    d = c.get("/recommendations/v1/menu?menu_id=M-NEW", headers=H).get_json()
    assert d["strategy"] == "popularity_fallback" and len(d["items"]) == 5


def test_limit_validation_and_model_info(c):
    assert c.get("/recommendations/v1/menu?limit=x", headers=H).status_code == 400
    assert len(c.get("/recommendations/v1/menu?limit=50", headers=H).get_json()["items"]) == 10
    info = c.get("/recommendations/v1/model", headers=H).get_json()
    assert info["training_data"]["synthetic"] is True and info["limitations"]
    assert info["evaluation"]["hit_rate"] > info["evaluation"]["baseline_popularity_hit_rate"]
    assert c.get("/health").get_json()["version"] == "v1"
