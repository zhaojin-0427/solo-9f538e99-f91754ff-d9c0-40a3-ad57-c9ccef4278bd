"""Flask 路由：表单页、JSON API 与健康检查。"""
from __future__ import annotations

from flask import Flask, jsonify, render_template, request

from .engine import analyze
from .sub_routes import bp as sub_bp


def _to_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def parse_form(form) -> dict:
    expected = [form.get(f"expected_{i}", "").strip() for i in range(1, 7)]
    actual = [form.get(f"actual_{i}", "").strip() for i in range(1, 7)]
    rows = max(0, _to_int(form.get("row_count")) or 0)
    rallies = []
    for i in range(1, rows + 1):
        rallies.append({
            "winner": (form.get(f"winner_{i}") or "").strip(),
            "server": (form.get(f"server_{i}") or "").strip(),
        })
    return {
        "expected_order": expected,
        "actual_order": actual,
        "start_our": _to_int(form.get("start_our")),
        "start_opp": _to_int(form.get("start_opp")),
        "end_our": _to_int(form.get("end_our")),
        "end_opp": _to_int(form.get("end_opp")),
        "first_server": (form.get("first_server") or "").strip(),
        "rallies": rallies,
        "stoppage_server": (form.get("stoppage_server") or "").strip(),
    }


def create_app() -> Flask:
    app = Flask(__name__)
    app.register_blueprint(sub_bp)

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            form=None, result=None,
            player_names=[], rally_rows=[],
        )

    @app.post("/")
    def submit():
        payload = parse_form(request.form)
        result = analyze(payload)
        player_names = payload["actual_order"] or []
        return render_template(
            "index.html",
            form=payload,
            result=result,
            player_names=player_names,
            rally_rows=payload["rallies"],
        )

    @app.post("/api/analyze")
    def api_analyze():
        payload = request.get_json(silent=True)
        if payload is None:
            return jsonify({"status": "error",
                            "errors": ["请求体须为 JSON"], "candidates": []}), 400
        return jsonify(analyze(payload))

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app
