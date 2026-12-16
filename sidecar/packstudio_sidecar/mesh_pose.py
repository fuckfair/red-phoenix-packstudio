"""Non-destructive pose analysis and preview transforms for 3D scan models.

All coordinates and bounding boxes are millimetres (mm); Z is the height axis.

Design:
- Original scan files are never modified. A pose is a pure rotation (Euler XYZ
  degrees, R = Rz @ Ry @ Rx) stored in the database by the desktop shell.
- ``apply_pose_rotation`` is the single shared transform used by pose previews,
  upright bounding boxes, suggestions and future slices.
- ``suggest_scan_model_pose`` only RETURNS a suggestion with confidence notes;
  it never persists anything. Low/wide squat artifacts (e.g. bowls) are
  explicitly flagged with low confidence and are never stood upright.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from .scan_model import (
    DEFAULT_MAX_PREVIEW_TRIANGLES,
    ScanModelError,
    _build_preview_mesh,
    _compute_bbox_mm,
    _round_mm,
    parse_scan_mesh_file,
)

SQUAT_ASPECT_THRESHOLD = 0.6  # minor extent <= 60% of middle extent => squat/wide
SUPPORT_ANGLE_DEG = 25.0
SUPPORT_ANGLE_COS = math.cos(math.radians(SUPPORT_ANGLE_DEG))
BASE_AREA_RATIO_HIGH = 0.01
BASE_AREA_RATIO_MIN = 0.005


def rotation_matrix_from_xyz_deg(rx_deg: float, ry_deg: float, rz_deg: float) -> np.ndarray:
    """R = Rz(rz) @ Ry(ry) @ Rx(rx), matching frontend pose helper."""
    rx = math.radians(float(rx_deg))
    ry = math.radians(float(ry_deg))
    rz = math.radians(float(rz_deg))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    rot_x = np.array([[1.0, 0.0, 0.0], [0.0, cx, -sx], [0.0, sx, cx]], dtype=np.float64)
    rot_y = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]], dtype=np.float64)
    rot_z = np.array([[cz, -sz, 0.0], [sz, cz, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)
    return rot_z @ rot_y @ rot_x


def rotation_matrix_to_euler_xyz(rot: np.ndarray) -> tuple[float, float, float]:
    """Inverse of ``rotation_matrix_from_xyz_deg`` (degrees)."""
    r = np.asarray(rot, dtype=np.float64)
    sy = -float(np.clip(r[2, 0], -1.0, 1.0))
    ry = math.asin(sy)
    if abs(abs(sy) - 1.0) > 1e-6:
        rx = math.atan2(float(r[2, 1]), float(r[2, 2]))
        rz = math.atan2(float(r[1, 0]), float(r[0, 0]))
    else:
        # Gimbal lock: choose rz = 0 and recover rx.
        rx = math.atan2(-float(r[1, 2]), float(r[1, 1]))
        rz = 0.0

    def _deg_wrap(angle: float) -> float:
        deg = math.degrees(angle)
        while deg <= -180.0:
            deg += 360.0
        while deg > 180.0:
            deg -= 360.0
        return deg

    return _deg_wrap(rx), _deg_wrap(ry), _deg_wrap(rz)


def _rotation_axis_angle(axis: np.ndarray, angle_rad: float) -> np.ndarray:
    norm = float(np.linalg.norm(axis))
    if norm < 1e-12:
        return np.eye(3, dtype=np.float64)
    x, y, z = axis / norm
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    t = 1.0 - c
    return np.array(
        [
            [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
            [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
            [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
        ],
        dtype=np.float64,
    )


def _rotation_between(u: np.ndarray, v: np.ndarray) -> np.ndarray:
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    u = u / max(float(np.linalg.norm(u)), 1e-12)
    v = v / max(float(np.linalg.norm(v)), 1e-12)
    cross = np.cross(u, v)
    sin_val = float(np.linalg.norm(cross))
    cos_val = float(np.clip(np.dot(u, v), -1.0, 1.0))
    if sin_val < 1e-10:
        if cos_val > 0.0:
            return np.eye(3, dtype=np.float64)
        helper = np.array([1.0, 0.0, 0.0]) if abs(u[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        return _rotation_axis_angle(np.cross(u, helper), math.pi)
    return _rotation_axis_angle(cross / sin_val, math.atan2(sin_val, cos_val))


def apply_pose_rotation(
    vertices: np.ndarray, angles_deg: Sequence[float]
) -> tuple[np.ndarray, np.ndarray]:
    """Apply stored/pose-suggestion rotation around bbox center then normalize.

    The returned coordinates are centered in XY with min Z = 0, which matches
    the preview viewer convention. Bounding-box dimensions are rotation-only
    invariants of the pivot choice, so every consumer (preview, bbox, future
    slices) shares this exact transform.
    """
    if len(angles_deg) != 3:
        raise ScanModelError("INVALID_ROTATION", "姿态旋转必须包含 X/Y/Z 三个角度值。")
    rx, ry, rz = (float(angles_deg[0]), float(angles_deg[1]), float(angles_deg[2]))
    if not all(math.isfinite(v) for v in (rx, ry, rz)):
        raise ScanModelError("INVALID_ROTATION", "姿态旋转角度必须为有限数值。")
    verts = np.asarray(vertices, dtype=np.float64)
    if verts.ndim != 2 or verts.shape[1] != 3 or verts.shape[0] == 0:
        raise ScanModelError("EMPTY_MESH", "模型不包含有效三维顶点数据。")
    rot = rotation_matrix_from_xyz_deg(rx, ry, rz)
    mins = np.min(verts, axis=0)
    maxs = np.max(verts, axis=0)
    center = 0.5 * (mins + maxs)
    rotated = (verts - center) @ rot.T
    rmin = np.min(rotated, axis=0)
    rmax = np.max(rotated, axis=0)
    shift = np.array(
        [
            -0.5 * (float(rmin[0]) + float(rmax[0])),
            -0.5 * (float(rmin[1]) + float(rmax[1])),
            -float(rmin[2]),
        ],
        dtype=np.float64,
    )
    return rotated + shift, rot


def _face_areas_normals(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if faces.shape[0] == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0,), dtype=np.float64)
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    norm = np.linalg.norm(cross, axis=1)
    safe = np.where(norm > 1e-12, norm, 1.0)
    return cross / safe[:, None], norm * 0.5


def _fit_plane_normal(points: np.ndarray, hint_normal: np.ndarray) -> tuple[np.ndarray, float]:
    """Least-squares plane fit via SVD; returns (unit normal, RMS residual mm)."""
    if points.shape[0] < 3:
        return hint_normal / max(float(np.linalg.norm(hint_normal)), 1e-12), 0.0
    centroid = points.mean(axis=0)
    centered = points - centroid
    # Subsample deterministic if huge to keep SVD fast.
    if centered.shape[0] > 4000:
        step = max(1, int(math.ceil(centered.shape[0] / 4000.0)))
        centered = centered[::step]
    try:
        _, _, vt = np.linalg.svd(centered, full_matrices=False)
        normal = vt[-1]
    except np.linalg.LinAlgError:
        normal = hint_normal
    n_norm = float(np.linalg.norm(normal))
    if n_norm < 1e-12:
        normal = hint_normal
        n_norm = max(float(np.linalg.norm(normal)), 1e-12)
    normal = normal / n_norm
    if float(np.dot(normal, hint_normal)) < 0.0:
        normal = -normal
    residual = centered @ normal
    rms = float(np.sqrt(np.mean(residual * residual))) if residual.size > 0 else 0.0
    return normal, rms


def _principal_extents(
    vertices: np.ndarray, faces: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Area-weighted PCA axes sorted by extent (descending) + centroid."""
    normals, areas = _face_areas_normals(vertices, faces)
    if float(np.sum(areas)) <= 1e-9:
        # Degenerate surface; fall back to unweighted vertex PCA.
        sample_pts = np.asarray(vertices, dtype=np.float64)
        weights = np.ones(sample_pts.shape[0], dtype=np.float64)
    else:
        sample_pts = vertices[faces].reshape(-1, 3)
        weights = np.repeat(areas, 3)
    weight_sum = max(float(np.sum(weights)), 1e-12)
    mean = (sample_pts * weights[:, None]).sum(axis=0) / weight_sum
    centered_samples = sample_pts - mean
    cov = (centered_samples * weights[:, None]).T @ centered_samples / weight_sum
    _, eigvecs = np.linalg.eigh(cov)
    axes = eigvecs.T[::-1].copy()
    for i in range(3):
        k = int(np.argmax(np.abs(axes[i])))
        if axes[i, k] < 0:
            axes[i] = -axes[i]
    centered = vertices - mean
    projections = centered @ axes.T
    extents = projections.max(axis=0) - projections.min(axis=0)
    order = np.argsort(extents)[::-1]
    axes = axes[order]
    extents = extents[order]
    if np.linalg.det(axes) < 0:
        axes[2] = -axes[2]
    return axes, extents.astype(np.float64), mean


