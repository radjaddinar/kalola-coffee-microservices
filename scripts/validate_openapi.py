"""Validasi kontrak OpenAPI dan deteksi drift antara kontrak dan kode.

1. Setiap openapi.yaml harus valid menurut spesifikasi OpenAPI 3.0.
2. Setiap rute Flask (selain /health, /metrics) harus tercantum di kontrak,
   dan setiap jalur di kontrak harus ada di kode.
"""
import importlib.util
import os
import re
import sys
import tempfile

import yaml
from openapi_spec_validator import validate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "common"))
SERVICES = ["services/catalog", "services/order", "services/payment", "services/notification",
            "services/recommendation", "gateway"]


def load_app(rel, tmp):
    os.environ.setdefault("JWT_SECRET", "validate-only")
    for name in ("CATALOG", "ORDER", "PAYMENT", "NOTIFICATION"):
        os.environ[f"{name}_DB"] = os.path.join(tmp, f"{name.lower()}.db")
    svc_dir = os.path.join(ROOT, rel)
    sys.path.insert(0, svc_dir)  # modul pendamping app.py (mis. soap_adapter)
    try:
        spec = importlib.util.spec_from_file_location(f"svc_{os.path.basename(rel)}", os.path.join(svc_dir, "app.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.create_app()
    finally:
        sys.path.remove(svc_dir)


def main():
    ok = True
    with tempfile.TemporaryDirectory() as tmp:
        for rel in SERVICES:
            with open(os.path.join(ROOT, rel, "openapi.yaml"), encoding="utf-8") as f:
                spec = yaml.safe_load(f)
            validate(spec)
            documented = {(p, m.upper()) for p, ops in spec["paths"].items() for m in ops if m != "parameters"}
            app = load_app(rel, tmp)
            implemented = set()
            for rule in app.url_map.iter_rules():
                if rule.rule in ("/health", "/metrics", "/static/<path:filename>"):
                    continue
                path = re.sub(r"<(?:[^:>]+:)?([^>]+)>", r"{\1}", rule.rule)
                path = re.sub(r"\{[^}]+\}", "{x}", path)
                for m in rule.methods - {"HEAD", "OPTIONS"}:
                    implemented.add((path, m))
            documented = {(re.sub(r"\{[^}]+\}", "{x}", p), m) for p, m in documented}
            missing, extra = implemented - documented, documented - implemented
            status = "OK" if not (missing or extra) else "DRIFT"
            ok &= status == "OK"
            print(f"{rel:28s} {spec['info']['version']:6s} {len(documented):2d} operasi  {status}")
            for p, m in sorted(missing):
                print(f"    belum didokumentasikan: {m} {p}")
            for p, m in sorted(extra):
                print(f"    ada di kontrak tetapi tidak di kode: {m} {p}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
