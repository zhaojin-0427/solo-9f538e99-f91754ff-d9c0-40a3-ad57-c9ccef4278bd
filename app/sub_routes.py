"""单局换人记录的页面与 JSON API（蓝图，共享同一局内存状态）。

两页指同一 URL 的两个浏览器标签/窗口：状态保存在服务端单例 SubSet 中，
一页开单等待回执时，另一页可凭同一（死球编号，单号）关单。
"""
from __future__ import annotations

from flask import Blueprint, jsonify, render_template, request

from .sub_engine import SubSet

bp = Blueprint("substitution", __name__, url_prefix="/sub")

# 进程内单例：两页（以及 gunicorn 单 worker 下的所有线程）共享同一局
sub_set = SubSet()


def _json_error(error: str, status: int = 400):
    return jsonify({"ok": False, "error": error}), status


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@bp.get("/")
def page():
    return render_template("substitution.html")


@bp.get("/api/state")
def api_state():
    return jsonify({"ok": True, "snapshot": sub_set.snapshot()})


@bp.post("/api/register")
def api_register():
    payload = request.get_json(silent=True)
    if payload is None:
        return _json_error("请求体须为 JSON")
    result = sub_set.register(payload.get("starters"), payload.get("subs"))
    return jsonify(result)


@bp.post("/api/reset")
def api_reset():
    return jsonify(sub_set.reset())


@bp.post("/api/dead-ball")
def api_dead_ball():
    return jsonify(sub_set.advance_dead_ball())


@bp.post("/api/open-sheet")
def api_open_sheet():
    payload = request.get_json(silent=True)
    if payload is None:
        return _json_error("请求体须为 JSON")
    db_no = payload.get("dead_ball_no")
    if not _is_int(db_no):
        return _json_error("死球编号必须为整数")
    return jsonify(sub_set.create_sheet(db_no))


@bp.post("/api/close-sheet")
def api_close_sheet():
    payload = request.get_json(silent=True)
    if payload is None:
        return _json_error("请求体须为 JSON")
    if not _is_int(payload.get("dead_ball_no")) or not _is_int(payload.get("sheet_no")):
        return _json_error("死球编号与单号必须为整数")
    return jsonify(sub_set.submit_sheet(
        payload["dead_ball_no"], payload["sheet_no"], payload.get("pairs", []),
    ))


@bp.get("/api/sheet/<int:dead_ball_no>/<int:sheet_no>")
def api_get_sheet(dead_ball_no: int, sheet_no: int):
    return jsonify(sub_set.fetch_sheet(dead_ball_no, sheet_no))