def _end_radial_spreads(
    centered: np.ndarray, axis: np.ndarray, other_axes: np.ndarray
) -> tuple[float, float]:
    """RMS radial spread near negative/positive ends along ``axis``."""
    t = centered @ axis
    t_min = float(t.min())
    t_max = float(t.max())
    span = max(t_max - t_min, 1e-6)
    low_mask = t <= t_min + 0.2 * span
    high_mask = t >= t_max - 0.2 * span
    low = centered[low_mask]
    high = centered[high_mask]
    if low.shape[0] == 0 or high.shape[0] == 0:
        return 0.0, 0.0
    low_r = np.linalg.norm(low @ other_axes.T, axis=1)
    high_r = np.linalg.norm(high @ other_axes.T, axis=1)
    return (
        float(np.sqrt(np.mean(low_r * low_r))),
        float(np.sqrt(np.mean(high_r * high_r))),
    )


def estimate_auto_pose(vertices: np.ndarray, faces: np.ndarray) -> dict[str, Any]:
    """Analyze mesh and return a SUGGESTED pose with confidence explanation."""
    verts = np.asarray(vertices, dtype=np.float64)
    fcs = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    if verts.shape[0] < 4 or fcs.shape[0] == 0:
        raise ScanModelError("EMPTY_MESH", "模型不包含足够几何数据，无法分析摆正建议。")

    normals, areas = _face_areas_normals(verts, fcs)
    total_area = float(np.sum(areas))
    axes, extents, mean = _principal_extents(verts, fcs)
    centered = verts - mean
    centroids = verts[fcs].mean(axis=1)
    ext_major, ext_middle, ext_minor = (float(extents[0]), float(extents[1]), float(extents[2]))
    is_squat_wide = bool(
        ext_middle > 1e-6
        and ext_minor <= SQUAT_ASPECT_THRESHOLD * ext_middle
        and ext_minor <= 0.75 * max(ext_major, 1e-6)
    )

    # Candidate support-plane directions and plane fits.
    candidates: list[dict[str, Any]] = []

    def _evaluate_direction(direction: np.ndarray, axis_label: str) -> dict[str, Any] | None:
        d = direction / max(float(np.linalg.norm(direction)), 1e-12)
        aligned = normals @ d
        mask = aligned >= SUPPORT_ANGLE_COS
        if not np.any(mask):
            return None
        proj_vert = verts @ d
        extent = float(proj_vert.max() - proj_vert.min())
        tol = max(1.0, 0.04 * max(extent, 1e-6))
        proj_face = centroids @ d
        extreme = float(proj_face[mask].max())
        support = mask & (proj_face >= extreme - tol)
        if not np.any(support):
            return None
        area_sum = float(np.sum(areas[support]))
        if area_sum <= 1e-6:
            return None
        pts = verts[fcs[support]].reshape(-1, 3)
        hint = (normals[support] * areas[support][:, None]).sum(axis=0)
        hint_norm = float(np.linalg.norm(hint))
        if hint_norm < 1e-9:
            hint = d
        else:
            hint = hint / hint_norm
        fitted, rms = _fit_plane_normal(pts, hint)
        if float(np.dot(fitted, d)) < math.cos(math.radians(35.0)):
            fitted = hint / max(float(np.linalg.norm(hint)), 1e-12)
        return {
            "axis_label": axis_label,
            "direction": d,
            "normal": fitted,
            "area_mm2": area_sum,
            "area_ratio": area_sum / max(total_area, 1e-9),
            "rms_mm": rms,
            "face_count": int(np.sum(support)),
        }

    squat_axis_up: np.ndarray | None = None
    if is_squat_wide:
        # Squat objects must never be stood upright: fix vertical to the smallest
        # principal axis and orient it so the narrower end sits at the bottom.
        axis_small = axes[2]
        low_spread, high_spread = _end_radial_spreads(centered, axis_small, axes[:2])
        squat_axis_up = axis_small if low_spread <= high_spread else -axis_small
        # Bottom outward normal points along -squat_axis_up.
        candidate = _evaluate_direction(-squat_axis_up, "minor_axis_bottom")
        if candidate is not None:
            candidates.append(candidate)
    else:
        for idx, axis in enumerate(axes):
            for sign, label in ((1.0, f"axis{idx}+"), (-1.0, f"axis{idx}-")):
                candidate = _evaluate_direction(axis * sign, label)
                if candidate is not None:
                    candidates.append(candidate)

    chosen = max(candidates, key=lambda c: c["area_mm2"]) if candidates else None
    base_plane_detected = bool(
        chosen is not None and float(chosen["area_mm2"]) >= max(BASE_AREA_RATIO_MIN * total_area, 1.0)
    )

    if base_plane_detected and chosen is not None:
        rot_base = _rotation_between(chosen["normal"], np.array([0.0, 0.0, -1.0]))
        method = "pca_principal_axis+bottom_plane_fit"
    elif is_squat_wide:
        axis_up = squat_axis_up if squat_axis_up is not None else axes[2]
        rot_base = _rotation_between(axis_up, np.array([0.0, 0.0, 1.0]))
        method = "pca_principal_axis_fallback_squat"
    else:
        axis_up = axes[0]
        low_spread, high_spread = _end_radial_spreads(centered, axis_up, axes[1:])
        # Tall fallback: place the wider end at the bottom for stability.
        if low_spread < high_spread and high_spread > 1e-6:
            axis_up = -axis_up
        rot_base = _rotation_between(axis_up, np.array([0.0, 0.0, 1.0]))
        method = "pca_principal_axis_fallback"

    # Choose deterministic yaw around Z: align major horizontal PCA axis to X,
    # then ensure length (X) >= width (Y) for conventions.
    posed_base = centered @ rot_base.T
    xy = posed_base[:, :2] - posed_base[:, :2].mean(axis=0)
    cov2 = xy.T @ xy
    eigvals2, eigvecs2 = np.linalg.eigh(cov2)
    major2 = eigvecs2[:, int(np.argmax(eigvals2))]
    yaw = -math.atan2(float(major2[1]), float(major2[0]))
    rot_pose = _rotation_axis_angle(np.array([0.0, 0.0, 1.0]), yaw) @ rot_base
    probe = (verts - mean) @ rot_pose.T
    probe_ext = probe.max(axis=0) - probe.min(axis=0)
    if probe_ext[0] < probe_ext[1] - 1e-6:
        rot_pose = _rotation_axis_angle(np.array([0.0, 0.0, 1.0]), math.pi / 2.0) @ rot_pose

    rx, ry, rz = rotation_matrix_to_euler_xyz(rot_pose)
    angles = [round(rx, 4), round(ry, 4), round(rz, 4)]

    # Confidence assessment + human-readable explanation.
    notes: list[str] = []
    if is_squat_wide:
        confidence = "low"
        confidence_label = "低置信度"
        aspect = ext_minor / max(ext_middle, 1e-6)
        notes.append(
            f"检测到矮宽器物：最小主轴尺寸 {ext_minor:.1f} mm 明显小于次大主轴 {ext_middle:.1f} mm"
            f"（比例 {aspect:.2f}，高宽比偏低，类似碗/盘）。已降低置信度，自动建议仅作参考，"
            "不会将器物立起，请人工确认后再采用或手动微调。"
        )
        if base_plane_detected and chosen is not None:
            notes.append(
                f"已沿最小主轴拟合底面平面（约 {chosen['area_mm2']:.0f} mm²，"
                f"平面拟合残差 {chosen['rms_mm']:.2f} mm），保持器物平放朝向，仍需人工确认。"
            )
        else:
            notes.append("未检测到明确底面支撑平面，已按最小主轴保持低矮平放方向，请人工确认。")
    elif base_plane_detected and chosen is not None:
        if float(chosen["area_ratio"]) >= BASE_AREA_RATIO_HIGH:
            confidence = "high"
            confidence_label = "高置信度"
            notes.append(
                f"检测到明显底面支撑平面（面积约 {chosen['area_mm2']:.0f} mm²，占表面积 "
                f"{chosen['area_ratio'] * 100:.1f}%，平面拟合残差 {chosen['rms_mm']:.2f} mm）。"
                "已按 PCA 主轴分析并将底面法线对齐 -Z（Z 轴为高）。"
            )
        else:
            confidence = "medium"
            confidence_label = "中置信度"
            notes.append(
                f"检测到底面支撑平面但面积较小（约 {chosen['area_mm2']:.0f} mm²，占表面积 "
                f"{chosen['area_ratio'] * 100:.1f}%），置信度中等，建议人工确认。"
            )
    else:
        ratio = ext_major / max(ext_middle, 1e-6)
        if ratio >= 1.25:
            confidence = "medium"
            confidence_label = "中置信度"
            notes.append(
                f"未检测到明确底面支撑平面，按最长主轴对齐 Z 轴（主轴长宽比 {ratio:.2f}，"
                "判定为竖高器物），置信度中等，请确认。"
            )
        else:
            confidence = "low"
            confidence_label = "低置信度"
            notes.append(
                "未检测到明确底面支撑平面且三向尺寸接近，主轴朝向不确定，置信度低，"
                "请人工确认或使用手动角度微调。"
            )
    notes.append(
        "建议姿态仅在确认后写入数据库；取消不会修改模型姿态或任务尺寸。"
    )
    requires_manual_confirmation = bool(confidence == "low" or is_squat_wide)

    return {
        "unit": "mm",
        "angles_deg": angles,
        "rotation_matrix": [[round(float(v), 6) for v in row] for row in rot_pose],
        "confidence": confidence,
        "confidence_label": confidence_label,
        "is_squat_wide": is_squat_wide,
        "requires_manual_confirmation": requires_manual_confirmation,
        "notes": notes,
        "method": method,
        "base_plane": {
            "detected": base_plane_detected,
            "area_mm2": _round_mm(float(chosen["area_mm2"])) if chosen is not None else 0.0,
            "area_ratio": round(float(chosen["area_ratio"]), 5) if chosen is not None else 0.0,
            "rms_mm": _round_mm(float(chosen["rms_mm"])) if chosen is not None else None,
            "normal": (
                [round(float(v), 6) for v in chosen["normal"]] if chosen is not None else None
            ),
        },
        "principal_extents_mm": {
            "major": _round_mm(ext_major),
            "middle": _round_mm(ext_middle),
            "minor": _round_mm(ext_minor),
        },
    }


