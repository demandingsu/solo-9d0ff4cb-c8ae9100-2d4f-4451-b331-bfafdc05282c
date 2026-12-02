"""画展联排打孔规划 —— Flask 入口。

持久化模型（修复“第二次刷新清空表单却留打孔单 / 长展名换回旧单”）：

- 浏览器 Cookie 会话里只保存一个随机 ``rid``（体积与展名长度、挂点数量无关，
  不会触碰浏览器 ~4KB 的 Cookie 上限）。
- 每次成功或失败的提交都在服务端 ``RecordStore`` 中写**同一条记录**：
  ``view`` 是可直接回填 16 个挂点槽位与 2×4 画行的表单视图（手选挂点保留
  提交时的挂点序号），``plan`` 是同一次联排的打孔单结果（失败时为 None 并带
  ``error``）。表单与打孔单永远来自同一次提交。
- 普通 GET / 用 ``rid`` 取回记录并整体渲染；``/?clear=1`` 删除记录并清空会话；
  ``/?sample=1`` 只渲染示例、不展示已存结果。
- 兼容升级前的旧版 Cookie 会话（内联 ``echo``/``plan``）：还有原表单就迁移成
  新记录继续编辑；只剩打孔单就撤下并提示重录。
"""

from __future__ import annotations

import os
from datetime import datetime

from flask import Flask, flash, render_template, request, session

from .optimizer import MAX_PAINTINGS, MAX_POINTS, PlanError, solve
from .state import RecordStore

DEFAULT_SHOW_NAMES = ("首展", "次展")


def _parse_float(raw, field_name):
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        raise PlanError(f"{field_name}需要填写数字")


def _fmt_num(value) -> str:
    """把解析后的数字格式化成 number 输入框可接受、且不带多余 .0 的字符串。"""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return value
    f = float(value)
    if f.is_integer():
        return str(int(f))
    return repr(f)


def blank_view() -> dict:
    """一张全空的回填视图（16 个挂点槽位、每档 4 行画）。"""
    return {
        "wall_width": "",
        "point_slots": [{"x": "", "has_hole": False} for _ in range(MAX_POINTS)],
        "pin_points": [],
        "shows": [
            {
                "name": DEFAULT_SHOW_NAMES[si],
                "paintings": [{"width": "", "pin": ""} for _ in range(MAX_PAINTINGS)],
            }
            for si in range(2)
        ],
    }


def _with_pin_points(view: dict) -> dict:
    """根据非空挂点槽位生成紧凑序号下拉选项。

    序号规则必须与后端一致：后端忽略空行后按物理行顺序把挂点编号为
    0..k-1（前端 ``app.js`` 重建下拉时也是同一规则），所以手选 pin 存的
    就是这个紧凑序号；回填时服务端直接把对应选项标为 selected，JS 再做
    动态重建也不会丢选择。
    """
    view["pin_points"] = [
        {"ord": i, "x": slot["x"]}
        for i, slot in enumerate(view["point_slots"])
        if str(slot.get("x", "")).strip() != ""
    ]
    return view


def view_from_snapshot(snapshot: dict) -> dict:
    """把本次提交的原始字符串快照转成回填视图（保留用户原样输入）。"""
    slots = []
    for i in range(MAX_POINTS):
        raw = snapshot["points"][i] if i < len(snapshot.get("points", [])) else {"x": "", "has_hole": False}
        slots.append({"x": str(raw.get("x", "")), "has_hole": bool(raw.get("has_hole"))})
    shows = []
    for si in range(2):
        src = snapshot["shows"][si] if si < len(snapshot.get("shows", [])) else {}
        name = (str(src.get("name") or "").strip()) or DEFAULT_SHOW_NAMES[si]
        paintings = []
        for pi in range(MAX_PAINTINGS):
            row = src["paintings"][pi] if pi < len(src.get("paintings", [])) else {"width": "", "pin": ""}
            paintings.append(
                {
                    "width": str(row.get("width", "")),
                    "pin": str(row.get("pin") or ""),
                }
            )
        shows.append({"name": name, "paintings": paintings})
    return _with_pin_points(
        {"wall_width": str(snapshot.get("wall_width", "")), "point_slots": slots, "shows": shows}
    )


