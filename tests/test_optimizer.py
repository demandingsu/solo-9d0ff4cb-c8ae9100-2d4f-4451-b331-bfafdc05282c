"""核心算法测试：约束、指定挂点、最优性（与独立暴力枚举对拍）。"""

import itertools

import pytest

from app.optimizer import MAX_POINTS, PlanError, solve


def frame(x, w):
    return x - w / 2.0, x + w / 2.0


def brute_force(wall_width, points, shows):
    """独立实现：笛卡尔积枚举所有挂点组合，返回最小新增孔数；无解返回 None。"""
    existing = {i for i, p in enumerate(points) if p["has_hole"]}
    show_masks = []
    for show in shows:
        valid_masks = set()
        n = len(show["paintings"])
        for combo in itertools.product(range(len(points)), repeat=n):
            if len(set(combo)) != n or list(combo) != sorted(combo):
                continue
            ok = True
            prev_right = float("-inf")
            for pi, point_idx in zip(range(n), combo):
                p, pt = show["paintings"][pi], points[point_idx]
                if p.get("pin") and p["pin"] != pt["id"]:
                    ok = False
                    break
                left, right = frame(pt["x"], p["width"])
                if left < -1e-9 or right > wall_width + 1e-9 or left + 1e-9 < prev_right:
                    ok = False
                    break
                prev_right = right
            if ok:
                valid_masks.add(sum(1 << i for i in combo))
        if not valid_masks:
            return None
        show_masks.append(valid_masks)
    best = None
    for ma in show_masks[0]:
        for mb in show_masks[1]:
            used = ma | mb
            new_count = sum(
                1 for i in range(len(points)) if (used >> i) & 1 and i not in existing
            )
            best = new_count if best is None else min(best, new_count)
    return best


def test_both_shares_existing_hole():
    points = [
        {"id": "0", "x": 25, "has_hole": False},
        {"id": "1", "x": 50, "has_hole": True},
        {"id": "2", "x": 75, "has_hole": False},
    ]
    shows = [
        {"name": "A", "paintings": [{"width": 40, "pin": ""}]},
        {"name": "B", "paintings": [{"width": 40, "pin": ""}]},
    ]
    plan = solve(100, points, shows)
    assert plan["new_hole_count"] == 0
    assert plan["reused_hole_count"] == 1
    assert plan["used_count"] == 1
    assert plan["shows"][0]["paintings"][0]["point_index"] == 1
    assert plan["shows"][1]["paintings"][0]["point_index"] == 1


def test_touching_allowed_overlap_rejected():
    points = [{"id": "0", "x": 30, "has_hole": False}, {"id": "1", "x": 70, "has_hole": False}]
    shows = [
        {"name": "A", "paintings": [{"width": 40, "pin": ""}, {"width": 40, "pin": ""}]},
        {"name": "B", "paintings": []},
    ]
    plan = solve(100, points, shows)  # [10,50] 与 [50,90] 贴边，合法
    assert plan["new_hole_count"] == 2

    shows[0]["paintings"][0]["width"] = 60
    shows[0]["paintings"][1]["width"] = 60
    with pytest.raises(PlanError):
        solve(100, points, shows)  # [0,60] 与 [40,100] 重叠


def test_boundary_centered_frames():
    # 点 25 上宽 50 恰好 [0,50]；点 20 越左界；点 90 越右界
    points = [
        {"id": "0", "x": 20, "has_hole": False},
        {"id": "1", "x": 25, "has_hole": False},
        {"id": "2", "x": 90, "has_hole": False},
    ]
    shows = [{"name": "A", "paintings": [{"width": 50, "pin": ""}]},
             {"name": "B", "paintings": []}]
    plan = solve(100, points, shows)
    assert plan["shows"][0]["paintings"][0]["point_index"] == 1
    assert plan["shows"][0]["paintings"][0]["left"] == pytest.approx(0.0)
    assert plan["shows"][0]["paintings"][0]["right"] == pytest.approx(50.0)


