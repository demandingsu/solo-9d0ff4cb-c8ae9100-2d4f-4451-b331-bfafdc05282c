"""布展联排核心算法。

约束模型（单位由调用方决定，前端使用厘米）：
- 墙为区间 [0, wall_width]；每个挂点是墙上的一个可打孔位置。
- 一幅画以挂点为中心，画宽 w 时占据 [p-w/2, p+w/2]。
- 同一档画展内，画与画之间不得重叠（贴边允许），且不得越过墙边界。
- 两档画展共用同一面墙、共用挂点；两档的画在物理时间上不同展，
  因此两档之间允许“重叠”，只关心挂点（孔）的复用。
- 目标：两档实际用到的挂点并集中，落在“无孔点”上的数量最少，
  即新增孔最少；同一位置只打一次。

数据约定：
points: [{"id", "x": float, "has_hole": bool}]，x 严格递增、位于墙内。
show:   {"name": str, "paintings": [{"width": float, "pin": id|""}]}
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_POINTS = 16
MAX_PAINTINGS = 4
EPS = 1e-9


class PlanError(ValueError):
    """输入不合法或排布无解时抛出。"""


@dataclass(frozen=True)
class Point:
    id: str
    x: float
    has_hole: bool


@dataclass(frozen=True)
class Painting:
    width: float
    pin: str  # 指定挂点 id；空串表示不指定


def _feasible_point(point: Point, width: float, wall_width: float) -> bool:
    """画框以挂点为中心时是否不越界。"""
    return point.x - width / 2.0 >= -EPS and point.x + width / 2.0 <= wall_width + EPS


def _enum_arrangements(paintings, points, wall_width):
    """枚举一档画展所有合法排布。

    返回列表，每项为 (mask, placed)：
      mask   —— 该排布用到的挂点序号位掩码
      placed —— [(画序号, 挂点序号)]，按挂点从左到右
    画按录入顺序视为第 0..n-1 幅；挂点下标也严格递增，
    因此同档内只需保证相邻画不重叠。
    """
    # 先检查每幅画在每个挂点上的可行性，以及指定挂点是否有效
    feasible = []
    for idx, painting in enumerate(paintings):
        opts = []
        for pi, point in enumerate(points):
            if _feasible_point(point, painting.width, wall_width):
                opts.append(pi)
        if painting.pin:
            pinned = next((pi for pi, pt in enumerate(points) if pt.id == painting.pin), None)
            if pinned is None:
                raise PlanError(f"第 {idx + 1} 幅画指定的挂点不存在")
            if pinned not in opts:
                raise PlanError(
                    f"第 {idx + 1} 幅画（宽 {painting.width:g}）挂在挂点"
                    f"“{points[pinned].id}”上会越界，无法排布"
                )
        feasible.append(opts)

    results = []

    def dfs(k, start, prev_right, mask, placed):
        if k == len(paintings):
            results.append((mask, tuple(placed)))
            return
        painting = paintings[k]
        candidates = feasible[k]
        if painting.pin:
            pinned = next(pi for pi, pt in enumerate(points) if pt.id == painting.pin)
            candidates = [pinned]
        for pi in candidates:
            if pi < start:
                continue
            point = points[pi]
            left = point.x - painting.width / 2.0
            if left + EPS < prev_right:
                continue  # 与前一幅重叠（贴边允许）
            right = point.x + painting.width / 2.0
            dfs(
                k + 1,
                pi + 1,
                right,
                mask | (1 << pi),
                placed + [(k, pi)],
            )

    dfs(0, 0, float("-inf"), 0, [])
    return results


def solve(wall_width, points, shows):
    """求两档联排的最优方案。

    参数 show 为长度 2 的列表。返回 dict：
      wall_width, points（原样回传，附序号）,
      shows: [{name, paintings: [{width, pin, point_index, point_id, left, right}]}],
      used_mask, new_mask, reuse_mask,
      used_points, new_points, reuse_points,
      new_hole_count, reused_hole_count, used_count
    无解时抛出 PlanError，并附带是哪一档排不下。
    """
    if not (isinstance(wall_width, (int, float)) and wall_width > 0):
        raise PlanError("墙宽必须为正数")
    if len(points) > MAX_POINTS:
        raise PlanError(f"挂点最多 {MAX_POINTS} 个")

    pts = [Point(str(p["id"]), float(p["x"]), bool(p["has_hole"])) for p in points]
    if any(pts[i].x >= pts[i + 1].x for i in range(len(pts) - 1)):
        raise PlanError("挂点位置必须从左到右递增且不能重复")
    if any(pt.x < -EPS or pt.x > wall_width + EPS for pt in pts):
        raise PlanError("挂点不能位于墙面之外")
    if len(shows) != 2:
        raise PlanError("需要两档画展的数据")

    per_show = []
    for si, show in enumerate(shows):
        paintings = [Painting(float(p["width"]), str(p.get("pin", ""))) for p in show["paintings"]]
        if len(paintings) > MAX_PAINTINGS:
            raise PlanError(f"第 {si + 1} 档画展最多录入 {MAX_PAINTINGS} 幅画")
        if any(p.width <= 0 for p in paintings):
            raise PlanError(f"第 {si + 1} 档画展存在宽度非正的画")
        arrangements = _enum_arrangements(paintings, pts, wall_width)
        if not arrangements:
            label = show.get("name") or f"第 {si + 1} 档"
            raise PlanError(f"“{label}”排不下：在给定挂点和边界内找不到合法排布")
        # 同一挂点集合只保留一种排布即可（目标只取决于挂点集合）
        best_by_mask = {}
        for mask, placed in arrangements:
            if mask not in best_by_mask:
                best_by_mask[mask] = placed
        per_show.append((paintings, show.get("name") or f"第 {si + 1} 档", best_by_mask))

    existing_mask = sum(1 << i for i, pt in enumerate(pts) if pt.has_hole)

    best = None  # (新增孔数, 使用点数, 联排位掩码, 两档排布)
    for mask_a, placed_a in per_show[0][2].items():
        for mask_b, placed_b in per_show[1][2].items():
            used = mask_a | mask_b
            new = used & ~existing_mask
            new_count = new.bit_count()
            used_count = used.bit_count()
            key = (new_count, used_count, used)
            if best is None or key < best[0]:
                best = (key, used, new, used & existing_mask, placed_a, placed_b)

    (_, used_mask, new_mask, reuse_mask, placed_a, placed_b) = best

    show_results = []
    for si, placed in enumerate((placed_a, placed_b)):
        paintings, name, _ = per_show[si]
        item = {"name": name, "paintings": []}
        for painting_idx, point_idx in placed:
            painting = paintings[painting_idx]
            pt = pts[point_idx]
            item["paintings"].append(
                {
                    "index": painting_idx,
                    "width": painting.width,
                    "pin": painting.pin,
                    "manual": bool(painting.pin),
                    "point_id": pt.id,
                    "point_index": point_idx,
                    "x": pt.x,
                    "left": pt.x - painting.width / 2.0,
                    "right": pt.x + painting.width / 2.0,
                    "has_hole": pt.has_hole,
                }
            )
        show_results.append(item)

    def mask_points(mask):
        return [
            {
                "id": pts[i].id,
                "index": i,
                "x": pts[i].x,
                "has_hole": pts[i].has_hole,
            }
            for i in range(len(pts))
            if mask & (1 << i)
        ]

    return {
        "wall_width": wall_width,
        "points": [
            {"id": pt.id, "index": i, "x": pt.x, "has_hole": pt.has_hole}
            for i, pt in enumerate(pts)
        ],
        "shows": show_results,
        "used_mask": used_mask,
        "new_mask": new_mask,
        "reuse_mask": reuse_mask,
        "used_points": mask_points(used_mask),
        "new_points": mask_points(new_mask),
        "reuse_points": mask_points(reuse_mask),
        "new_hole_count": new_mask.bit_count(),
        "reused_hole_count": reuse_mask.bit_count(),
        "used_count": used_mask.bit_count(),
    }
