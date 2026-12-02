"""Flask 端到端测试：表单解析、成功联排、无解撤掉旧结果。"""

import pytest

from app.app import create_app, SAMPLE_DATA


@pytest.fixture()
def client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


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


def test_get_page_and_sample(client):
    resp = client.get("/")
    assert resp.status_code == 200
    resp = client.get("/?sample=1")
    assert "示例".encode() in resp.data or b"sample" in resp.data
    assert b"400" in resp.data


def test_sample_submission_success(client):
    resp = client.post("/", data=sample_form(), follow_redirects=False)
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "联排完成" in body
    assert "打孔单" in body
    assert "新增孔" in body
    # 次展第 2 幅指定了第 4 号挂点（x=210，已有孔）
    assert "免打" in body


def test_pin_mapping_with_blank_rows(client):
    # 留空第一行挂点，页面序号会重排；指定 pin=0 应指向第一个有效挂点(x=90)
    data = sample_form()
    data["point_x_0"] = ""
    data.pop("point_hole_0", None)
    # 次展原本 pin="3"(x=210)，删空首行后该点的新 id 为 2
    data["paint_pin_1_1"] = "2"
    data["paint_pin_0_0"] = "0"
    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "联排完成" in body
    assert "90.0" in body


def test_impossible_layout_clears_old_plan(client):
    # 先成功一次
    good = sample_form()
    client.post("/", data=good)
    with client.session_transaction() as sess:
        assert "plan" in sess

    # 改成排不下的输入：首展 4 幅宽 200 的画，墙宽 400 且只有 6 个挂点
    bad = sample_form()
    for pi in range(4):
        bad[f"paint_width_0_{pi}"] = 200
    resp = client.post("/", data=bad)
    body = resp.data.decode()
    assert "排不下" in body
    assert "已撤掉上次施工结果" in body
    assert "打孔单" not in body
    with client.session_transaction() as sess:
        assert "plan" not in sess


def test_bad_pin_rejected(client):
    data = sample_form()
    data["paint_pin_0_0"] = "99"
    resp = client.post("/", data=data)
    assert "挂点不存在" in resp.data.decode()
    with client.session_transaction() as sess:
        assert "plan" not in sess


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


def test_pin_change_triggers_replan(client):
    # 先不指定任何挂点成功联排，再给首展第 1 幅指定挂点，要求重新联排成功；
    # 随后改成越界挂点，再次联排应失败并撤掉旧结果
    data = sample_form()
    data["paint_pin_1_1"] = ""
    client.post("/", data=data)
    data["paint_pin_0_2"] = "5"  # 首展末幅钉 x=350，宽 100 → [300,400]，可重新联排
    resp = client.post("/", data=data)
    assert "联排完成" in resp.data.decode()

    # 再指定一个必然越界的：墙宽 400，末点 350 挂宽 200 → 越界
    data["paint_width_0_2"] = 200
    data["paint_pin_0_2"] = "5"
    resp = client.post("/", data=data)
    body = resp.data.decode()
    assert "排不下" in body
    assert "打孔单" not in body