def _bbox_volume(bbox: dict[str, float]) -> float:
    return float(bbox["length_x_mm"]) * float(bbox["width_y_mm"]) * float(bbox["height_z_mm"])


def suggest_scan_model_pose(
    file_path: str,
    scale_factor: float = 1.0,
    include_preview: bool = True,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any]:
    """Compute a non-persisted auto-upright suggestion + preview mesh for a scan file."""
    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    scaled_verts = parsed["scaled_vertices"]
    faces = parsed["faces"]
    before_bbox = _compute_bbox_mm(scaled_verts)
    suggestion = estimate_auto_pose(scaled_verts, faces)
    posed_verts, _ = apply_pose_rotation(scaled_verts, suggestion["angles_deg"])
    after_bbox = _compute_bbox_mm(posed_verts)
    vol_before = _bbox_volume(before_bbox)
    vol_after = _bbox_volume(after_bbox)
    reduction = ((vol_before - vol_after) / vol_before * 100.0) if vol_before > 0 else 0.0
    suggestion.update(
        {
            "file_path": str(parsed["file_path"]),
            "filename": parsed["filename"],
            "scale_factor": float(scale_factor),
            "before_bbox_mm": before_bbox,
            "after_bbox_mm": after_bbox,
            "bbox_change": {
                "volume_before_mm3": round(vol_before, 2),
                "volume_after_mm3": round(vol_after, 2),
                "volume_reduction_percent": round(reduction, 2),
            },
            "preview_mesh": None,
            "persisted": False,
        }
    )
    if include_preview:
        suggestion["preview_mesh"] = _build_preview_mesh(
            posed_verts.astype(np.float32),
            faces.astype(np.uint32),
            max_preview_triangles=max_preview_triangles,
        )
    return suggestion


