"""Flask 端到端测试：表单解析、成功联排、刷新恢复、清空、无解撤单、旧会话迁移。

持久化契约（修复后的行为）：
- Cookie 会话只保存随机 rid；表单视图与同次联排 plan 存在服务端 RecordStore。
- 连续多次 GET / 都应完整回填最近一次成功提交的表单，并展示同一条记录的打孔单。
- 清空（/?clear=1）或无解提交后，旧打孔单不得在后续刷新中回来。
- 升级前的旧 Cookie（内联 echo/plan）按“有表单则迁移、只剩 plan 则撤下提示”处理。
"""

import re

import pytest

from app.app import SAMPLE_DATA, create_app
from app.optimizer import solve


@pytest.fixture()
def app(tmp_path):
    application = create_app(state_dir=str(tmp_path / "state"))
    application.config["TESTING"] = True
    return application


@pytest.fixture()
def client(app):
    return app.test_client()


def store_of(app):
    return app.extensions["plan_record_store"]


def sample_form(**overrides):
    data = {"wall_width": SAMPLE_DATA["wall_width"]}
    for i, pt in enumerate(SAMPLE_DATA["points"]):
        data[f"point_x_{i}"] = pt["x"]
        if pt["has_hole"]:
            data[f"point_hole_{i}"] = "on"
    for si, sh in enumerate(SAMPLE_DATA["shows"]):
        data[f"show_name_{si}"] = sh["name"]
        for pi, p in enumerate(sh["paintings"]):
            data[f"paint_width_{si}_{pi}"] = p["width"]
            if p["pin"]:
                data[f"paint_pin_{si}_{pi}"] = p["pin"]
    data.update(overrides)
    return data


def session_cookie_size(resp) -> int:
    for header in resp.headers.get_all("Set-Cookie"):
        if header.startswith("session="):
            return len(header.split(";", 1)[0].encode("utf-8"))
    return 0


def select_block(body: str, name: str) -> str:
    m = re.search(r'<select[^>]*name="' + re.escape(name) + r'".*?</select>', body, re.S)
    assert m, f"未找到下拉框 {name}"
    return m.group(0)


def option_selected(select_html: str, value: str) -> bool:
    for opt in re.finditer(r"<option\b([^>]*)>(.*?)</option>", select_html, re.S):
        attrs = opt.group(1)
        if re.search(rf'value="{re.escape(value)}"', attrs):
            return "selected" in attrs
    raise AssertionError(f"选项 value={value!r} 不存在")


# ---------------------------------------------------------------- 基础页面

def test_get_page_and_sample(client):
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "画展联排打孔规划" in body
    assert 'name="wall_width"' in body
    assert body.count('class="point-row"') == 16

    resp = client.get("/?sample=1")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "填入示例数据" in body
    assert "400" in body
    assert "首展·山水" in body


def test_sample_submission_success(client):
    resp = client.post("/", data=sample_form())
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "联排完成" in body
    assert 'id="result-card"' in body
    assert "打孔单" in body
    assert "新增孔" in body
    # 次展第 2 幅指定了第 4 号挂点（x=210，已有孔）
    assert "免打" in body
    assert "原来手选" in body  # 示例中存在手选挂点
    assert "系统选点" in body


def test_pin_mapping_with_blank_rows(client):
    # 留空第一行挂点，页面序号会重排；指定 pin=0 应指向第一个有效挂点(x=90)
    data = sample_form()
    data["point_x_0"] = ""
    data.pop("point_hole_0", None)
    # 次展原本 pin="3"(x=210)，删空首行后该点的新紧凑 id 为 2
    data["paint_pin_1_1"] = "2"
    data["paint_pin_0_0"] = "0"
    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "联排完成" in body
    assert "（90.0）" in body  # 结果表中第一个有效挂点 x=90
    # 手选约束确实生效：次展第 2 幅落在紧凑序号 2（物理第 4 行 x=210）
    with client.session_transaction() as sess:
        rid = sess["rid"]
    record = store_of(client.application).load(rid)
    placed = record["plan"]["shows"][1]["paintings"][1]
    assert placed["point_index"] == 2
    assert placed["manual"] is True


# ------------------------------------------------- 核心修复：反复刷新可恢复

