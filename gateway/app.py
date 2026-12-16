"""API Gateway / Backend for Frontend (BFF) Kalola Coffee.

Tugas gateway dibatasi (ADR-004): perutean, autentikasi token (JWT HS256),
dan endpoint komposit. Gateway tidak menyimpan data bisnis dan tidak memuat
aturan bisnis; keputusan domain tetap di layanan pemiliknya.
"""
import hmac
import os
import time

import jwt
from flask import Flask, Response, g, jsonify, request

from kalola_common import ApiError, CircuitBreaker, CircuitOpenError, ServiceClient, UpstreamError, init_service

PUBLIC = {("GET", "/api/v1/menu"), ("GET", "/api/v1/menu/<menu_id>"), ("GET", "/api/v1/categories"),
          ("POST", "/api/v1/auth/token"), ("GET", "/api/v1/home-summary"),
          ("GET", "/soap/catalog/v1"), ("POST", "/soap/catalog/v1")}  # SOAP: baca katalog saja
SOAP_PUBLIC_PATH = "/soap/catalog/v1"


def parse_users(raw):
    """DEMO_USERS='user:password:role,user2:password2:role2' dari environment."""
    users = {}
    for part in filter(None, (raw or "").split(",")):
        name, pwd, role = part.strip().split(":")
        users[name] = {"password": pwd, "role": role}
    return users