def view_from_echo(echo: dict) -> dict:
    """把旧版 echo / SAMPLE_DATA（紧凑挂点列表、每档 0..4 幅）转成回填视图。

    旧版回填时也是把紧凑挂点依次放进顶部物理行，这里保持同一呈现，
    使升级前会话里的“原表单”原样可继续编辑。
    """
    view = blank_view()
    view["wall_width"] = _fmt_num(echo.get("wall_width", ""))
    for i, pt in enumerate(echo.get("points", [])[:MAX_POINTS]):
        view["point_slots"][i] = {
            "x": _fmt_num(pt.get("x", "")),
            "has_hole": bool(pt.get("has_hole")),
        }
    for si in range(2):
        src_shows = echo.get("shows") or []
        src = src_shows[si] if si < len(src_shows) else {}
        name = (str(src.get("name") or "").strip()) or DEFAULT_SHOW_NAMES[si]
        view["shows"][si]["name"] = name
        src_paints = src.get("paintings", [])
        for pi in range(MAX_PAINTINGS):
            p = src_paints[pi] if pi < len(src_paints) else {}
            width = p.get("width", "")
            view["shows"][si]["paintings"][pi] = {
                "width": "" if width == "" or width is None else _fmt_num(width),
                "pin": str(p.get("pin") or ""),
            }
    return _with_pin_points(view)


def extract_snapshot(form) -> dict:
    """从表单提取固定 16 槽位 / 2×4 画行的原始字符串快照（不校验、不抛错）。"""
    return {
        "wall_width": str(form.get("wall_width", "") or "").strip(),
        "points": [
            {
                "x": str(form.get(f"point_x_{i}", "") or "").strip(),
                "has_hole": bool(form.get(f"point_hole_{i}")),
            }
            for i in range(MAX_POINTS)
        ],
        "shows": [
            {
                "name": str(form.get(f"show_name_{si}", "") or "").strip(),
                "paintings": [
                    {
                        "width": str(form.get(f"paint_width_{si}_{pi}", "") or "").strip(),
                        "pin": str(form.get(f"paint_pin_{si}_{pi}", "") or "").strip(),
                    }
                    for pi in range(MAX_PAINTINGS)
                ],
            }
            for si in range(2)
        ],
    }


def parse_form(form):
    """解析网页表单为 solve() 结构，返回 ``(墙宽, 挂点, 两档画展, 原始快照)``。"""
    snapshot = extract_snapshot(form)

    wall_width = _parse_float(snapshot["wall_width"], "墙宽")
    if wall_width <= 0:
        raise PlanError("墙宽必须为正数")

    points = []
    seen_x = set()
    for slot in snapshot["points"]:
        raw_x = slot["x"]
        if raw_x == "":
            continue  # 空槽位忽略，挂点 id 按有效行紧凑编号
        x = _parse_float(raw_x, f"第 {len(points) + 1} 个挂点的位置")
        if x < 0 or x > wall_width:
            raise PlanError(f"挂点位置 {x:g} 超出墙面 [0, {wall_width:g}]")
        if x in seen_x:
            raise PlanError(f"挂点位置 {x:g} 重复，同一位置只能有一个挂点")
        seen_x.add(x)
        points.append({"id": str(len(points)), "x": x, "has_hole": slot["has_hole"]})
    if not points:
        raise PlanError("至少需要 1 个挂点")

    shows = []
    for si, sh_snap in enumerate(snapshot["shows"]):
        name = sh_snap["name"] or DEFAULT_SHOW_NAMES[si]
        paintings = []
        for row in sh_snap["paintings"]:
            raw_width = row["width"]
            if raw_width == "":
                continue  # 空白画行忽略
            width = _parse_float(raw_width, f"{name}第 {len(paintings) + 1} 幅画的宽度")
            if width <= 0:
                raise PlanError(f"{name}第 {len(paintings) + 1} 幅画的宽度必须为正数")
            if len(paintings) >= MAX_PAINTINGS:
                raise PlanError(f"{name}最多录入 {MAX_PAINTINGS} 幅画")
            paintings.append({"width": width, "pin": row["pin"]})
        shows.append({"name": name, "paintings": paintings})

    return wall_width, points, shows, snapshot


SAMPLE_DATA = {
    "wall_width": 400,
    "points": [
        {"id": "0", "x": 40, "has_hole": False},
        {"id": "1", "x": 90, "has_hole": True},
        {"id": "2", "x": 150, "has_hole": False},
        {"id": "3", "x": 210, "has_hole": True},
        {"id": "4", "x": 280, "has_hole": False},
        {"id": "5", "x": 350, "has_hole": False},
    ],
    "shows": [
        {
            "name": "首展·山水",
            "paintings": [
                {"width": 80, "pin": ""},
                {"width": 60, "pin": ""},
                {"width": 100, "pin": ""},
            ],
        },
        {
            "name": "次展·花鸟",
            "paintings": [
                {"width": 70, "pin": ""},
                {"width": 90, "pin": "3"},
                {"width": 50, "pin": ""},
            ],
        },
    ],
}