def test_pin_honored_and_impossible_pin_rejected():
    points = [
        {"id": "0", "x": 20, "has_hole": False},
        {"id": "1", "x": 80, "has_hole": False},
    ]
    shows = [
        {"name": "A", "paintings": [{"width": 30, "pin": "1"}]},
        {"name": "B", "paintings": []},
    ]
    plan = solve(100, points, shows)
    assert plan["shows"][0]["paintings"][0]["point_index"] == 1

    shows[0]["paintings"][0]["pin"] = "9"
    with pytest.raises(PlanError):
        solve(100, points, shows)

    shows[0]["paintings"][0] = {"width": 60, "pin": "0"}  # 20 为中心会越左界
    with pytest.raises(PlanError):
        solve(100, points, shows)


def test_union_minimizes_new_holes():
    # 已有孔在点 2；A 单独看偏好点 0 也能排，但联排应尽量用点 2
    points = [
        {"id": "0", "x": 20, "has_hole": False},
        {"id": "1", "x": 50, "has_hole": False},
        {"id": "2", "x": 80, "has_hole": True},
    ]
    shows = [
        {"name": "A", "paintings": [{"width": 20, "pin": ""}, {"width": 20, "pin": ""}]},
        {"name": "B", "paintings": [{"width": 20, "pin": "2"}]},
    ]
    plan = solve(100, points, shows)
    assert plan["new_hole_count"] == 1  # 点 2 是已有孔，两档共用后只需再打 1 个
    used = {p["index"] for p in plan["used_points"]}
    assert 2 in used
    # 校验结果本身合法：同档不重叠、不越界、指定挂点被满足
    for sh in plan["shows"]:
        prev_right = float("-inf")
        for p in sh["paintings"]:
            assert p["left"] >= -1e-9 and p["right"] <= 100 + 1e-9
            assert p["left"] + 1e-9 >= prev_right
            prev_right = p["right"]
    assert plan["shows"][1]["paintings"][0]["point_index"] == 2


def test_random_instances_match_brute_force():
    import random

    rng = random.Random(20261202)
    for trial in range(300):
        wall = rng.choice([80, 100, 120])
        npts = rng.randint(1, 7)
        xs = sorted(rng.sample(range(5, wall, 5), npts))
        points = [
            {"id": str(i), "x": float(x), "has_hole": rng.random() < 0.4}
            for i, x in enumerate(xs)
        ]
        shows = []
        for _ in range(2):
            n = rng.randint(0, 3)
            paintings = []
            for k in range(n):
                pin = ""
                if rng.random() < 0.25:
                    pin = str(rng.randrange(npts))
                paintings.append({"width": float(rng.choice([10, 20, 30, 40])), "pin": pin})
            shows.append({"name": "S", "paintings": paintings})
        expected = brute_force(wall, points, shows)
        if expected is None:
            with pytest.raises(PlanError):
                solve(wall, points, shows)
        else:
            plan = solve(wall, points, shows)
            assert plan["new_hole_count"] == expected, (trial, wall, points, shows)


def test_input_validation():
    good = [{"id": "0", "x": 10, "has_hole": False}]
    with pytest.raises(PlanError):
        solve(0, good, [{"name": "a", "paintings": []}, {"name": "b", "paintings": []}])
    with pytest.raises(PlanError):
        solve(100, [{"id": "0", "x": 120, "has_hole": False}],
              [{"name": "a", "paintings": []}, {"name": "b", "paintings": []}])
    dup = [
        {"id": "0", "x": 10, "has_hole": False},
        {"id": "1", "x": 10, "has_hole": True},
    ]
    with pytest.raises(PlanError):
        solve(100, dup, [{"name": "a", "paintings": []}, {"name": "b", "paintings": []}])
    many = [{"id": str(i), "x": float(i + 1), "has_hole": False} for i in range(MAX_POINTS + 1)]
    with pytest.raises(PlanError):
        solve(100, many, [{"name": "a", "paintings": []}, {"name": "b", "paintings": []}])