def create_app(config=None):
    app = Flask(__name__)
    token = os.getenv("INTERNAL_TOKEN")
    app.config.update(
        JWT_SECRET=os.getenv("JWT_SECRET"),
        JWT_TTL=int(os.getenv("JWT_TTL_SECONDS", "3600")),
        USERS=parse_users(os.getenv("DEMO_USERS")),
        INTERNAL_TOKEN=None,  # gateway adalah pintu masuk publik
    )
    app.config.update(config or {})
    if not app.config["JWT_SECRET"]:
        raise RuntimeError("JWT_SECRET wajib diisi lewat environment (.env)")

    _logger, metrics = init_service(app, "gateway")
    timeout = float(os.getenv("HTTP_TIMEOUT", "2.0"))
    urls = {"catalog": "http://localhost:5001", "order": "http://localhost:5002",
            "payment": "http://localhost:5003", "notification": "http://localhost:5004",
            "recommendation": "http://localhost:5005"}
    for name, default in urls.items():
        app.config.setdefault(name.upper(), ServiceClient(
            name, os.getenv(f"{name.upper()}_URL", default),
            # Saga butuh beberapa panggilan berurutan, jadi timeout ke Order lebih longgar
            timeout=float(os.getenv("ORDER_TIMEOUT", "15")) if name == "order" else timeout,
            retries=0 if name == "order" else 2,  # POST pesanan tidak di-retry dari gateway
            breaker=CircuitBreaker(name, failure_threshold=3, reset_timeout=10),
            internal_token=token, metrics=metrics))
    svc = {n: app.config[n.upper()] for n in urls}

    # ------------------------------------------------------- autentikasi
    @app.before_request
    def authenticate():
        rule = request.url_rule.rule if request.url_rule else None
        g.user = None
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            try:
                g.user = jwt.decode(auth[7:], app.config["JWT_SECRET"], algorithms=["HS256"])
            except jwt.PyJWTError as exc:
                raise ApiError(401, "INVALID_TOKEN", f"Token tidak valid: {exc}")
        if rule and (request.method, rule) not in PUBLIC and rule not in ("/health", "/metrics") and not g.user:
            raise ApiError(401, "UNAUTHENTICATED", "Sertakan header Authorization: Bearer <token>")

    def require_role(role):
        if not g.user or g.user.get("role") != role:
            raise ApiError(403, "FORBIDDEN", f"Butuh peran {role}")

    def user_headers():
        # header identitas HANYA diisi gateway dari token; nilai dari klien diabaikan
        if not g.user:
            return {}
        return {"X-User-Id": g.user["sub"], "X-User-Role": g.user["role"]}

    def forward(name, method, path, **kw):
        try:
            r = svc[name].request(method, path, headers=user_headers(), **kw)
        except CircuitOpenError:
            raise ApiError(503, "SERVICE_UNAVAILABLE", f"Layanan {name} sementara tidak tersedia (circuit open)")
        except UpstreamError as exc:
            raise ApiError(503, "SERVICE_UNAVAILABLE", f"Layanan {name} tidak merespons", detail=str(exc))
        return jsonify(r.json()), r.status_code

    def try_json(name, path, **kw):
        """Untuk endpoint komposit: kembalikan (data, None) atau (None, alasan)."""
        try:
            r = svc[name].get(path, headers=user_headers(), **kw)
            if r.status_code >= 400:
                return None, f"HTTP {r.status_code}"
            return r.json(), None
        except CircuitOpenError:
            return None, "circuit open"
        except UpstreamError as exc:
            return None, str(exc)[:120]

    @app.post("/api/v1/auth/token")
    def issue_token():
        body = request.get_json(silent=True) or {}
        user = app.config["USERS"].get(body.get("username", ""))
        if not user or not hmac.compare_digest(user["password"], str(body.get("password", ""))):
            raise ApiError(401, "INVALID_CREDENTIALS", "Username atau password salah")
        now = int(time.time())
        claims = {"sub": body["username"], "role": user["role"], "iat": now, "exp": now + app.config["JWT_TTL"]}
        return jsonify({"access_token": jwt.encode(claims, app.config["JWT_SECRET"], algorithm="HS256"),
                        "token_type": "Bearer", "expires_in": app.config["JWT_TTL"], "role": user["role"]})

    # ------------------------------------------------------------ routing
    @app.get("/api/v1/menu")
    def menu():
        return forward("catalog", "GET", "/catalog/v1/menu", params=request.args.to_dict())

    @app.get("/api/v1/categories")
    def categories():
        return forward("catalog", "GET", "/catalog/v1/categories")

    @app.get("/api/v1/menu/<menu_id>")
    def menu_detail(menu_id):
        return forward("catalog", "GET", f"/catalog/v1/menu/{menu_id}")

    @app.post("/api/v1/menu")
    def menu_create():
        require_role("admin")
        return forward("catalog", "POST", "/catalog/v1/menu", json=request.get_json(silent=True))

    @app.patch("/api/v1/menu/<menu_id>")
    def menu_update(menu_id):
        require_role("admin")
        return forward("catalog", "PATCH", f"/catalog/v1/menu/{menu_id}", json=request.get_json(silent=True))

    @app.post("/api/v1/orders")
    def order_create():
        return forward("order", "POST", "/orders/v1/orders", json=request.get_json(silent=True), retry=False)

    @app.get("/api/v1/orders")
    def order_list():
        return forward("order", "GET", "/orders/v1/orders", params=request.args.to_dict())

    @app.get("/api/v1/orders/<order_id>")
    def order_get(order_id):
        return forward("order", "GET", f"/orders/v1/orders/{order_id}")

    @app.post("/api/v1/orders/<order_id>/cancel")
    def order_cancel(order_id):
        return forward("order", "POST", f"/orders/v1/orders/{order_id}/cancel", retry=False)

    @app.get("/api/v1/recommendations")
    def recommendations():
        return forward("recommendation", "GET", "/recommendations/v1/menu", params=request.args.to_dict())

    # ------------------------------------------------- adaptor SOAP (bonus)
    @app.route(SOAP_PUBLIC_PATH, methods=["GET", "POST"])
    def soap_catalog():
        """Meneruskan SOAP/WSDL ke Catalog apa adanya (gateway tidak mengurai XML)."""
        headers = {"X-Public-Base-Url": request.host_url, "X-Public-Path": SOAP_PUBLIC_PATH,
                   "Content-Type": request.headers.get("Content-Type", "text/xml; charset=utf-8")}
        if request.headers.get("SOAPAction"):
            headers["SOAPAction"] = request.headers["SOAPAction"]
        try:
            r = svc["catalog"].request(request.method, "/catalog/soap/v1", headers=headers,
                                       data=request.get_data() if request.method == "POST" else None,
                                       retry=request.method == "GET")
        except (CircuitOpenError, UpstreamError):
            return Response('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/'
                            'envelope/"><soap:Body><soap:Fault><faultcode>soap:Server</faultcode><faultstring>'
                            'Catalog sementara tidak tersedia</faultstring></soap:Fault></soap:Body></soap:Envelope>',
                            status=503, mimetype="text/xml")
        return Response(r.content, status=r.status_code, mimetype="text/xml")

    # ---------------------------------------------------- endpoint komposit
    @app.get("/api/v1/home-summary")
    def home_summary():
        """Halaman beranda: menu per kategori + rekomendasi yang tersedia + pesanan terakhir.
        Bila satu layanan mati, bagian lain tetap dikirim (degradasi bertahap)."""
        degraded = {}
        menu_data, err = try_json("catalog", "/catalog/v1/menu")
        if err:
            degraded["catalog"] = err
        rec_data, err = try_json("recommendation", "/recommendations/v1/menu", params={"limit": 8})
        if err:
            degraded["recommendation"] = err
        available = {m["menu_id"]: m for m in (menu_data or {}).get("items", []) if m["available"]}
        if rec_data and menu_data:
            recs = [r | {"price": available[r["menu_id"]]["price"]} for r in rec_data["items"]
                    if r["menu_id"] in available][:4]
            rec_source = f"model {rec_data['model_version']}"
        elif rec_data:  # Catalog mati: rekomendasi tetap tampil tanpa harga & cek stok
            recs = [r | {"price": None} for r in rec_data["items"]][:4]
            rec_source = f"model {rec_data['model_version']}"
        else:  # fallback: menu murah yang tersedia, tanpa klaim "AI"
            recs = [{"menu_id": m["menu_id"], "name": m["name"], "price": m["price"],
                     "reason": "Fallback: layanan rekomendasi tidak tersedia"}
                    for m in sorted(available.values(), key=lambda m: m["price"])[:4]]
            rec_source = "fallback"
        grouped = {}
        for m in (menu_data or {}).get("items", []):
            grouped.setdefault(m["category"], []).append(
                {k: m[k] for k in ("menu_id", "name", "price", "available")})
        last_order = None
        if g.user:
            orders, err = try_json("order", "/orders/v1/orders", params={"limit": 1})
            if err:
                degraded["order"] = err
            elif orders["items"]:
                o = orders["items"][0]
                last_order = {k: o[k] for k in ("order_id", "status", "total", "created_at")}
        return jsonify({"menu_by_category": grouped, "recommendations": recs,
                        "recommendation_source": rec_source, "last_order": last_order,
                        "degraded": degraded})

    @app.get("/api/v1/orders/<order_id>/tracking")
    def order_tracking(order_id):
        """Status pesanan + pembayaran + notifikasi dalam satu respons."""
        order, err = try_json("order", f"/orders/v1/orders/{order_id}")
        if order is None:
            if err == "HTTP 404":
                raise ApiError(404, "ORDER_NOT_FOUND", f"Pesanan {order_id} tidak ditemukan")
            raise ApiError(503, "SERVICE_UNAVAILABLE", "Layanan pesanan tidak tersedia", detail=err)
        degraded = {}
        pay, err = try_json("payment", "/payments/v1/payments", params={"order_id": order_id})
        if err:
            degraded["payment"] = err
        notif, err = try_json("notification", "/notifications/v1/notifications", params={"order_id": order_id})
        if err:
            degraded["notification"] = err
        return jsonify({"order": order, "payment": (pay or {}).get("items", [None])[0] if pay else None,
                        "notifications": (notif or {}).get("items", []), "degraded": degraded})

    @app.get("/api/v1/system/health")
    def system_health():
        require_role("admin")
        out = {}
        for name in svc:
            data, err = try_json(name, "/health")
            out[name] = data["status"] if data else f"DOWN ({err})"
        return jsonify({"gateway": "UP", "services": out,
                        "circuit_breakers": {n: c.breaker.state for n, c in svc.items()}})

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
