"""3D Outer Crate Loading Heuristic Solver for PackStudio (strictly in mm & kg).

Packs multiple packaging units (clamshell cases / inner boxes from finalized tasks
or manual entries) into one or more selected outer crates (wooden crate / flight case).

Hard constraints enforced strictly BEFORE optimization:
  1. Crate inner bounds: 0 <= x, x+dx <= L; 0 <= y, y+dy <= W; 0 <= z, z+dz <= H (mm).
  2. No 3D overlap + inter-item buffer gap (configurable ``gap_mm``, default 20.0 mm).
  3. Orientation restriction:
       - ``any``: 6 orthogonal orientations allowed
       - ``this_way_up``: strictly upright (original height along +Z; 0° or 90° yaw)
       - ``no_invert``: strictly non-inverted upright (original height along +Z; 0° or 90° yaw)
  4. Non-stackable protection: NO item may be placed vertically above any item with ``stackable=False``.
  5. Heavy-bottom / light-top: NO heavier item may be placed vertically above a lighter item,
     and every elevated item (z > 0) must have solid vertical support below it.
  6. Payload capacity: total placed weight in each crate <= ``max_payload_kg``.
  7. Zero silent item drops: every input item appears in either ``crates[*].placements``
     or ``unplaced_items`` with explicit reason and actionable suggestion.

Optimization priority (lexicographic):
  1. Fit as many items as possible (装得下)
  2. Minimize number of outer crates used (外箱数量最少)
  3. Maximize overall volume utilization (利用率最高)
  4. Center of gravity closest to crate geometric center (重心居中, plus low Z CoG)
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

DEFAULT_GAP_MM = 20.0
EPS = 1e-4
MM3_PER_LITER = 1_000_000.0
MM3_PER_M3 = 1_000_000_000.0

CRATE_TYPE_LABELS: dict[str, str] = {
    "wooden_crate": "木箱",
    "flight_case": "航空箱",
}

ORIENTATION_RULE_LABELS: dict[str, str] = {
    "any": "任意",
    "this_way_up": "此面朝上",
    "no_invert": "严禁倒置",
}

FRAGILITY_LABELS: dict[str, str] = {
    "low": "常规",
    "normal": "易碎",
    "high": "极易碎",
}

FRAGILITY_RANK: dict[str, int] = {
    "low": 0,
    "normal": 1,
    "high": 2,
}

FIELD_SAFETY_DISCLAIMER = (
    "本三维装载方案由启发式算法生成，仅供规划参考，不替代现场文保与包装工程师判断；"
    "装箱前请务必逐件复核实际外廓尺寸（mm）、重量（kg）、朝向标记及缓冲垫材厚度。"
)


def _r2(val: float) -> float:
    return round(float(val), 2)


def _r3(val: float) -> float:
    return round(float(val), 3)


def _r4(val: float) -> float:
    return round(float(val), 4)


@dataclass(frozen=True)
class CrateSpec:
    slot_id: str
    crate_id: int | None
    name: str
    crate_type: str
    inner_length_mm: float
    inner_width_mm: float
    inner_height_mm: float
    max_payload_kg: float
    tare_weight_kg: float

    @property
    def volume_mm3(self) -> float:
        return self.inner_length_mm * self.inner_width_mm * self.inner_height_mm


@dataclass(frozen=True)
class PackingItem:
    item_uid: str
    source_type: str  # "task" | "manual"
    task_id: int | None
    task_code: str
    label_name: str
    length_mm: float
    width_mm: float
    height_mm: float
    weight_kg: float
    weight_source_g: float | None
    orientation_rule: str  # "any" | "this_way_up" | "no_invert"
    stackable: bool
    fragility_level: str  # "low" | "normal" | "high"

    @property
    def volume_mm3(self) -> float:
        return self.length_mm * self.width_mm * self.height_mm


@dataclass(frozen=True)
class OrientationOption:
    code: str
    label: str
    dx_mm: float
    dy_mm: float
    dz_mm: float
    yaw_deg: int
    is_upright: bool
    is_inverted: bool


@dataclass
class PlacedBox:
    item: PackingItem
    x_mm: float
    y_mm: float
    z_mm: float
    dx_mm: float
    dy_mm: float
    dz_mm: float
    orientation_code: str
    orientation_label: str
    yaw_deg: int
    is_upright: bool
    is_inverted: bool
    layer_index: int = 1

    @property
    def x2(self) -> float:
        return self.x_mm + self.dx_mm

    @property
    def y2(self) -> float:
        return self.y_mm + self.dy_mm

    @property
    def z2(self) -> float:
        return self.z_mm + self.dz_mm

    @property
    def cx(self) -> float:
        return self.x_mm + self.dx_mm * 0.5

    @property
    def cy(self) -> float:
        return self.y_mm + self.dy_mm * 0.5

    @property
    def cz(self) -> float:
        return self.z_mm + self.dz_mm * 0.5


def _normalize_orientation_rule(raw: Any) -> str:
    s = str(raw or "this_way_up").strip().lower()
    if s in ("any", "free", "任意"):
        return "any"
    if s in ("no_invert", "严禁倒置"):
        return "no_invert"
    # "this_way_up", "keep_flat", or default -> strictly upright
    return "this_way_up"


def _normalize_fragility(raw: Any) -> str:
    s = str(raw or "normal").strip().lower()
    if s in ("low", "none", "general", "常规", "低"):
        return "low"
    if s in ("high", "very_fragile", "critical", "极易碎", "高"):
        return "high"
    return "normal"


def _normalize_crate_type(raw: Any) -> str:
    s = str(raw or "wooden_crate").strip().lower()
    if s in ("flight_case", "aviation", "航空箱"):
        return "flight_case"
    return "wooden_crate"


def _parse_positive_float(val: Any, label: str, unit: str) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须为有效数字（单位：{unit}）。") from exc
    if not math.isfinite(v) or v <= 0.0:
        raise ValueError(f"{label}必须大于 0 {unit}。")
    return _r2(v)


def _parse_non_negative_float(val: Any, label: str, unit: str) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须为有效数字（单位：{unit}）。") from exc
    if not math.isfinite(v) or v < 0.0:
        raise ValueError(f"{label}不能为负数（单位：{unit}）。")
    return _r4(v)


def _expand_crates(raw_crates: Sequence[Mapping[str, Any]]) -> list[CrateSpec]:
    if not raw_crates:
        raise ValueError("请至少选择一个外箱规格用于装载计算。")
    slots: list[CrateSpec] = []
    for idx, entry in enumerate(raw_crates):
        if not isinstance(entry, Mapping):
            raise ValueError(f"第 {idx + 1} 个外箱规格格式无效。")
        name = str(entry.get("name") or f"外箱-{idx + 1}").strip()
        crate_type = _normalize_crate_type(entry.get("crate_type"))
        L = _parse_positive_float(entry.get("inner_length_mm"), f"外箱「{name}」内长", "mm")
        W = _parse_positive_float(entry.get("inner_width_mm"), f"外箱「{name}」内宽", "mm")
        H = _parse_positive_float(entry.get("inner_height_mm"), f"外箱「{name}」内高", "mm")
        max_payload = _parse_positive_float(entry.get("max_payload_kg"), f"外箱「{name}」承重上限", "kg")
        tare = _parse_non_negative_float(entry.get("tare_weight_kg", 0.0), f"外箱「{name}」自重", "kg")
        qty_raw = entry.get("quantity", 1)
        try:
            qty = int(qty_raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"外箱「{name}」数量必须为正整数。") from exc
        if qty < 1 or qty > 20:
            raise ValueError(f"外箱「{name}」单次装载数量应在 1–20 之间。")
        raw_id = entry.get("crate_id", entry.get("id"))
        crate_id = int(raw_id) if raw_id is not None else None
        for q in range(qty):
            slots.append(
                CrateSpec(
                    slot_id=f"slot_{idx + 1}_{q + 1}",
                    crate_id=crate_id,
                    name=name,
                    crate_type=crate_type,
                    inner_length_mm=L,
                    inner_width_mm=W,
                    inner_height_mm=H,
                    max_payload_kg=_r3(max_payload),
                    tare_weight_kg=_r3(tare),
                )
            )
    return slots


def _parse_items(raw_items: Sequence[Mapping[str, Any]]) -> list[PackingItem]:
    if not raw_items:
        raise ValueError("请至少添加 1 件待装包装单元。")
    items: list[PackingItem] = []
    seen_uids: set[str] = set()
    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, Mapping):
            raise ValueError(f"第 {idx + 1} 件箱件数据格式无效。")
        source_type = str(entry.get("source_type") or "manual").strip().lower()
        if source_type not in ("task", "manual"):
            source_type = "manual"
        raw_tid = entry.get("task_id")
        task_id = int(raw_tid) if raw_tid is not None else None
        task_code = str(entry.get("task_code") or "").strip()
        label_name = str(entry.get("label_name") or task_code or f"箱件-{idx + 1}").strip()
        if not task_code:
            task_code = f"MANUAL-{idx + 1:02d}"
        uid = str(entry.get("item_uid") or f"U{idx + 1:02d}_{task_code}").strip()
        if uid in seen_uids:
            uid = f"{uid}_{idx + 1}"
        seen_uids.add(uid)

        L = _parse_positive_float(entry.get("length_mm"), f"箱件「{task_code}」长度", "mm")
        W = _parse_positive_float(entry.get("width_mm"), f"箱件「{task_code}」宽度", "mm")
        H = _parse_positive_float(entry.get("height_mm"), f"箱件「{task_code}」高度", "mm")

        raw_weight_kg = entry.get("weight_kg")
        raw_weight_g = entry.get("weight_g", entry.get("weight_source_g"))
        weight_source_g: float | None = None
        if raw_weight_g is not None:
            weight_source_g = _r2(_parse_non_negative_float(raw_weight_g, f"箱件「{task_code}」重量", "g"))
        if raw_weight_kg is not None:
            weight_kg = _r4(_parse_non_negative_float(raw_weight_kg, f"箱件「{task_code}」重量", "kg"))
        elif weight_source_g is not None:
            weight_kg = _r4(weight_source_g / 1000.0)
        else:
            raise ValueError(f"箱件「{task_code}」缺少重量（kg 或 g）。")

        orientation_rule = _normalize_orientation_rule(entry.get("orientation_rule"))
        stackable = bool(entry.get("stackable", True))
        fragility_level = _normalize_fragility(entry.get("fragility_level"))

        items.append(
            PackingItem(
                item_uid=uid,
                source_type=source_type,
                task_id=task_id,
                task_code=task_code,
                label_name=label_name,
                length_mm=L,
                width_mm=W,
                height_mm=H,
                weight_kg=weight_kg,
                weight_source_g=weight_source_g,
                orientation_rule=orientation_rule,
                stackable=stackable,
                fragility_level=fragility_level,
            )
        )
    return items


def get_allowed_orientations(item: PackingItem) -> list[OrientationOption]:
    """Return deduplicated allowed orthogonal orientations strictly obeying ``orientation_rule``."""
    L, W, H = item.length_mm, item.width_mm, item.height_mm
    if item.orientation_rule == "this_way_up":
        candidates = [
            OrientationOption("UP_0", "正放 0°（此面朝上）", L, W, H, 0, True, False),
            OrientationOption("UP_90", "旋转 90°（此面朝上）", W, L, H, 90, True, False),
        ]
    elif item.orientation_rule == "no_invert":
        candidates = [
            OrientationOption("UP_0", "正放 0°（严禁倒置）", L, W, H, 0, True, False),
            OrientationOption("UP_90", "旋转 90°（严禁倒置）", W, L, H, 90, True, False),
        ]
    else:  # "any"
        candidates = [
            OrientationOption("UP_0", "正放 0°", L, W, H, 0, True, False),
            OrientationOption("UP_90", "水平旋转 90°", W, L, H, 90, True, False),
            OrientationOption("SIDE_W_0", "侧放（原宽朝上）0°", L, H, W, 0, False, False),
            OrientationOption("SIDE_W_90", "侧放（原宽朝上）90°", H, L, W, 90, False, False),
            OrientationOption("SIDE_L_0", "竖放（原长朝上）0°", W, H, L, 0, False, False),
            OrientationOption("SIDE_L_90", "竖放（原长朝上）90°", H, W, L, 90, False, False),
        ]

    deduped: list[OrientationOption] = []
    seen_dims: set[tuple[float, float, float]] = set()
    for opt in candidates:
        key = (round(opt.dx_mm, 3), round(opt.dy_mm, 3), round(opt.dz_mm, 3))
        if key not in seen_dims:
            seen_dims.add(key)
            deduped.append(opt)
    return deduped


def _xy_overlap_area(
    ax1: float, ay1: float, ax2: float, ay2: float,
    bx1: float, by1: float, bx2: float, by2: float,
) -> float:
    ox = min(ax2, bx2) - max(ax1, bx1)
    if ox <= EPS:
        return 0.0
    oy = min(ay2, by2) - max(ay1, by1)
    if oy <= EPS:
        return 0.0
    return ox * oy


def _boxes_have_gap_separation(
    ax: float, ay: float, az: float, adx: float, ady: float, adz: float,
    bx: float, by: float, bz: float, bdx: float, bdy: float, bdz: float,
    gap_mm: float,
) -> bool:
    """Return True iff two 3D boxes are separated by at least ``gap_mm`` on >= 1 axis."""
    return (
        ax + adx + gap_mm <= bx + EPS
        or bx + bdx + gap_mm <= ax + EPS
        or ay + ady + gap_mm <= by + EPS
        or by + bdy + gap_mm <= ay + EPS
        or az + adz + gap_mm <= bz + EPS
        or bz + bdz + gap_mm <= az + EPS
    )


def _is_placement_feasible(
    crate: CrateSpec,
    placed: Sequence[PlacedBox],
    item: PackingItem,
    x: float,
    y: float,
    z: float,
    dx: float,
    dy: float,
    dz: float,
    gap_mm: float,
    ignore_indices: set[int] | None = None,
) -> bool:
    """Strict feasibility check for placing ``item`` at (x, y, z) with dims (dx, dy, dz)."""
    # 1. Crate inner bounds
    if (
        x < -EPS
        or y < -EPS
        or z < -EPS
        or x + dx > crate.inner_length_mm + EPS
        or y + dy > crate.inner_width_mm + EPS
        or z + dz > crate.inner_height_mm + EPS
    ):
        return False

    x2, y2, z2 = x + dx, y + dy, z + dz
    base_area = dx * dy
    direct_support_area = 0.0
    sup_min_x = float("inf")
    sup_max_x = float("-inf")
    sup_min_y = float("inf")
    sup_max_y = float("-inf")

    for idx, p in enumerate(placed):
        if ignore_indices and idx in ignore_indices:
            continue

        # 2. No 3D overlap + inter-item buffer gap
        if not _boxes_have_gap_separation(
            x, y, z, dx, dy, dz,
            p.x_mm, p.y_mm, p.z_mm, p.dx_mm, p.dy_mm, p.dz_mm,
            gap_mm,
        ):
            return False

        # 3 & 4. Vertical relationship checks whenever XY footprints overlap
        ov_xy = _xy_overlap_area(x, y, x2, y2, p.x_mm, p.y_mm, p.x2, p.y2)
        if ov_xy > EPS:
            if z >= p.z2 - EPS:
                # Candidate is ABOVE p
                if not p.item.stackable:
                    return False
                if item.weight_kg > p.item.weight_kg + 1e-6:
                    return False
                # Direct support check: sits on top of p (separated by gap_mm interlayer pad)
                if abs((p.z2 + gap_mm) - z) <= 1.0:
                    direct_support_area += ov_xy
                    ix1 = max(x, p.x_mm)
                    ix2 = min(x2, p.x2)
                    iy1 = max(y, p.y_mm)
                    iy2 = min(y2, p.y2)
                    sup_min_x = min(sup_min_x, ix1)
                    sup_max_x = max(sup_max_x, ix2)
                    sup_min_y = min(sup_min_y, iy1)
                    sup_max_y = max(sup_max_y, iy2)
            elif p.z_mm >= z2 - EPS:
                # p is ABOVE candidate
                if not item.stackable:
                    return False
                if p.item.weight_kg > item.weight_kg + 1e-6:
                    return False

    # 5. Physical vertical support when elevated (z > 0)
    if z > EPS:
        if direct_support_area < base_area * 0.55 - EPS:
            return False
        cx = x + dx * 0.5
        cy = y + dy * 0.5
        if not (sup_min_x - EPS <= cx <= sup_max_x + EPS and sup_min_y - EPS <= cy <= sup_max_y + EPS):
            return False

    return True


def _compute_cog_metrics(crate: CrateSpec, placed: Sequence[PlacedBox]) -> dict[str, Any]:
    cx_target = crate.inner_length_mm * 0.5
    cy_target = crate.inner_width_mm * 0.5
    cz_target = crate.inner_height_mm * 0.5

    if not placed:
        return {
            "cog_x_mm": _r2(cx_target),
            "cog_y_mm": _r2(cy_target),
            "cog_z_mm": 0.0,
            "crate_center_x_mm": _r2(cx_target),
            "crate_center_y_mm": _r2(cy_target),
            "crate_center_z_mm": _r2(cz_target),
            "offset_x_mm": 0.0,
            "offset_y_mm": 0.0,
            "offset_x_pct": 0.0,
            "offset_y_pct": 0.0,
            "xy_radial_offset_mm": 0.0,
            "xy_offset_pct": 0.0,
            "z_height_ratio_pct": 0.0,
            "balance_rating": "balanced",
            "balance_label": "重心居中",
        }

    total_w = sum(p.item.weight_kg for p in placed)
    if total_w > 1e-9:
        cog_x = sum(p.cx * p.item.weight_kg for p in placed) / total_w
        cog_y = sum(p.cy * p.item.weight_kg for p in placed) / total_w
        cog_z = sum(p.cz * p.item.weight_kg for p in placed) / total_w
    else:
        # Equal-volume fallback when all items have 0 kg weight
        total_v = sum(p.dx_mm * p.dy_mm * p.dz_mm for p in placed)
        cog_x = sum(p.cx * p.dx_mm * p.dy_mm * p.dz_mm for p in placed) / total_v
        cog_y = sum(p.cy * p.dx_mm * p.dy_mm * p.dz_mm for p in placed) / total_v
        cog_z = sum(p.cz * p.dx_mm * p.dy_mm * p.dz_mm for p in placed) / total_v

    off_x = cog_x - cx_target
    off_y = cog_y - cy_target
    # Percentage offset relative to half-span (0% = dead center, 100% = at wall)
    off_x_pct = (off_x / cx_target) * 100.0 if cx_target > 0 else 0.0
    off_y_pct = (off_y / cy_target) * 100.0 if cy_target > 0 else 0.0
    xy_radial = math.hypot(off_x, off_y)
    # Normalized XY eccentricity: hypot(off_x/half_L, off_y/half_W) * 100
    xy_offset_pct = math.hypot(off_x_pct, off_y_pct)
    z_ratio_pct = (cog_z / crate.inner_height_mm) * 100.0 if crate.inner_height_mm > 0 else 0.0

    if abs(off_x_pct) <= 10.0 and abs(off_y_pct) <= 10.0:
        rating, label = "balanced", "重心居中"
    elif abs(off_x_pct) <= 20.0 and abs(off_y_pct) <= 20.0:
        rating, label = "acceptable", "重心良好"
    else:
        rating, label = "off_center", "偏心提醒（建议现场复核配重）"

    return {
        "cog_x_mm": _r2(cog_x),
        "cog_y_mm": _r2(cog_y),
        "cog_z_mm": _r2(cog_z),
        "crate_center_x_mm": _r2(cx_target),
        "crate_center_y_mm": _r2(cy_target),
        "crate_center_z_mm": _r2(cz_target),
        "offset_x_mm": _r2(off_x),
        "offset_y_mm": _r2(off_y),
        "offset_x_pct": _r2(off_x_pct),
        "offset_y_pct": _r2(off_y_pct),
        "xy_radial_offset_mm": _r2(xy_radial),
        "xy_offset_pct": _r2(xy_offset_pct),
        "z_height_ratio_pct": _r2(z_ratio_pct),
        "balance_rating": rating,
        "balance_label": label,
    }


def _dedup_coords(coords: Sequence[float], upper_bound: float) -> list[float]:
    valid = sorted(c for c in coords if -EPS <= c <= upper_bound + EPS)
    out: list[float] = []
    for c in valid:
        clamped = max(0.0, min(upper_bound, c))
        if not out or clamped - out[-1] > 0.25:
            out.append(round(clamped, 3))
    return out


def _pack_items_into_crate(
    crate: CrateSpec,
    items: Sequence[PackingItem],
    gap_mm: float,
    mode: str,
) -> tuple[list[PlacedBox], list[PackingItem]]:
    """Pack as many items as possible into one crate using specified scoring mode."""
    placed: list[PlacedBox] = []
    unplaced: list[PackingItem] = []
    cur_weight_kg = 0.0
    cx_target = crate.inner_length_mm * 0.5
    cy_target = crate.inner_width_mm * 0.5

    for item in items:
        if cur_weight_kg + item.weight_kg > crate.max_payload_kg + 1e-6:
            unplaced.append(item)
            continue

        orientations = get_allowed_orientations(item)
        # Candidate z levels: floor (0.0) + top of every stackable placed box + gap_mm
        z_levels = _dedup_coords(
            [0.0]
            + [
                p.z2 + gap_mm
                for p in placed
                if p.item.stackable and p.item.weight_kg + 1e-6 >= item.weight_kg
            ],
            crate.inner_height_mm,
        )

        # Precompute running CoG sums for fast candidate CoG scoring
        sum_w = sum(p.item.weight_kg for p in placed)
        sum_wx = sum(p.cx * p.item.weight_kg for p in placed)
        sum_wy = sum(p.cy * p.item.weight_kg for p in placed)

        best_score: tuple[float, ...] | None = None
        best_choice: tuple[float, float, float, OrientationOption] | None = None

        for orient in orientations:
            dx, dy, dz = orient.dx_mm, orient.dy_mm, orient.dz_mm
            max_x = crate.inner_length_mm - dx
            max_y = crate.inner_width_mm - dy
            if max_x < -EPS or max_y < -EPS or dz > crate.inner_height_mm + EPS:
                continue

            raw_xs = [0.0, max_x, max_x * 0.5]
            raw_ys = [0.0, max_y, max_y * 0.5]
            for p in placed:
                raw_xs.extend([p.x_mm, p.x2 + gap_mm, p.x_mm - dx - gap_mm, p.x2 - dx])
                raw_ys.extend([p.y_mm, p.y2 + gap_mm, p.y_mm - dy - gap_mm, p.y2 - dy])

            xs = _dedup_coords(raw_xs, max_x)
            ys = _dedup_coords(raw_ys, max_y)

            for z in z_levels:
                if z + dz > crate.inner_height_mm + EPS:
                    continue
                for x in xs:
                    for y in ys:
                        if not _is_placement_feasible(
                            crate, placed, item, x, y, z, dx, dy, dz, gap_mm
                        ):
                            continue

                        # Compute post-placement CoG offset
                        new_w = sum_w + item.weight_kg
                        cand_cx = x + dx * 0.5
                        cand_cy = y + dy * 0.5
                        if new_w > 1e-9:
                            nx = (sum_wx + cand_cx * item.weight_kg) / new_w
                            ny = (sum_wy + cand_cy * item.weight_kg) / new_w
                        else:
                            nx, ny = cand_cx, cand_cy
                        cog_err = math.hypot(
                            (nx - cx_target) / max(cx_target, 1.0),
                            (ny - cy_target) / max(cy_target, 1.0),
                        )

                        # Fragility safety: avoid placing heavy items on top of high-fragility items
                        frag_pen = 0.0
                        if z > EPS:
                            for p in placed:
                                if abs((p.z2 + gap_mm) - z) <= 1.0 and _xy_overlap_area(
                                    x, y, x + dx, y + dy, p.x_mm, p.y_mm, p.x2, p.y2
                                ) > EPS:
                                    frag_pen += FRAGILITY_RANK.get(p.item.fragility_level, 1) * 10.0

                        # Height-level alignment bonus (encourages flat deck layers)
                        same_z_heights = [p.dz_mm for p in placed if abs(p.z_mm - z) <= 1.0]
                        height_mismatch = (
                            abs(dz - sum(same_z_heights) / len(same_z_heights))
                            if same_z_heights
                            else 0.0
                        )

                        # Prefer keeping non-stackable items on upper layers or edges if space allows,
                        # and stackable heavy items on floor
                        if mode == "compact_bl":
                            # Tight bottom-left-back packing maximizes total item fit count
                            score = (
                                z,
                                frag_pen,
                                z + dz,
                                x + y,
                                cog_err,
                            )
                        elif mode == "compact_yx":
                            score = (
                                z,
                                frag_pen,
                                y,
                                x,
                                cog_err,
                            )
                        elif mode == "height_band":
                            score = (
                                z,
                                frag_pen,
                                height_mismatch * 0.5 + (z + dz) * 0.25,
                                cog_err * 200.0 + (x + y) * 0.1,
                            )
                        else:  # "cog_balanced"
                            # Place low first, then strongly favor keeping CoG centered
                            # while keeping packing reasonably tight so later items still fit
                            edge_anchor = min(x, max_x - x) + min(y, max_y - y)
                            score = (
                                z,
                                frag_pen,
                                cog_err * 300.0 + edge_anchor * 0.15 + (z + dz) * 0.1,
                                x + y,
                            )

                        if best_score is None or score < best_score:
                            best_score = score
                            best_choice = (x, y, z, orient)

        if best_choice is not None:
            bx, by, bz, bor = best_choice
            placed.append(
                PlacedBox(
                    item=item,
                    x_mm=_r2(bx),
                    y_mm=_r2(by),
                    z_mm=_r2(bz),
                    dx_mm=bor.dx_mm,
                    dy_mm=bor.dy_mm,
                    dz_mm=bor.dz_mm,
                    orientation_code=bor.code,
                    orientation_label=bor.label,
                    yaw_deg=bor.yaw_deg,
                    is_upright=bor.is_upright,
                    is_inverted=bor.is_inverted,
                )
            )
            cur_weight_kg += item.weight_kg
        else:
            unplaced.append(item)

    return placed, unplaced


def _optimize_crate_cog(crate: CrateSpec, placed: list[PlacedBox], gap_mm: float) -> list[PlacedBox]:
    """Post-placement CoG centering pass that strictly preserves all hard constraints."""
    if not placed:
        return placed

    boxes = [replace(b) for b in placed]

    def _all_valid(candidate_boxes: Sequence[PlacedBox]) -> bool:
        report = verify_crate_placements(crate, candidate_boxes, gap_mm)
        return bool(report["passed"])

    # Step 1: Global rigid translation toward crate center (preserves all relative gaps & supports!)
    min_x = min(b.x_mm for b in boxes)
    max_x = max(b.x2 for b in boxes)
    min_y = min(b.y_mm for b in boxes)
    max_y = max(b.y2 for b in boxes)

    cog = _compute_cog_metrics(crate, boxes)
    shift_x = max(-min_x, min(crate.inner_length_mm - max_x, -cog["offset_x_mm"]))
    shift_y = max(-min_y, min(crate.inner_width_mm - max_y, -cog["offset_y_mm"]))
    if abs(shift_x) > 0.05 or abs(shift_y) > 0.05:
        shifted = [
            replace(b, x_mm=_r2(b.x_mm + shift_x), y_mm=_r2(b.y_mm + shift_y))
            for b in boxes
        ]
        if _all_valid(shifted):
            boxes = shifted

    # Step 2: Try mirroring elevated layers independently (X-flip / Y-flip / XY-flip) if valid & better
    z_levels = sorted({round(b.z_mm, 1) for b in boxes})
    if len(z_levels) >= 2:
        best_err = _compute_cog_metrics(crate, boxes)["xy_offset_pct"]
        for z_lvl in z_levels[1:]:
            layer_indices = [i for i, b in enumerate(boxes) if abs(b.z_mm - z_lvl) <= 1.0]
            if not layer_indices:
                continue
            for fx, fy in ((True, False), (False, True), (True, True)):
                trial = [replace(b) for b in boxes]
                for i in layer_indices:
                    b = trial[i]
                    nx = _r2(crate.inner_length_mm - b.x2) if fx else b.x_mm
                    ny = _r2(crate.inner_width_mm - b.y2) if fy else b.y_mm
                    trial[i] = replace(b, x_mm=nx, y_mm=ny)
                if _all_valid(trial):
                    err = _compute_cog_metrics(crate, trial)["xy_offset_pct"]
                    if err < best_err - 0.05:
                        boxes = trial
                        best_err = err

    # Step 3: Coordinate-wise individual box nudge (for boxes with no upper load, slide smoothly to balance CoG)
    total_w = sum(b.item.weight_kg for b in boxes)
    if total_w > 1e-9:
        for _pass in range(4):
            improved = False
            # Order by weight descending so heaviest movable items pull CoG cleanly first
            order = sorted(range(len(boxes)), key=lambda i: -boxes[i].item.weight_kg)
            for idx in order:
                b = boxes[idx]
                if b.item.weight_kg <= 1e-9:
                    continue
                # Skip boxes that directly carry another box above them (keep support columns intact)
                has_upper = any(
                    j != idx
                    and boxes[j].z_mm >= b.z2 - EPS
                    and _xy_overlap_area(
                        b.x_mm, b.y_mm, b.x2, b.y2,
                        boxes[j].x_mm, boxes[j].y_mm, boxes[j].x2, boxes[j].y2,
                    ) > EPS
                    for j in range(len(boxes))
                )
                if has_upper:
                    continue

                # Compute desired X shift to zero out crate X CoG error
                cur_cog = _compute_cog_metrics(crate, boxes)
                for axis in ("x", "y"):
                    cur_off = cur_cog["offset_x_mm"] if axis == "x" else cur_cog["offset_y_mm"]
                    if abs(cur_off) < 0.2:
                        continue
                    desired_delta = -(cur_off * total_w) / b.item.weight_kg
                    # Binary-search largest feasible step along desired_delta toward 0 CoG offset
                    best_trial: PlacedBox | None = None
                    best_abs_off = abs(cur_off)
                    for frac in (1.0, 0.75, 0.5, 0.35, 0.2, 0.1, 0.05):
                        step = desired_delta * frac
                        if axis == "x":
                            nx = _r2(max(0.0, min(crate.inner_length_mm - b.dx_mm, b.x_mm + step)))
                            ny = b.y_mm
                        else:
                            nx = b.x_mm
                            ny = _r2(max(0.0, min(crate.inner_width_mm - b.dy_mm, b.y_mm + step)))
                        if abs(nx - b.x_mm) < 0.1 and abs(ny - b.y_mm) < 0.1:
                            continue
                        if _is_placement_feasible(
                            crate, boxes, b.item, nx, ny, b.z_mm, b.dx_mm, b.dy_mm, b.dz_mm,
                            gap_mm, ignore_indices={idx}
                        ):
                            trial_box = replace(b, x_mm=nx, y_mm=ny)
                            trial_list = list(boxes)
                            trial_list[idx] = trial_box
                            t_cog = _compute_cog_metrics(crate, trial_list)
                            t_off = abs(t_cog["offset_x_mm"] if axis == "x" else t_cog["offset_y_mm"])
                            if t_off < best_abs_off - 0.05:
                                best_abs_off = t_off
                                best_trial = trial_box
                                break
                    if best_trial is not None:
                        boxes[idx] = best_trial
                        b = best_trial
                        cur_cog = _compute_cog_metrics(crate, boxes)
                        improved = True

            # One more tiny global rigid shift after individual nudges
            min_x = min(b.x_mm for b in boxes)
            max_x = max(b.x2 for b in boxes)
            min_y = min(b.y_mm for b in boxes)
            max_y = max(b.y2 for b in boxes)
            cog = _compute_cog_metrics(crate, boxes)
            sx = max(-min_x, min(crate.inner_length_mm - max_x, -cog["offset_x_mm"]))
            sy = max(-min_y, min(crate.inner_width_mm - max_y, -cog["offset_y_mm"]))
            if abs(sx) > 0.1 or abs(sy) > 0.1:
                shifted = [replace(b, x_mm=_r2(b.x_mm + sx), y_mm=_r2(b.y_mm + sy)) for b in boxes]
                if _all_valid(shifted):
                    boxes = shifted
                    improved = True
            if not improved:
                break

    return boxes


def verify_crate_placements(
    crate: CrateSpec,
    placed: Sequence[PlacedBox],
    gap_mm: float,
) -> dict[str, Any]:
    """Independent strict verifier for every hard constraint in one crate."""
    out_of_bounds_count = 0
    overlap_pair_count = 0
    gap_violation_count = 0
    orientation_violation_count = 0
    non_stackable_violation_count = 0
    heavy_on_light_violation_count = 0
    unsupported_count = 0
    min_clearance_mm: float | None = None

    total_weight_kg = sum(p.item.weight_kg for p in placed)
    weight_ok = total_weight_kg <= crate.max_payload_kg + 1e-6

    for i, a in enumerate(placed):
        if (
            a.x_mm < -EPS
            or a.y_mm < -EPS
            or a.z_mm < -EPS
            or a.x2 > crate.inner_length_mm + EPS
            or a.y2 > crate.inner_width_mm + EPS
            or a.z2 > crate.inner_height_mm + EPS
        ):
            out_of_bounds_count += 1

        # Orientation rule check
        if a.item.orientation_rule == "this_way_up":
            if (not a.is_upright) or a.is_inverted or abs(a.dz_mm - a.item.height_mm) > 0.05:
                orientation_violation_count += 1
        elif a.item.orientation_rule == "no_invert":
            if a.is_inverted or (not a.is_upright) or abs(a.dz_mm - a.item.height_mm) > 0.05:
                orientation_violation_count += 1

        # Support check when elevated
        if a.z_mm > EPS:
            sup_area = 0.0
            for j, b in enumerate(placed):
                if i == j:
                    continue
                if abs((b.z2 + gap_mm) - a.z_mm) <= 1.0:
                    sup_area += _xy_overlap_area(
                        a.x_mm, a.y_mm, a.x2, a.y2, b.x_mm, b.y_mm, b.x2, b.y2
                    )
            if sup_area < (a.dx_mm * a.dy_mm) * 0.55 - EPS:
                unsupported_count += 1

        # Pairwise checks
        for j in range(i + 1, len(placed)):
            b = placed[j]
            dx_sep = max(b.x_mm - a.x2, a.x_mm - b.x2)
            dy_sep = max(b.y_mm - a.y2, a.y_mm - b.y2)
            dz_sep = max(b.z_mm - a.z2, a.z_mm - b.z2)
            sep = max(dx_sep, dy_sep, dz_sep)
            if min_clearance_mm is None or sep < min_clearance_mm:
                min_clearance_mm = sep
            if sep < -EPS:
                overlap_pair_count += 1
            if sep < gap_mm - 0.05:
                gap_violation_count += 1

            ov_xy = _xy_overlap_area(a.x_mm, a.y_mm, a.x2, a.y2, b.x_mm, b.y_mm, b.x2, b.y2)
            if ov_xy > EPS:
                if a.z_mm >= b.z2 - EPS:
                    # a above b
                    if not b.item.stackable:
                        non_stackable_violation_count += 1
                    if a.item.weight_kg > b.item.weight_kg + 1e-6:
                        heavy_on_light_violation_count += 1
                elif b.z_mm >= a.z2 - EPS:
                    # b above a
                    if not a.item.stackable:
                        non_stackable_violation_count += 1
                    if b.item.weight_kg > a.item.weight_kg + 1e-6:
                        heavy_on_light_violation_count += 1

    passed = (
        out_of_bounds_count == 0
        and overlap_pair_count == 0
        and gap_violation_count == 0
        and orientation_violation_count == 0
        and non_stackable_violation_count == 0
        and heavy_on_light_violation_count == 0
        and unsupported_count == 0
        and weight_ok
    )

    return {
        "passed": passed,
        "bounds_ok": out_of_bounds_count == 0,
        "no_overlap_ok": overlap_pair_count == 0,
        "gap_ok": gap_violation_count == 0,
        "orientation_ok": orientation_violation_count == 0,
        "stacking_ok": non_stackable_violation_count == 0 and unsupported_count == 0,
        "heavy_bottom_ok": heavy_on_light_violation_count == 0,
        "weight_ok": weight_ok,
        "out_of_bounds_count": out_of_bounds_count,
        "overlap_pair_count": overlap_pair_count,
        "gap_violation_count": gap_violation_count,
        "orientation_violation_count": orientation_violation_count,
        "non_stackable_violation_count": non_stackable_violation_count,
        "heavy_on_light_violation_count": heavy_on_light_violation_count,
        "unsupported_count": unsupported_count,
        "min_clearance_mm": _r2(min_clearance_mm) if min_clearance_mm is not None else None,
    }


def _assign_layers(placed: list[PlacedBox]) -> list[dict[str, Any]]:
    """Group placed boxes into horizontal layers by base Z coordinate (ascending)."""
    if not placed:
        return []
    z_groups: list[float] = []
    for b in sorted(placed, key=lambda p: (p.z_mm, p.y_mm, p.x_mm)):
        if not z_groups or b.z_mm - z_groups[-1] > 1.0:
            z_groups.append(b.z_mm)

    for b in placed:
        best_idx = 1
        best_diff = float("inf")
        for idx, z0 in enumerate(z_groups, start=1):
            d = abs(b.z_mm - z0)
            if d < best_diff:
                best_diff = d
                best_idx = idx
        b.layer_index = best_idx

    layers_out: list[dict[str, Any]] = []
    for idx, z0 in enumerate(z_groups, start=1):
        layer_boxes = [b for b in placed if b.layer_index == idx]
        layer_boxes.sort(key=lambda p: (p.y_mm, p.x_mm, p.item.task_code))
        z_start = min(b.z_mm for b in layer_boxes)
        z_end = max(b.z2 for b in layer_boxes)
        layer_weight = sum(b.item.weight_kg for b in layer_boxes)
        if layer_weight > 1e-9:
            l_cog_x = sum(b.cx * b.item.weight_kg for b in layer_boxes) / layer_weight
            l_cog_y = sum(b.cy * b.item.weight_kg for b in layer_boxes) / layer_weight
        else:
            l_cog_x = sum(b.cx for b in layer_boxes) / len(layer_boxes)
            l_cog_y = sum(b.cy for b in layer_boxes) / len(layer_boxes)

        # Tall items from lower layers protruding vertically into this layer's Z band
        protruding = [
            {
                "item_uid": b.item.item_uid,
                "task_code": b.item.task_code,
                "label_name": b.item.label_name,
                "origin_layer_index": b.layer_index,
                "x_mm": _r2(b.x_mm),
                "y_mm": _r2(b.y_mm),
                "dx_mm": _r2(b.dx_mm),
                "dy_mm": _r2(b.dy_mm),
                "z_end_mm": _r2(b.z2),
            }
            for b in placed
            if b.layer_index < idx and b.z2 > z_start + EPS
        ]

        layers_out.append(
            {
                "layer_index": idx,
                "layer_code": f"L{idx}",
                "z_start_mm": _r2(z_start),
                "z_end_mm": _r2(z_end),
                "layer_height_mm": _r2(z_end - z_start),
                "item_count": len(layer_boxes),
                "layer_weight_kg": _r3(layer_weight),
                "layer_cog_x_mm": _r2(l_cog_x),
                "layer_cog_y_mm": _r2(l_cog_y),
                "item_uids": [b.item.item_uid for b in layer_boxes],
                "protruding_items": protruding,
            }
        )
    return layers_out


def _estimate_crate_filler_materials(
    crate: CrateSpec,
    placed: Sequence[PlacedBox],
    layers: Sequence[Mapping[str, Any]],
    gap_mm: float,
) -> dict[str, Any]:
    """Estimate filler / cushioning materials from exact void & gap volumes (mm³ -> L & m³)."""
    inner_vol_mm3 = crate.volume_mm3
    items_vol_mm3 = sum(b.dx_mm * b.dy_mm * b.dz_mm for b in placed)
    total_void_mm3 = max(0.0, inner_vol_mm3 - items_vol_mm3)

    # 1. Interlayer EPE buffer pads between layers (thickness = gap_mm)
    interlayer_pad_count = max(0, len(layers) - 1)
    interlayer_vol_mm3 = (
        interlayer_pad_count * crate.inner_length_mm * crate.inner_width_mm * gap_mm
        if gap_mm > 0
        else 0.0
    )
    interlayer_vol_mm3 = min(interlayer_vol_mm3, total_void_mm3)
    interlayer_area_m2 = (
        (interlayer_pad_count * crate.inner_length_mm * crate.inner_width_mm) / 1_000_000.0
        if gap_mm > 0
        else 0.0
    )

    # 2. Horizontal inter-item buffer divider strips (approximated by half-perimeter strip per item where gap applies)
    rem_after_interlayer = max(0.0, total_void_mm3 - interlayer_vol_mm3)
    raw_divider_vol_mm3 = 0.0
    raw_divider_area_mm2 = 0.0
    if gap_mm > 0 and len(placed) > 1:
        for layer in layers:
            l_uids = set(layer["item_uids"])
            if len(l_uids) <= 1:
                continue
            l_boxes = [b for b in placed if b.item.item_uid in l_uids]
            # Half-perimeter interior separation estimate: (sum of side faces / 2) * gap * 0.5
            for b in l_boxes:
                face_area_mm2 = (b.dx_mm + b.dy_mm) * b.dz_mm * 0.5
                raw_divider_area_mm2 += face_area_mm2
                raw_divider_vol_mm3 += face_area_mm2 * gap_mm
    inter_item_vol_mm3 = min(raw_divider_vol_mm3, rem_after_interlayer)
    inter_item_area_m2 = (
        (inter_item_vol_mm3 / gap_mm) / 1_000_000.0 if gap_mm > 0 else 0.0
    )

    # 3. Remaining perimeter & headroom void filling (cushion blocks / air pillows / EPE blocks)
    perimeter_void_mm3 = max(0.0, total_void_mm3 - interlayer_vol_mm3 - inter_item_vol_mm3)

    items_list = [
        {
            "category": "inter_item_divider",
            "name": f"件间缓冲隔条（EPE 珍珠棉，厚 {_r2(gap_mm)} mm）",
            "thickness_mm": _r2(gap_mm),
            "area_m2": _r3(inter_item_area_m2),
            "volume_mm3": _r2(inter_item_vol_mm3),
            "volume_l": _r2(inter_item_vol_mm3 / MM3_PER_LITER),
            "volume_m3": _r4(inter_item_vol_mm3 / MM3_PER_M3),
            "note": "隔离同层相邻箱件，确保满足件间缓冲间隙",
        },
        {
            "category": "interlayer_pad",
            "name": f"层间缓冲垫板（EPE 整板，厚 {_r2(gap_mm)} mm × {interlayer_pad_count} 张）",
            "thickness_mm": _r2(gap_mm),
            "sheet_count": interlayer_pad_count,
            "sheet_size_mm": f"{_r2(crate.inner_length_mm)}×{_r2(crate.inner_width_mm)}",
            "area_m2": _r3(interlayer_area_m2),
            "volume_mm3": _r2(interlayer_vol_mm3),
            "volume_l": _r2(interlayer_vol_mm3 / MM3_PER_LITER),
            "volume_m3": _r4(interlayer_vol_mm3 / MM3_PER_M3),
            "note": "铺设于各堆叠层之间，分散上层荷载并防滑动",
        },
        {
            "category": "perimeter_void_fill",
            "name": "箱壁四周及顶部余量填充（EPE 缓冲块 / 气柱袋）",
            "thickness_mm": None,
            "area_m2": None,
            "volume_mm3": _r2(perimeter_void_mm3),
            "volume_l": _r2(perimeter_void_mm3 / MM3_PER_LITER),
            "volume_m3": _r4(perimeter_void_mm3 / MM3_PER_M3),
            "note": "填实四周与顶盖空隙，防止运输途中箱件移位与偏心",
        },
    ]

    return {
        "volume_conversion_note": "1 L = 1,000,000 mm³，1 m³ = 1,000 L",
        "crate_inner_volume_mm3": _r2(inner_vol_mm3),
        "crate_inner_volume_l": _r2(inner_vol_mm3 / MM3_PER_LITER),
        "items_volume_mm3": _r2(items_vol_mm3),
        "items_volume_l": _r2(items_vol_mm3 / MM3_PER_LITER),
        "total_void_volume_mm3": _r2(total_void_mm3),
        "total_void_volume_l": _r2(total_void_mm3 / MM3_PER_LITER),
        "total_void_volume_m3": _r4(total_void_mm3 / MM3_PER_M3),
        "materials": items_list,
    }


def _generate_item_orderings(items: Sequence[PackingItem]) -> list[tuple[str, list[PackingItem]]]:
    """Generate deterministic candidate item sorting orders honoring heavy-bottom & stackable-bottom."""
    base = list(items)
    orderings: list[tuple[str, list[PackingItem]]] = [
        (
            "stackable_heavy_vol",
            sorted(
                base,
                key=lambda it: (
                    0 if it.stackable else 1,
                    -it.weight_kg,
                    -it.volume_mm3,
                    -max(it.length_mm, it.width_mm, it.height_mm),
                    it.item_uid,
                ),
            ),
        ),
        (
            "heavy_first_stackable",
            sorted(
                base,
                key=lambda it: (
                    -it.weight_kg,
                    0 if it.stackable else 1,
                    -it.length_mm * it.width_mm,
                    -it.height_mm,
                    it.item_uid,
                ),
            ),
        ),
        (
            "heavy_first_height_band",
            sorted(
                base,
                key=lambda it: (
                    0 if it.stackable else 1,
                    -it.weight_kg,
                    -it.height_mm,
                    -it.length_mm * it.width_mm,
                    it.item_uid,
                ),
            ),
        ),
        (
            "heavy_vol_fragility",
            sorted(
                base,
                key=lambda it: (
                    0 if it.stackable else 1,
                    FRAGILITY_RANK.get(it.fragility_level, 1),
                    -it.weight_kg,
                    -it.volume_mm3,
                    it.item_uid,
                ),
            ),
        ),
        (
            "vol_heavy_mixed",
            sorted(
                base,
                key=lambda it: (
                    -it.weight_kg,
                    -it.volume_mm3,
                    0 if it.stackable else 1,
                    it.item_uid,
                ),
            ),
        ),
    ]
    # Deduplicate identical UID orderings to avoid redundant work
    seen: set[tuple[str, ...]] = set()
    unique_orderings: list[tuple[str, list[PackingItem]]] = []
    for name, seq in orderings:
        key = tuple(it.item_uid for it in seq)
        if key not in seen:
            seen.add(key)
            unique_orderings.append((name, seq))
    return unique_orderings


def _evaluate_crate_sequence(
    crate_seq: Sequence[CrateSpec],
    items: Sequence[PackingItem],
    gap_mm: float,
    mode: str,
) -> tuple[list[tuple[CrateSpec, list[PlacedBox]]], list[PackingItem]]:
    remaining = list(items)
    used: list[tuple[CrateSpec, list[PlacedBox]]] = []
    for crate in crate_seq:
        if not remaining:
            break
        placed, leftover = _pack_items_into_crate(crate, remaining, gap_mm, mode)
        if placed:
            placed = _optimize_crate_cog(crate, placed, gap_mm)
            used.append((crate, placed))
            remaining = leftover
    return used, remaining


def _score_solution(
    used_crates: Sequence[tuple[CrateSpec, list[PlacedBox]]],
    unplaced: Sequence[PackingItem],
    gap_mm: float,
) -> tuple[int, int, int, float, float, float]:
    """Lexicographic maximization tuple matching required optimization priority:
       1. Valid hard constraints (1 > 0)
       2. Placed count maximized (装得下)
       3. Used crate count minimized (外箱数量最少)
       4. Overall volume utilization maximized (利用率最高)
       5. Center of gravity horizontal offset minimized (重心居中)
       6. Center of gravity height ratio minimized (低重心更稳)
    """
    all_ok = 1
    total_placed = 0
    total_crate_vol = 0.0
    total_item_vol = 0.0
    cog_xy_offsets: list[float] = []
    cog_z_ratios: list[float] = []

    for crate, boxes in used_crates:
        rep = verify_crate_placements(crate, boxes, gap_mm)
        if not rep["passed"]:
            all_ok = 0
        total_placed += len(boxes)
        total_crate_vol += crate.volume_mm3
        total_item_vol += sum(b.dx_mm * b.dy_mm * b.dz_mm for b in boxes)
        cog = _compute_cog_metrics(crate, boxes)
        cog_xy_offsets.append(cog["xy_offset_pct"])
        cog_z_ratios.append(cog["z_height_ratio_pct"])

    util_pct = (total_item_vol / total_crate_vol * 100.0) if total_crate_vol > 0 else 0.0
    avg_xy_off = sum(cog_xy_offsets) / len(cog_xy_offsets) if cog_xy_offsets else 0.0
    avg_z_ratio = sum(cog_z_ratios) / len(cog_z_ratios) if cog_z_ratios else 0.0

    return (
        all_ok,
        total_placed,
        -len(used_crates),
        round(util_pct, 4),
        -round(avg_xy_off, 4),
        -round(avg_z_ratio, 4),
    )


def _build_candidate_crate_sequences(crate_slots: Sequence[CrateSpec]) -> list[list[CrateSpec]]:
    """Build candidate crate orderings / subsets prioritizing fewest crates & highest utilization."""
    candidates: list[list[CrateSpec]] = []
    seen_sigs: set[tuple[tuple[float, float, float, float], ...]] = set()

    def _add(seq: Sequence[CrateSpec]) -> None:
        sig = tuple(
            (c.inner_length_mm, c.inner_width_mm, c.inner_height_mm, c.max_payload_kg)
            for c in seq
        )
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            candidates.append(list(seq))

    # 1. Single-crate trials for every distinct crate spec (ascending volume -> max utilization first!)
    sorted_asc = sorted(crate_slots, key=lambda c: (c.volume_mm3, c.max_payload_kg))
    sorted_desc = list(reversed(sorted_asc))
    for c in sorted_asc:
        _add([c])

    # 2. Multi-crate full sequences (desc = largest first, asc = smallest first, original order)
    if len(crate_slots) > 1:
        _add(sorted_desc)
        _add(sorted_asc)
        _add(list(crate_slots))

        # 3. For small crate pools (<= 6), also try exact 2-crate and 3-crate combinations
        #    so we can discover tighter subsets (e.g., 2 medium crates > 1 large + 1 large).
        if len(crate_slots) <= 6:
            for k in (2, 3):
                if k < len(crate_slots):
                    for comb in itertools.combinations(sorted_desc, k):
                        _add(comb)
                        if len(candidates) >= 24:
                            break
                if len(candidates) >= 24:
                    break

    return candidates


def _diagnose_unplaced_item(
    item: PackingItem,
    all_crates: Sequence[CrateSpec],
    used_crates: Sequence[tuple[CrateSpec, list[PlacedBox]]],
    gap_mm: float,
) -> dict[str, Any]:
    orientations = get_allowed_orientations(item)
    max_crate = max(all_crates, key=lambda c: c.volume_mm3)
    max_payload_crate = max(all_crates, key=lambda c: c.max_payload_kg)

    fits_any_geometry = False
    for c in all_crates:
        for o in orientations:
            if (
                o.dx_mm <= c.inner_length_mm + EPS
                and o.dy_mm <= c.inner_width_mm + EPS
                and o.dz_mm <= c.inner_height_mm + EPS
            ):
                fits_any_geometry = True
                break
        if fits_any_geometry:
            break

    fits_any_payload = item.weight_kg <= max_payload_crate.max_payload_kg + 1e-6

    rule_label = ORIENTATION_RULE_LABELS.get(item.orientation_rule, item.orientation_rule)

    if not fits_any_geometry:
        # Find minimum bounding requirement under allowed orientations
        req_dims = min(
            orientations,
            key=lambda o: (max(o.dx_mm, o.dy_mm, o.dz_mm), o.dz_mm),
        )
        reason_code = "OVERSIZE_DIMENSIONS"
        reason = (
            f"单件尺寸 {_r2(item.length_mm)}×{_r2(item.width_mm)}×{_r2(item.height_mm)} mm"
            f"（朝向限制「{rule_label}」）超过已选所有外箱的最大内净尺寸"
            f"（最大外箱「{max_crate.name}」为 "
            f"{_r2(max_crate.inner_length_mm)}×{_r2(max_crate.inner_width_mm)}×{_r2(max_crate.inner_height_mm)} mm）。"
        )
        suggestion = (
            f"建议更换内净尺寸至少 {_r2(req_dims.dx_mm)}×{_r2(req_dims.dy_mm)}×{_r2(req_dims.dz_mm)} mm 的更大外箱"
            + ("，或评估是否可放宽朝向限制" if item.orientation_rule != "any" else "")
            + "。"
        )
    elif not fits_any_payload:
        reason_code = "OVERWEIGHT_SINGLE_ITEM"
        reason = (
            f"单件重量 {_r3(item.weight_kg)} kg 超过已选所有外箱的最大承重上限"
            f"（最大承重外箱「{max_payload_crate.name}」上限 {_r2(max_payload_crate.max_payload_kg)} kg）。"
        )
        suggestion = f"建议更换承重上限 ≥ {_r2(item.weight_kg)} kg 的重型木箱或专项承重外箱。"
    else:
        # Fits individually, so ran out of total capacity / payload / stacking room across selected crates
        all_payload_full = all(
            sum(b.item.weight_kg for b in boxes) + item.weight_kg > c.max_payload_kg + 1e-6
            for c, boxes in used_crates
        ) if used_crates else False
        if all_payload_full:
            reason_code = "PAYLOAD_CAPACITY_EXCEEDED"
            reason = (
                f"箱件重 {_r3(item.weight_kg)} kg，加入现有外箱后将超过外箱承重上限。"
            )
            suggestion = "建议增配 1 个外箱分摊载重，或换用更高承重上限的外箱。"
        else:
            reason_code = "INSUFFICIENT_SPACE_OR_CONSTRAINTS"
            reason = (
                f"已选 {len(all_crates)} 个外箱在满足件间缓冲间隙 {_r2(gap_mm)} mm、"
                f"朝向限制「{rule_label}」、不可堆叠及重下轻上约束后，剩余空间不足以装入该件。"
            )
            suggestion = "建议增加外箱数量（加箱），或换用内尺寸更大的外箱。"

    return {
        "item_uid": item.item_uid,
        "source_type": item.source_type,
        "task_id": item.task_id,
        "task_code": item.task_code,
        "label_name": item.label_name,
        "length_mm": _r2(item.length_mm),
        "width_mm": _r2(item.width_mm),
        "height_mm": _r2(item.height_mm),
        "weight_kg": _r3(item.weight_kg),
        "weight_source_g": item.weight_source_g,
        "orientation_rule": item.orientation_rule,
        "orientation_rule_label": rule_label,
        "stackable": item.stackable,
        "fragility_level": item.fragility_level,
        "fragility_label": FRAGILITY_LABELS.get(item.fragility_level, item.fragility_level),
        "reason_code": reason_code,
        "reason": reason,
        "suggestion": suggestion,
    }


def solve_crate_loading(
    crates: Sequence[Mapping[str, Any]],
    items: Sequence[Mapping[str, Any]],
    gap_mm: float = DEFAULT_GAP_MM,
) -> dict[str, Any]:
    """Run the 3D outer crate loading heuristic solver and return full verified plan JSON."""
    gap_val = _r2(_parse_non_negative_float(gap_mm, "件间缓冲间隙", "mm"))
    crate_slots = _expand_crates(crates)
    parsed_items = _parse_items(items)

    orderings = _generate_item_orderings(parsed_items)
    crate_sequences = _build_candidate_crate_sequences(crate_slots)
    modes = ("cog_balanced", "compact_bl", "height_band", "compact_yx")

    best_score: tuple[int, int, int, float, float, float] | None = None
    best_used: list[tuple[CrateSpec, list[PlacedBox]]] = []
    best_unplaced: list[PackingItem] = list(parsed_items)
    best_strategy_label = ""

    # Search single-crate sequences first; if any fits all items in 1 crate, we still compare all
    # 1-crate options (to maximize utilization & CoG balance) and can skip multi-crate sequences!
    all_fit_min_crates: int | None = None

    for c_seq in crate_sequences:
        if all_fit_min_crates is not None and len(c_seq) > all_fit_min_crates:
            continue
        for ord_name, ordered_items in orderings:
            for mode in modes:
                used, leftover = _evaluate_crate_sequence(c_seq, ordered_items, gap_val, mode)
                sc = _score_solution(used, leftover, gap_val)
                if sc[0] == 1 and len(leftover) == 0:
                    used_cnt = len(used)
                    if all_fit_min_crates is None or used_cnt < all_fit_min_crates:
                        all_fit_min_crates = used_cnt
                if best_score is None or sc > best_score:
                    best_score = sc
                    best_used = used
                    best_unplaced = leftover
                    best_strategy_label = f"{ord_name}/{mode}"

    # Build structured output per used crate
    crates_out: list[dict[str, Any]] = []
    all_verifications_passed = True
    total_placed_count = 0
    total_placed_weight_kg = 0.0
    total_crate_inner_vol_mm3 = 0.0
    total_items_vol_mm3 = 0.0
    total_void_vol_mm3 = 0.0
    total_inter_item_vol_mm3 = 0.0
    total_interlayer_vol_mm3 = 0.0
    total_perimeter_vol_mm3 = 0.0
    total_interlayer_sheets = 0

    for crate_idx, (crate, boxes) in enumerate(best_used, start=1):
        crate_code = f"C{crate_idx}"
        layers = _assign_layers(boxes)
        verification = verify_crate_placements(crate, boxes, gap_val)
        if not verification["passed"]:
            all_verifications_passed = False

        cog = _compute_cog_metrics(crate, boxes)
        filler = _estimate_crate_filler_materials(crate, boxes, layers, gap_val)

        crate_weight_kg = sum(b.item.weight_kg for b in boxes)
        gross_weight_kg = crate_weight_kg + crate.tare_weight_kg
        payload_util_pct = (
            (crate_weight_kg / crate.max_payload_kg) * 100.0 if crate.max_payload_kg > 0 else 0.0
        )
        items_vol = sum(b.dx_mm * b.dy_mm * b.dz_mm for b in boxes)
        vol_util_pct = (items_vol / crate.volume_mm3) * 100.0 if crate.volume_mm3 > 0 else 0.0

        total_placed_count += len(boxes)
        total_placed_weight_kg += crate_weight_kg
        total_crate_inner_vol_mm3 += crate.volume_mm3
        total_items_vol_mm3 += items_vol
        total_void_vol_mm3 += filler["total_void_volume_mm3"]
        total_inter_item_vol_mm3 += filler["materials"][0]["volume_mm3"]
        total_interlayer_vol_mm3 += filler["materials"][1]["volume_mm3"]
        total_perimeter_vol_mm3 += filler["materials"][2]["volume_mm3"]
        total_interlayer_sheets += int(filler["materials"][1].get("sheet_count") or 0)

        placements_out = []
        for seq_no, b in enumerate(
            sorted(boxes, key=lambda p: (p.layer_index, p.y_mm, p.x_mm, p.item.task_code)),
            start=1,
        ):
            placements_out.append(
                {
                    "seq_no": seq_no,
                    "crate_code": crate_code,
                    "layer_index": b.layer_index,
                    "layer_code": f"L{b.layer_index}",
                    "item_uid": b.item.item_uid,
                    "source_type": b.item.source_type,
                    "task_id": b.item.task_id,
                    "task_code": b.item.task_code,
                    "label_name": b.item.label_name,
                    "orig_length_mm": _r2(b.item.length_mm),
                    "orig_width_mm": _r2(b.item.width_mm),
                    "orig_height_mm": _r2(b.item.height_mm),
                    "x_mm": _r2(b.x_mm),
                    "y_mm": _r2(b.y_mm),
                    "z_mm": _r2(b.z_mm),
                    "placed_length_mm": _r2(b.dx_mm),
                    "placed_width_mm": _r2(b.dy_mm),
                    "placed_height_mm": _r2(b.dz_mm),
                    "orientation_code": b.orientation_code,
                    "orientation_label": b.orientation_label,
                    "yaw_deg": b.yaw_deg,
                    "is_upright": b.is_upright,
                    "is_inverted": b.is_inverted,
                    "orientation_rule": b.item.orientation_rule,
                    "orientation_rule_label": ORIENTATION_RULE_LABELS.get(
                        b.item.orientation_rule, b.item.orientation_rule
                    ),
                    "stackable": b.item.stackable,
                    "fragility_level": b.item.fragility_level,
                    "fragility_label": FRAGILITY_LABELS.get(
                        b.item.fragility_level, b.item.fragility_level
                    ),
                    "weight_kg": _r3(b.item.weight_kg),
                    "weight_source_g": b.item.weight_source_g,
                    "volume_l": _r2((b.dx_mm * b.dy_mm * b.dz_mm) / MM3_PER_LITER),
                }
            )

        crates_out.append(
            {
                "crate_index": crate_idx,
                "crate_code": crate_code,
                "crate_id": crate.crate_id,
                "name": crate.name,
                "crate_type": crate.crate_type,
                "crate_type_label": CRATE_TYPE_LABELS.get(crate.crate_type, crate.crate_type),
                "inner_length_mm": _r2(crate.inner_length_mm),
                "inner_width_mm": _r2(crate.inner_width_mm),
                "inner_height_mm": _r2(crate.inner_height_mm),
                "max_payload_kg": _r3(crate.max_payload_kg),
                "tare_weight_kg": _r3(crate.tare_weight_kg),
                "item_count": len(boxes),
                "layer_count": len(layers),
                "total_weight_kg": _r3(crate_weight_kg),
                "gross_weight_kg": _r3(gross_weight_kg),
                "payload_utilization_pct": _r2(payload_util_pct),
                "volume_utilization_pct": _r2(vol_util_pct),
                "center_of_gravity": cog,
                "verification": verification,
                "filler_materials": filler,
                "layers": layers,
                "placements": placements_out,
            }
        )

    unplaced_out = [
        _diagnose_unplaced_item(it, crate_slots, best_used, gap_val)
        for it in best_unplaced
    ]

    # Strict accounting invariant: zero silent drops
    no_silent_drop_ok = (total_placed_count + len(unplaced_out)) == len(parsed_items)

    overall_util_pct = (
        (total_items_vol_mm3 / total_crate_inner_vol_mm3) * 100.0
        if total_crate_inner_vol_mm3 > 0
        else 0.0
    )
    total_input_weight_kg = sum(it.weight_kg for it in parsed_items)

    recommendations: list[str] = []
    if unplaced_out:
        oversize = [u for u in unplaced_out if u["reason_code"] == "OVERSIZE_DIMENSIONS"]
        overweight = [u for u in unplaced_out if u["reason_code"] == "OVERWEIGHT_SINGLE_ITEM"]
        space_full = [
            u
            for u in unplaced_out
            if u["reason_code"] not in ("OVERSIZE_DIMENSIONS", "OVERWEIGHT_SINGLE_ITEM")
        ]
        if oversize:
            codes = "、".join(u["task_code"] for u in oversize)
            max_req_l = max(u["length_mm"] for u in oversize)
            max_req_w = max(u["width_mm"] for u in oversize)
            max_req_h = max(u["height_mm"] for u in oversize)
            recommendations.append(
                f"超大件无法装入（{codes}）：单件尺寸超过当前所选外箱最大内尺寸，建议更换内尺寸 ≥ "
                f"{_r2(max_req_l)}×{_r2(max_req_w)}×{_r2(max_req_h)} mm 的更大外箱。"
            )
        if overweight:
            codes = "、".join(u["task_code"] for u in overweight)
            max_req_kg = max(u["weight_kg"] for u in overweight)
            recommendations.append(
                f"超重件无法装入（{codes}）：单件重量超过外箱承重上限，建议更换承重 ≥ {_r2(max_req_kg)} kg 的重型外箱。"
            )
        if space_full:
            codes = "、".join(u["task_code"] for u in space_full)
            recommendations.append(
                f"空间/承重不足导致 {len(space_full)} 件未能装入（{codes}）：建议增配外箱数量（加箱）或换用更大外箱。"
            )
    else:
        for c in crates_out:
            if c["center_of_gravity"]["balance_rating"] == "off_center":
                recommendations.append(
                    f"外箱 {c['crate_code']}（{c['name']}）重心偏移较大"
                    f"（X {c['center_of_gravity']['offset_x_pct']:+.1f}%，Y {c['center_of_gravity']['offset_y_pct']:+.1f}%），"
                    "建议现场装车时核对配重或调整摆放位置。"
                )

    overall_filler = {
        "volume_conversion_note": "1 L = 1,000,000 mm³，1 m³ = 1,000 L",
        "total_crate_inner_volume_l": _r2(total_crate_inner_vol_mm3 / MM3_PER_LITER),
        "total_items_volume_l": _r2(total_items_vol_mm3 / MM3_PER_LITER),
        "total_void_volume_mm3": _r2(total_void_vol_mm3),
        "total_void_volume_l": _r2(total_void_vol_mm3 / MM3_PER_LITER),
        "total_void_volume_m3": _r4(total_void_vol_mm3 / MM3_PER_M3),
        "materials": [
            {
                "category": "inter_item_divider",
                "name": f"件间缓冲隔条（EPE 珍珠棉，厚 {_r2(gap_val)} mm）",
                "volume_l": _r2(total_inter_item_vol_mm3 / MM3_PER_LITER),
                "volume_m3": _r4(total_inter_item_vol_mm3 / MM3_PER_M3),
                "area_m2": _r3((total_inter_item_vol_mm3 / gap_val) / 1_000_000.0) if gap_val > 0 else 0.0,
            },
            {
                "category": "interlayer_pad",
                "name": f"层间缓冲垫板（EPE 整板，厚 {_r2(gap_val)} mm × {total_interlayer_sheets} 张）",
                "sheet_count": total_interlayer_sheets,
                "volume_l": _r2(total_interlayer_vol_mm3 / MM3_PER_LITER),
                "volume_m3": _r4(total_interlayer_vol_mm3 / MM3_PER_M3),
                "area_m2": _r3((total_interlayer_vol_mm3 / gap_val) / 1_000_000.0) if gap_val > 0 else 0.0,
            },
            {
                "category": "perimeter_void_fill",
                "name": "箱壁四周及顶部余量填充（EPE 缓冲块 / 气柱袋）",
                "volume_l": _r2(total_perimeter_vol_mm3 / MM3_PER_LITER),
                "volume_m3": _r4(total_perimeter_vol_mm3 / MM3_PER_M3),
                "area_m2": None,
            },
        ],
    }

    return {
        "unit": "mm",
        "weight_unit": "kg",
        "weight_conversion_note": "重量统一以 kg 核算（1 kg = 1000 g）",
        "safety_disclaimer": FIELD_SAFETY_DISCLAIMER,
        "gap_mm": gap_val,
        "strategy": best_strategy_label,
        "summary": {
            "total_item_count": len(parsed_items),
            "placed_item_count": total_placed_count,
            "unplaced_item_count": len(unplaced_out),
            "all_placed": len(unplaced_out) == 0,
            "available_crate_count": len(crate_slots),
            "used_crate_count": len(crates_out),
            "total_input_weight_kg": _r3(total_input_weight_kg),
            "total_placed_weight_kg": _r3(total_placed_weight_kg),
            "overall_utilization_pct": _r2(overall_util_pct),
            "max_cog_xy_offset_pct": _r2(
                max((c["center_of_gravity"]["xy_offset_pct"] for c in crates_out), default=0.0)
            ),
        },
        "verification": {
            "passed": all_verifications_passed and no_silent_drop_ok,
            "no_silent_drop_ok": no_silent_drop_ok,
            "all_crates_valid": all_verifications_passed,
            "total_overlap_pairs": sum(c["verification"]["overlap_pair_count"] for c in crates_out),
            "total_orientation_violations": sum(
                c["verification"]["orientation_violation_count"] for c in crates_out
            ),
            "total_stacking_violations": sum(
                c["verification"]["non_stackable_violation_count"]
                + c["verification"]["unsupported_count"]
                for c in crates_out
            ),
            "total_heavy_bottom_violations": sum(
                c["verification"]["heavy_on_light_violation_count"] for c in crates_out
            ),
            "all_weights_within_limit": all(c["verification"]["weight_ok"] for c in crates_out),
        },
        "recommendations": recommendations,
        "filler_summary": overall_filler,
        "crates": crates_out,
        "unplaced_items": unplaced_out,
    }