def test_second_refresh_keeps_form_and_punch_list(client, app):
    """回归线上故障：第二次刷新不得清空墙宽/挂点/画宽，也不得让打孔单残留为孤儿。"""
    data = sample_form()
    resp = client.post("/", data=data)
    assert "联排完成" in resp.data.decode()

    with client.session_transaction() as sess:
        assert "rid" in sess
        assert "plan" not in sess and "echo" not in sess  # 大字段不再进 Cookie
        rid = sess["rid"]
    record = store_of(app).load(rid)
    assert record is not None and record["plan"] and record["view"]

    for refresh_no in (1, 2, 3):
        body = client.get("/").data.decode()
        # 表单完整回填
        assert 'value="400"' in body, f"第 {refresh_no} 次刷新墙宽丢失"
        assert 'value="40"' in body and 'value="350"' in body, f"第 {refresh_no} 次刷新挂点丢失"
        assert 'value="100"' in body and 'value="90"' in body, f"第 {refresh_no} 次刷动画宽丢失"
        assert "首展·山水" in body and "次展·花鸟" in body
        # 打孔单仍在，且与表单属于同一条记录
        assert 'id="result-card"' in body
        assert f'data-record-id="{rid}"' in body
        assert "新增打孔" in body
        # 手选下拉保持原选择（次展第 2 幅 pin=3）
        sel = select_block(body, "paint_pin_1_1")
        assert f'data-selected="3"' in sel
        assert option_selected(sel, "3")
        # 自动行保持“不指定”
        sel_auto = select_block(body, "paint_pin_0_1")
        assert 'data-selected=""' in sel_auto
        assert option_selected(sel_auto, "")


def test_long_show_name_with_full_grid_restores(client):
    """16 挂点 + 每档 4 幅 + 超长展名：Cookie 保持很小，记录从服务端完整恢复。"""
    long_name = "二〇二六年度国际画展联排特别展·" + "超长展名" * 200  # 800+ 字
    assert len(long_name) > 500
    data = {"wall_width": "1600", "show_name_0": long_name,
            "show_name_1": "次展·花鸟（同名很长的一档）" * 10}
    for i in range(16):
        data[f"point_x_{i}"] = str(50 + i * 100)  # 50..1550
        if i % 2 == 0:
            data[f"point_hole_{i}"] = "on"
    for si in range(2):
        for pi in range(4):
            data[f"paint_width_{si}_{pi}"] = str(100 + pi * 20)
        data[f"paint_pin_{si}_2"] = str(4 + si * 4)  # 两档各有手选挂点

    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "联排完成" in body
    cookie_size = session_cookie_size(resp)
    assert cookie_size < 4093, f"会话 Cookie 仍过大: {cookie_size}"

    with client.session_transaction() as sess:
        rid = sess["rid"]
    record = store_of(client.application).load(rid)
    assert record["view"]["shows"][0]["name"] == long_name

    for _ in range(2):
        body = client.get("/").data.decode()
        assert long_name in body  # 长展名原样恢复，没有换回旧单
        assert 'value="1550"' in body and 'value="50"' in body  # 首尾挂点
        assert 'value="160"' in body  # 第 4 幅画宽
        assert 'id="result-card"' in body
        assert f'data-record-id="{rid}"' in body
        # 手选序号恢复
        sel = select_block(body, "paint_pin_0_2")
        assert option_selected(sel, "4")
        sel2 = select_block(body, "paint_pin_1_2")
        assert option_selected(sel2, "8")