def create_app(state_dir: str | os.PathLike[str] | None = None) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
    store = RecordStore(state_dir)
    app.extensions["plan_record_store"] = store

    def get_store() -> RecordStore:
        return app.extensions["plan_record_store"]

    def upsert_record(view: dict, plan: dict | None, error: str | None, ok: bool) -> dict:
        """把本次提交的视图与同次联排结果写成一条记录，并把 rid 放入会话。"""
        rid = session.get("rid")
        if not rid or store.load(rid) is None:
            rid = store.new_id()
        record = {
            "id": rid,
            "saved_label": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "ok": ok,
            "view": view,
            "plan": plan,
            "error": error,
        }
        store.save(record)
        session["rid"] = rid
        # 旧版内联大字段不再进入 Cookie，避免体积回涨
        session.pop("echo", None)
        session.pop("plan", None)
        return record

    def migrate_legacy_session() -> dict | None:
        """升级兼容：读取旧 Cookie 会话里的 echo/plan。"""
        legacy_echo = session.get("echo")
        legacy_plan = session.get("plan")
        if legacy_echo:
            # 还有原表单：连同旧打孔单一起迁移成新记录，接着编辑。
            view = view_from_echo(legacy_echo)
            record = upsert_record(view, legacy_plan if isinstance(legacy_plan, dict) else None, None, True)
            flash("已恢复升级前会话中的表单与打孔单，可继续编辑。", "info")
            return record
        if legacy_plan:
            # 只剩打孔单、没有原表单：无法保证同源，撤下旧单并提示重录。
            session.pop("plan", None)
            session.pop("echo", None)
            flash("检测到升级前只保留了打孔单、找不到对应表单，旧打孔单已撤下，请重新录入表单后再联排。", "warn")
        return None

    def resolve_record() -> dict | None:
        rid = session.get("rid")
        record = store.load(rid) if rid else None
        if record is None:
            record = migrate_legacy_session()
        return record

    @app.route("/", methods=["GET", "POST"])
    def index():
        if request.method == "POST":
            return handle_post()

        # GET /?clear=1 —— 主动清空：删记录、清会话，当场收起旧单且刷新不恢复。
        if request.args.get("clear") == "1":
            rid = session.pop("rid", None)
            if rid:
                get_store().delete(rid)
            session.pop("echo", None)
            session.pop("plan", None)
            flash("已清空表单并撤下上一次打孔单；此后刷新也不会恢复。", "info")
            return render_template(
                "index.html", view=blank_view(), plan=None, record=None, sample=False
            )

        record = resolve_record()

        # GET /?sample=1 —— 只把示例填进表单，不展示与示例不同源的已存打孔单。
        if request.args.get("sample") == "1":
            return render_template(
                "index.html", view=view_from_echo(SAMPLE_DATA), plan=None, record=None, sample=True
            )

        if record is not None:
            return render_template(
                "index.html",
                view=record.get("view") or blank_view(),
                plan=record.get("plan"),
                record=record,
                sample=False,
            )

        return render_template("index.html", view=blank_view(), plan=None, record=None, sample=False)

    def handle_post():
        try:
            wall_width, points, shows, snapshot = parse_form(request.form)
            plan = solve(wall_width, points, shows)
        except PlanError as exc:
            # 排不下/校验失败：保存“刚提交的表单”（便于修改后重试），
            # 但绝不保留任何旧打孔单；会话记录的 plan 置空。
            view = view_from_snapshot(extract_snapshot(request.form))
            record = upsert_record(view, None, str(exc), False)
            flash(f"排不下，已撤掉上次施工结果：{exc}", "error")
            return render_template("index.html", view=view, plan=None, record=record, sample=False)

        view = view_from_snapshot(snapshot)
        record = upsert_record(view, plan, None, True)
        flash(
            f"联排完成：新增孔 {plan['new_hole_count']} 个，"
            f"复用已有孔 {plan['reused_hole_count']} 个。",
            "ok",
        )
        return render_template("index.html", view=view, plan=plan, record=record, sample=False)

    return app