def pose_from_three_points(
    file_path: str,
    points_mm: Sequence[Sequence[float]],
    *,
    current_pose_rotation_deg: Sequence[float] = (0.0, 0.0, 0.0),
    scale_factor: float = 1.0,
    include_preview: bool = True,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any]:
    """Compute an uprighting pose from three user-picked base-plane points.

    Points are expressed in the current preview coordinate frame (raw mesh with
    the currently saved pose rotation applied, centered XY and base Z=0). The
    three points define a plane; its outward normal (pointing away from the
    model body) is rotated to world -Z so the picked plane becomes the bottom.
    Nothing is persisted here; the caller confirms/saves the returned angles.
    """
    if len(points_mm) != 3:
        raise ScanModelError("INVALID_POINTS", "三点定底面必须提供恰好 3 个点。")
    try:
        pts = np.asarray(points_mm, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ScanModelError("INVALID_POINTS", "三点坐标格式无效，必须为 mm 数值。") from exc
    if pts.shape != (3, 3) or not np.all(np.isfinite(pts)):
        raise ScanModelError("INVALID_POINTS", "三点坐标包含无效值或维度不正确。")

    if len(current_pose_rotation_deg) != 3:
        raise ScanModelError("INVALID_ROTATION", "当前姿态旋转必须包含 X/Y/Z 三个角度值。")
    saved_angles = [float(v) for v in current_pose_rotation_deg]
    if not all(math.isfinite(v) for v in saved_angles):
        raise ScanModelError("INVALID_ROTATION", "当前姿态旋转角度必须为有限数值。")

    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    raw_scaled = parsed["scaled_vertices"]
    faces = parsed["faces"]
    current_verts, _ = apply_pose_rotation(raw_scaled, saved_angles)
    before_bbox = _compute_bbox_mm(current_verts)

    p0, p1, p2 = pts[0], pts[1], pts[2]
    edge1 = p1 - p0
    edge2 = p2 - p0
    cross = np.cross(edge1, edge2)
    cross_norm = float(np.linalg.norm(cross))
    diag = float(np.linalg.norm(current_verts.max(axis=0) - current_verts.min(axis=0)))
    collinear_threshold = max(1e-6, 1e-6 * diag * diag)
    if cross_norm <= collinear_threshold:
        raise ScanModelError(
            "COLLINEAR_POINTS",
            "所选 3 个点共线或几乎重合，无法确定底面平面，请重新选择 3 个不共线的点。",
        )
    normal = cross / cross_norm
    # Orient outward normal away from the model body (body should lie on -normal side).
    mean_signed = float(np.mean((current_verts - p0) @ normal))
    if mean_signed > 0.0:
        normal = -normal
        mean_signed = -mean_signed

    rot_align = _rotation_between(normal, np.array([0.0, 0.0, -1.0]))
    rot_saved = rotation_matrix_from_xyz_deg(saved_angles[0], saved_angles[1], saved_angles[2])
    rot_new = rot_align @ rot_saved
    rx, ry, rz = rotation_matrix_to_euler_xyz(rot_new)
    angles = [round(rx, 4), round(ry, 4), round(rz, 4)]

    posed_verts, rot_applied = apply_pose_rotation(raw_scaled, angles)
    after_bbox = _compute_bbox_mm(posed_verts)
    vol_before = _bbox_volume(before_bbox)
    vol_after = _bbox_volume(after_bbox)
    reduction = ((vol_before - vol_after) / vol_before * 100.0) if vol_before > 0 else 0.0
    triangle_area = 0.5 * cross_norm

    result: dict[str, Any] = {
        "unit": "mm",
        "file_path": str(parsed["file_path"]),
        "filename": parsed["filename"],
        "scale_factor": float(scale_factor),
        "method": "three_point_plane",
        "angles_deg": angles,
        "rotation_matrix": [[round(float(v), 6) for v in row] for row in rot_new],
        "points_mm": [[round(float(v), 4) for v in row] for row in pts],
        "plane_normal_current": [round(float(v), 6) for v in normal],
        "plane_normal_raw": [round(float(v), 6) for v in (rot_saved.T @ normal)],
        "plane_offset_mm": round(float(np.dot(normal, p0)), 4),
        "triangle_area_mm2": round(triangle_area, 4),
        "before_bbox_mm": before_bbox,
        "after_bbox_mm": after_bbox,
        "bbox_change": {
            "volume_before_mm3": round(vol_before, 2),
            "volume_after_mm3": round(vol_after, 2),
            "volume_reduction_percent": round(reduction, 2),
        },
        "base_plane": {
            "detected": True,
            "method": "three_point",
            "area_mm2": round(triangle_area, 4),
            "area_ratio": 0.0,
            "rms_mm": 0.0,
            "normal": [round(float(v), 6) for v in normal],
        },
        "notes": [
            "已按三点拟合底面平面并将该平面法线扶正到 -Z（水平底面，Z 轴为高）。",
            "三点定底面为手动选点姿态，保存后写入数据库并回填任务尺寸，原始模型文件不改写。",
        ],
        "preview_mesh": None,
        "persisted": False,
    }
    if include_preview:
        result["preview_mesh"] = _build_preview_mesh(
            posed_verts.astype(np.float32),
            faces.astype(np.uint32),
            max_preview_triangles=max_preview_triangles,
        )
    return result