def test_manual_and_auto_pins_distinguished_after_reopen(client):
    data = sample_form()
    data["paint_pin_0_0"] = "0"   # 首展第 1 幅：手选 1 号挂点 x=40
    data["paint_pin_1_1"] = "3"   # 次展第 2 幅：手选 4 号挂点 x=210
    client.post("/", data=data)

    body = client.get("/").data.decode()
    sel00 = select_block(body, "paint_pin_0_0")
    assert 'data-selected="0"' in sel00
    assert option_selected(sel00, "0")
    assert "手选" in sel00  # 服务端选项文案带“· 手选”
    sel01 = select_block(body, "paint_pin_0_1")
    assert 'data-selected=""' in sel01
    assert option_selected(sel01, "")
    sel10 = select_block(body, "paint_pin_1_0")
    assert 'data-selected=""' in sel10
    assert option_selected(sel10, "")
    sel11 = select_block(body, "paint_pin_1_1")
    assert option_selected(sel11, "3")

    with client.session_transaction() as sess:
        rid = sess["rid"]
    plan = store_of(client.application).load(rid)["plan"]
    by_show = {si: {p["index"]: p for p in sh["paintings"]}
               for si, sh in enumerate(plan["shows"])}
    assert by_show[0][0]["manual"] is True and by_show[0][0]["point_index"] == 0
    assert by_show[1][1]["manual"] is True and by_show[1][1]["point_index"] == 3
    assert by_show[0][1]["manual"] is False  # 交给系统选点
    assert by_show[1][0]["manual"] is False


def test_two_browsers_have_independent_records(app):
    c1 = app.test_client()
    c2 = app.test_client()
    c1.post("/", data=sample_form(show_name_0="浏览器甲的展"))
    c2.post("/", data=sample_form(show_name_0="浏览器乙的展"))
    b1 = c1.get("/").data.decode()
    b2 = c2.get("/").data.decode()
    assert "浏览器甲的展" in b1 and "浏览器乙的展" not in b1
    assert "浏览器乙的展" in b2 and "浏览器甲的展" not in b2


# ---------------------------------------------------------------- 清空 / 无解

def test_clear_form_withdraws_list_and_never_returns(client, app):
    client.post("/", data=sample_form())
    with client.session_transaction() as sess:
        rid = sess["rid"]
    assert store_of(app).load(rid) is not None

    resp = client.get("/?clear=1")
    body = resp.data.decode()
    assert resp.status_code == 200
    assert "已清空表单" in body
    assert 'id="result-card"' not in body
    assert 'value="400"' not in body
    assert store_of(app).load(rid) is None
    with client.session_transaction() as sess:
        assert "rid" not in sess

    # 主动清空后反复刷新，表单仍空、旧单不回来
    for _ in range(2):
        body = client.get("/").data.decode()
        assert 'id="result-card"' not in body
        assert "新增打孔" not in body
        assert 'value="400"' not in body


def test_impossible_layout_withdraws_old_list_and_refresh_stays_withdrawn(client, app):
    good = sample_form()
    client.post("/", data=good)
    with client.session_transaction() as sess:
        old_rid = sess["rid"]

    bad = sample_form()
    for pi in range(4):
        bad[f"paint_width_0_{pi}"] = 200  # 墙 400、6 挂点，放不下 4 幅宽 200
    resp = client.post("/", data=bad)
    body = resp.data.decode()
    assert "排不下" in body
    assert "已撤掉上次施工结果" in body
    assert 'id="result-card"' not in body
    assert "新增打孔" not in body  # 不渲染任何打孔单行

    with client.session_transaction() as sess:
        rid = sess["rid"]
    record = store_of(app).load(rid)
    assert record is not None
    assert record["ok"] is False and record["plan"] is None and record["error"]
    assert rid == old_rid  # 同一条浏览器记录被失败提交覆盖为“无结果”

    # 刷新：旧打孔单不得回来；失败时录入的表单保留，便于修改重试
    body = client.get("/").data.decode()
    assert 'id="result-card"' not in body
    assert "新增打孔" not in body
    assert "旧打孔单已撤下" in body
    assert 'value="200"' in body


def test_bad_pin_rejected_and_no_plan(client, app):
    data = sample_form()
    data["paint_pin_0_0"] = "99"
    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "挂点不存在" in body
    assert 'id="result-card"' not in body
    with client.session_transaction() as sess:
        rid = sess.get("rid")
    record = store_of(app).load(rid) if rid else None
    assert record is not None and record["plan"] is None


def test_validation_errors(client):
    data = sample_form()
    data["wall_width"] = "-5"
    resp = client.post("/", data=data)
    assert "墙宽" in resp.data.decode()

    data = sample_form()
    data["point_x_0"] = data["point_x_1"]  # 重复位置
    resp = client.post("/", data=data)
    assert "重复" in resp.data.decode()

    data = sample_form()
    data["paint_width_0_0"] = "0"
    resp = client.post("/", data=data)
    assert "宽度" in resp.data.decode()


def test_pin_change_triggers_replan_and_failure_withdraws(client):
    # 先不指定任何挂点成功联排，再给首展第 1 幅指定挂点，要求重新联排成功；
    # 随后改成越界挂点，再次联排应失败并撤掉旧结果，刷新也不恢复旧单。
    data = sample_form()
    data["paint_pin_1_1"] = ""
    client.post("/", data=data)
    data["paint_pin_0_2"] = "5"  # 首展末幅钉 x=350，宽 100 → [300,400]
    resp = client.post("/", data=data)
    assert "联排完成" in resp.data.decode()

    data["paint_width_0_2"] = 200
    data["paint_pin_0_2"] = "5"  # 末点 350 挂宽 200 → 越界
    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "排不下" in body
    assert 'id="result-card"' not in body

    refreshed = client.get("/").data.decode()
    assert 'id="result-card"' not in refreshed
    assert "新增打孔" not in refreshed


def test_sample_link_does_not_mix_saved_plan(client):
    client.post("/", data=sample_form())
    body = client.get("/?sample=1").data.decode()
    assert 'id="result-card"' not in body  # 示例表单不搭配旧记录的打孔单
    assert "首展·山水" in body
    body = client.get("/").data.decode()  # 普通打开仍恢复自己的记录
    assert 'id="result-card"' in body


# ------------------------------------------------------------- 旧会话迁移

def _legacy_echo_plan():
    plan = solve(SAMPLE_DATA["wall_width"], SAMPLE_DATA["points"], SAMPLE_DATA["shows"])
    echo = {
        "wall_width": SAMPLE_DATA["wall_width"],
        "points": [dict(p) for p in SAMPLE_DATA["points"]],
        "shows": [
            {"name": s["name"], "paintings": [dict(p) for p in s["paintings"]]}
            for s in SAMPLE_DATA["shows"]
        ],
    }
    return echo, plan


def test_legacy_session_with_form_is_migrated_and_editable(client, app):
    echo, plan = _legacy_echo_plan()
    with client.session_transaction() as sess:
        sess["echo"] = echo
        sess["plan"] = plan

    body = client.get("/").data.decode()
    assert "已恢复升级前会话" in body
    assert 'id="result-card"' in body
    assert "首展·山水" in body and "次展·花鸟" in body
    assert 'value="400"' in body and 'value="350"' in body
    sel = select_block(body, "paint_pin_1_1")
    assert option_selected(sel, "3")  # 原手选挂点保留

    with client.session_transaction() as sess:
        assert sess.get("rid")
        assert "echo" not in sess and "plan" not in sess
        rid = sess["rid"]
    record = store_of(app).load(rid)
    assert record["plan"]["new_hole_count"] == plan["new_hole_count"]

    # 迁移后再刷新两次，表单与单子稳定恢复
    for _ in range(2):
        b = client.get("/").data.decode()
        assert 'id="result-card"' in b
        assert "首展·山水" in b


def test_legacy_session_with_only_plan_is_withdrawn_and_prompts(client):
    _, plan = _legacy_echo_plan()
    with client.session_transaction() as sess:
        sess["plan"] = plan  # 旧版第一次刷新后 echo 已被 pop 的状态

    body = client.get("/").data.decode()
    assert 'id="result-card"' not in body
    assert "新增打孔" not in body
    assert "请重新录入" in body

    # 提示只出现一次；再次刷新是干净的空表单，旧单始终不回来
    body2 = client.get("/").data.decode()
    assert 'id="result-card"' not in body2
    assert "请重新录入" not in body2
    assert "新增打孔" not in body2


# ---------------------------------------------------------------- 存储单元

def test_record_store_roundtrip_and_path_guard(tmp_path):
    from app.state import RecordStore

    store = RecordStore(tmp_path / "state")
    rid = store.new_id()
    store.save({"id": rid, "view": {"ok": True}, "plan": None})
    assert store.load(rid)["view"] == {"ok": True}
    store.delete(rid)
    assert store.load(rid) is None
    assert store.load(None) is None
    assert store.load("../etc/passwd") is None
