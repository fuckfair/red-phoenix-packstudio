"""3D scan model import, mesh inspection, unit validation, preview mesh preparation,
and built-in synthetic bottle STL demo generation (strictly in mm).

Supports:
- STL (binary & ASCII)
- OBJ (Wavefront triangles / polygons with fan triangulation)
- PLY (ASCII, binary_little_endian, binary_big_endian; rejects point-cloud PLY
  with clear guidance to mesh in Revo Scan first)

Unit validation NEVER silently rescales geometry: it detects likely meter (m),
centimeter (cm), inch (in), or oversized scale anomalies and returns explicit
conversion suggestions for operator confirmation.
"""

from __future__ import annotations

import base64
import math
import struct
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

SUPPORTED_SCAN_FORMATS = ("stl", "obj", "ply")
DEFAULT_SCANNER_MODEL = "POP 4"
DIMENSION_DEVIATION_WARN_MM = 5.0
DEFAULT_MAX_PREVIEW_TRIANGLES = 80_000

# Built-in synthetic bottle STL demo preset dimensions (exact in mm)
DEMO_BOTTLE_FILENAME = "POP4_演示瓶体_梅瓶.stl"
DEMO_BOTTLE_LENGTH_X_MM = 120.0
DEMO_BOTTLE_WIDTH_Y_MM = 120.0
DEMO_BOTTLE_HEIGHT_Z_MM = 240.0

_PLY_SCALAR_STRUCT: dict[str, tuple[str, int]] = {
    "char": ("b", 1),
    "int8": ("b", 1),
    "uchar": ("B", 1),
    "uint8": ("B", 1),
    "short": ("h", 2),
    "int16": ("h", 2),
    "ushort": ("H", 2),
    "uint16": ("H", 2),
    "int": ("i", 4),
    "int32": ("i", 4),
    "uint": ("I", 4),
    "uint32": ("I", 4),
    "float": ("f", 4),
    "float32": ("f", 4),
    "double": ("d", 8),
    "float64": ("d", 8),
}


class ScanModelError(ValueError):
    """Structured error raised when a scan model cannot be imported."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _round_mm(val: float) -> float:
    return round(float(val), 3)


def _compute_bbox_mm(vertices: np.ndarray) -> dict[str, float]:
    if vertices.size == 0 or vertices.ndim != 2 or vertices.shape[1] != 3:
        raise ScanModelError("EMPTY_MESH", "模型不包含有效三维顶点数据。")
    if not np.all(np.isfinite(vertices)):
        finite_mask = np.all(np.isfinite(vertices), axis=1)
        if not np.any(finite_mask):
            raise ScanModelError("INVALID_COORDINATES", "模型顶点坐标全部为无效值（NaN/Inf）。")
        pts = vertices[finite_mask]
    else:
        pts = vertices

    mins = np.min(pts, axis=0)
    maxs = np.max(pts, axis=0)
    dims = maxs - mins
    return {
        "min_x_mm": _round_mm(mins[0]),
        "min_y_mm": _round_mm(mins[1]),
        "min_z_mm": _round_mm(mins[2]),
        "max_x_mm": _round_mm(maxs[0]),
        "max_y_mm": _round_mm(maxs[1]),
        "max_z_mm": _round_mm(maxs[2]),
        "length_x_mm": _round_mm(dims[0]),
        "width_y_mm": _round_mm(dims[1]),
        "height_z_mm": _round_mm(dims[2]),
    }


def _weld_triangle_soup(tri_verts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Convert an (F, 3, 3) float32 triangle soup into welded (V, 3) vertices and (F, 3) uint32 faces."""
    if tri_verts.size == 0:
        return np.zeros((0, 3), dtype=np.float32), np.zeros((0, 3), dtype=np.uint32)
    flat = np.ascontiguousarray(tri_verts.reshape(-1, 3), dtype=np.float32)
    # Quantize slightly (1e-4 mm = 0.1 um) only for deduplication key so identical binary STL vertices weld cleanly.
    quant = np.round(flat.astype(np.float64) * 10000.0).astype(np.int64)
    quant_view = np.ascontiguousarray(quant).view(
        np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])
    ).ravel()
    _, first_idx, inverse = np.unique(quant_view, return_index=True, return_inverse=True)
    # Preserve deterministic order by first occurrence
    order = np.argsort(first_idx)
    remap = np.empty_like(order)
    remap[order] = np.arange(order.shape[0], dtype=order.dtype)
    ordered_first = first_idx[order]
    vertices = flat[ordered_first]
    faces = remap[inverse].astype(np.uint32).reshape(-1, 3)
    return vertices, faces


def _parse_stl_bytes(data: bytes) -> tuple[np.ndarray, np.ndarray, str]:
    """Parse binary or ASCII STL bytes -> (vertices_f32 [V,3], faces_u32 [F,3], variant)."""
    if len(data) < 15:
        raise ScanModelError("INVALID_STL", "STL 文件过短或内容损坏。")

    # Binary STL exact size check: 80-byte header + 4-byte uint32 count + 50 * count bytes.
    is_binary = False
    if len(data) >= 84:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        expected_len = 84 + tri_count * 50
        if tri_count > 0 and len(data) == expected_len:
            is_binary = True
        elif not data[:80].lstrip().lower().startswith(b"solid"):
            # Header doesn't start with ASCII "solid" -> treat as binary if enough bytes
            if len(data) >= expected_len and tri_count > 0:
                is_binary = True

    if is_binary:
        tri_count = struct.unpack_from("<I", data, 80)[0]
        if tri_count == 0:
            raise ScanModelError("EMPTY_MESH", "二进制 STL 文件不包含任何三角面片。")
        stl_dtype = np.dtype(
            [
                ("normal", "<f4", (3,)),
                ("v0", "<f4", (3,)),
                ("v1", "<f4", (3,)),
                ("v2", "<f4", (3,)),
                ("attr", "<u2"),
            ]
        )
        records = np.frombuffer(data, dtype=stl_dtype, count=tri_count, offset=84)
        tri_verts = np.stack([records["v0"], records["v1"], records["v2"]], axis=1)
        verts, faces = _weld_triangle_soup(tri_verts)
        return verts, faces, "stl_binary"

    # ASCII STL parse
    try:
        text = data.decode("utf-8", errors="ignore")
    except Exception as exc:
        raise ScanModelError("INVALID_STL", f"无法解码 ASCII STL 文件：{exc}") from exc

    coords: list[tuple[float, float, float]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("vertex "):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    coords.append((float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    continue

    tri_count = len(coords) // 3
    if tri_count == 0:
        # Last-resort fallback: some ASCII-headed binary STLs start with "solid"
        if len(data) >= 84:
            bin_count = struct.unpack_from("<I", data, 80)[0]
            if bin_count > 0 and len(data) >= 84 + bin_count * 50:
                stl_dtype = np.dtype(
                    [
                        ("normal", "<f4", (3,)),
                        ("v0", "<f4", (3,)),
                        ("v1", "<f4", (3,)),
                        ("v2", "<f4", (3,)),
                        ("attr", "<u2"),
                    ]
                )
                records = np.frombuffer(data, dtype=stl_dtype, count=bin_count, offset=84)
                tri_verts = np.stack([records["v0"], records["v1"], records["v2"]], axis=1)
                verts, faces = _weld_triangle_soup(tri_verts)
                return verts, faces, "stl_binary"
        raise ScanModelError("EMPTY_MESH", "STL 文件未解析到有效三角面片，请确认文件完整。")

    tri_verts = np.asarray(coords[: tri_count * 3], dtype=np.float32).reshape(tri_count, 3, 3)
    verts, faces = _weld_triangle_soup(tri_verts)
    return verts, faces, "stl_ascii"


def _parse_obj_bytes(data: bytes) -> tuple[np.ndarray, np.ndarray, str]:
    """Parse Wavefront OBJ -> (vertices_f32 [V,3], faces_u32 [F,3], variant)."""
    text = data.decode("utf-8", errors="ignore")
    verts_list: list[tuple[float, float, float]] = []
    faces_list: list[tuple[int, int, int]] = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v ") or line.startswith("v\t"):
            parts = line.split()
            if len(parts) >= 4:
                try:
                    verts_list.append((float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    continue
        elif line.startswith("f ") or line.startswith("f\t"):
            parts = line.split()[1:]
            if len(parts) < 3:
                continue
            v_count = len(verts_list)
            poly_indices: list[int] = []
            valid = True
            for token in parts:
                idx_str = token.split("/")[0]
                if not idx_str:
                    valid = False
                    break
                try:
                    idx = int(idx_str)
                except ValueError:
                    valid = False
                    break
                if idx < 0:
                    idx = v_count + idx
                else:
                    idx = idx - 1
                if idx < 0 or idx >= v_count:
                    valid = False
                    break
                poly_indices.append(idx)
            if valid and len(poly_indices) >= 3:
                a = poly_indices[0]
                for i in range(1, len(poly_indices) - 1):
                    faces_list.append((a, poly_indices[i], poly_indices[i + 1]))

    if len(verts_list) == 0:
        raise ScanModelError("EMPTY_MESH", "OBJ 文件未包含任何顶点数据。")
    if len(faces_list) == 0:
        raise ScanModelError(
            "POINT_CLOUD_UNSUPPORTED",
            f"检测到仅含顶点的 OBJ 文件（{len(verts_list)} 个点、0 个三角面片），请先在 Revo Scan 建网（Mesh）后再导出导入。",
        )

    verts = np.asarray(verts_list, dtype=np.float32)
    faces = np.asarray(faces_list, dtype=np.uint32)
    return verts, faces, "obj"


def _parse_ply_bytes(data: bytes) -> tuple[np.ndarray, np.ndarray, str]:
    """Parse ASCII or binary PLY -> (vertices_f32 [V,3], faces_u32 [F,3], variant).

    Explicitly detects point-cloud PLY (0 faces) and raises POINT_CLOUD_UNSUPPORTED
    instructing the user to mesh in Revo Scan first.
    """
    end_marker = b"end_header"
    marker_idx = data.find(end_marker)
    if marker_idx < 0:
        raise ScanModelError("INVALID_PLY", "PLY 文件缺少合法头部（未找到 end_header）。")

    # Advance past end_header and its newline (\n or \r\n)
    body_offset = marker_idx + len(end_marker)
    if body_offset < len(data) and data[body_offset : body_offset + 1] == b"\r":
        body_offset += 1
    if body_offset < len(data) and data[body_offset : body_offset + 1] == b"\n":
        body_offset += 1

    header_text = data[:marker_idx].decode("ascii", errors="ignore")
    header_lines = [ln.strip() for ln in header_text.splitlines() if ln.strip()]
    if not header_lines or header_lines[0].lower() != "ply":
        raise ScanModelError("INVALID_PLY", "PLY 文件头格式不正确（首行应为 ply）。")

    ply_format: str | None = None
    elements: list[dict[str, Any]] = []
    current_elem: dict[str, Any] | None = None

    for line in header_lines[1:]:
        low = line.lower()
        if low.startswith("comment ") or low.startswith("obj_info "):
            continue
        parts = line.split()
        if not parts:
            continue
        kw = parts[0].lower()
        if kw == "format" and len(parts) >= 2:
            ply_format = parts[1].lower()
        elif kw == "element" and len(parts) >= 3:
            try:
                count = int(parts[2])
            except ValueError as exc:
                raise ScanModelError("INVALID_PLY", f"PLY 元素数量无效：{line}") from exc
            current_elem = {"name": parts[1].lower(), "count": count, "properties": []}
            elements.append(current_elem)
        elif kw == "property" and current_elem is not None:
            if len(parts) >= 5 and parts[1].lower() == "list":
                current_elem["properties"].append(
                    {
                        "is_list": True,
                        "count_type": parts[2].lower(),
                        "item_type": parts[3].lower(),
                        "name": parts[4].lower(),
                    }
                )
            elif len(parts) >= 3:
                current_elem["properties"].append(
                    {
                        "is_list": False,
                        "type": parts[1].lower(),
                        "name": parts[2].lower(),
                    }
                )

    if ply_format not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise ScanModelError("INVALID_PLY", f"不支持的 PLY 格式：{ply_format or '未知'}。")

    vertex_elem = next((e for e in elements if e["name"] == "vertex"), None)
    face_elem = next((e for e in elements if e["name"] == "face"), None)

    if vertex_elem is None or vertex_elem["count"] <= 0:
        raise ScanModelError("EMPTY_MESH", "PLY 文件不包含任何顶点数据。")

    vertex_count = int(vertex_elem["count"])
    face_count_hdr = int(face_elem["count"]) if face_elem is not None else 0

    if face_elem is None or face_count_hdr == 0:
        raise ScanModelError(
            "POINT_CLOUD_UNSUPPORTED",
            f"检测到点云 PLY 文件（包含 {vertex_count:,} 个点、0 个面片），暂不支持直接导入点云。"
            "请先在 Revo Scan 中完成「融合 → 建网（Mesh）」并导出三角网格（STL / OBJ / 网格 PLY）后再导入。",
        )

    if ply_format == "ascii":
        verts, faces = _parse_ply_ascii_body(data[body_offset:], elements)
        variant = "ply_ascii"
    else:
        endian = "<" if ply_format == "binary_little_endian" else ">"
        verts, faces = _parse_ply_binary_body(data[body_offset:], elements, endian)
        variant = ply_format

    if faces.shape[0] == 0:
        raise ScanModelError(
            "POINT_CLOUD_UNSUPPORTED",
            f"检测到点云 PLY 文件（包含 {verts.shape[0]:,} 个点、0 个有效三角面片），请先在 Revo Scan 建网（Mesh）后再导入。",
        )

    return verts, faces, variant


def _parse_ply_ascii_body(
    body: bytes, elements: list[dict[str, Any]]
) -> tuple[np.ndarray, np.ndarray]:
    lines = [
        ln.strip()
        for ln in body.decode("ascii", errors="ignore").splitlines()
        if ln.strip()
    ]
    cursor = 0
    verts: np.ndarray | None = None
    faces_list: list[tuple[int, int, int]] = []

    for elem in elements:
        name = elem["name"]
        count = int(elem["count"])
        props = elem["properties"]

        if name == "vertex":
            prop_names = [p["name"] for p in props if not p["is_list"]]
            try:
                ix = prop_names.index("x")
                iy = prop_names.index("y")
                iz = prop_names.index("z")
            except ValueError as exc:
                raise ScanModelError("INVALID_PLY", "PLY vertex 缺少 x/y/z 坐标属性。") from exc
            need_max = max(ix, iy, iz)
            if cursor + count > len(lines):
                raise ScanModelError("INVALID_PLY", "ASCII PLY 顶点数据不完整。")
            arr = np.empty((count, 3), dtype=np.float32)
            for i in range(count):
                tokens = lines[cursor + i].split()
                if len(tokens) <= need_max:
                    raise ScanModelError("INVALID_PLY", f"ASCII PLY 第 {i + 1} 个顶点字段不足。")
                arr[i, 0] = float(tokens[ix])
                arr[i, 1] = float(tokens[iy])
                arr[i, 2] = float(tokens[iz])
            verts = arr
            cursor += count
        elif name == "face":
            # Locate which property is the vertex index list
            list_prop_idx = -1
            for idx, p in enumerate(props):
                if p["is_list"] and p["name"] in ("vertex_indices", "vertex_index"):
                    list_prop_idx = idx
                    break
            if list_prop_idx < 0:
                for idx, p in enumerate(props):
                    if p["is_list"]:
                        list_prop_idx = idx
                        break
            if list_prop_idx < 0:
                raise ScanModelError("INVALID_PLY", "PLY face 元素缺少 vertex_indices 列表属性。")
            if cursor + count > len(lines):
                raise ScanModelError("INVALID_PLY", "ASCII PLY 面片数据不完整。")
            for i in range(count):
                tokens = lines[cursor + i].split()
                tok_pos = 0
                poly: list[int] = []
                for p_idx, p in enumerate(props):
                    if p["is_list"]:
                        if tok_pos >= len(tokens):
                            break
                        n_items = int(tokens[tok_pos])
                        tok_pos += 1
                        if p_idx == list_prop_idx:
                            poly = [int(t) for t in tokens[tok_pos : tok_pos + n_items]]
                        tok_pos += n_items
                    else:
                        tok_pos += 1
                if len(poly) >= 3:
                    a = poly[0]
                    for k in range(1, len(poly) - 1):
                        faces_list.append((a, poly[k], poly[k + 1]))
            cursor += count
        else:
            cursor += count

    if verts is None:
        raise ScanModelError("EMPTY_MESH", "PLY 未解析到顶点。")
    v_total = verts.shape[0]
    valid_faces = [
        f for f in faces_list if 0 <= f[0] < v_total and 0 <= f[1] < v_total and 0 <= f[2] < v_total
    ]
    return verts, np.asarray(valid_faces, dtype=np.uint32).reshape(-1, 3)


def _parse_ply_binary_body(
    body: bytes, elements: list[dict[str, Any]], endian: str
) -> tuple[np.ndarray, np.ndarray]:
    offset = 0
    total_len = len(body)
    verts: np.ndarray | None = None
    faces_list: list[tuple[int, int, int]] = []

    for elem in elements:
        name = elem["name"]
        count = int(elem["count"])
        props = elem["properties"]

        has_list = any(p["is_list"] for p in props)
        if name == "vertex" and not has_list:
            # Fast vectorized numpy parse for binary PLY vertex block
            dt_fields: list[tuple[str, str]] = []
            for idx, p in enumerate(props):
                spec = _PLY_SCALAR_STRUCT.get(p["type"])
                if spec is None:
                    raise ScanModelError("INVALID_PLY", f"不支持的 PLY 属性类型：{p['type']}")
                field_name = p["name"]
                # Guard against duplicate property names
                if any(fn == field_name for fn, _ in dt_fields):
                    field_name = f"{field_name}_{idx}"
                dt_fields.append((field_name, endian + spec[0]))
            rec_dtype = np.dtype(dt_fields)
            byte_len = count * rec_dtype.itemsize
            if offset + byte_len > total_len:
                raise ScanModelError("INVALID_PLY", "二进制 PLY 顶点数据被截断。")
            records = np.frombuffer(body, dtype=rec_dtype, count=count, offset=offset)
            for axis in ("x", "y", "z"):
                if axis not in records.dtype.names:
                    raise ScanModelError("INVALID_PLY", f"二进制 PLY vertex 缺少 {axis} 属性。")
            verts = np.column_stack(
                [
                    records["x"].astype(np.float32),
                    records["y"].astype(np.float32),
                    records["z"].astype(np.float32),
                ]
            )
            offset += byte_len
            continue

        if name == "face":
            list_prop_idx = -1
            for idx, p in enumerate(props):
                if p["is_list"] and p["name"] in ("vertex_indices", "vertex_index"):
                    list_prop_idx = idx
                    break
            if list_prop_idx < 0:
                for idx, p in enumerate(props):
                    if p["is_list"]:
                        list_prop_idx = idx
                        break

            # Fast path: face has only one list property and all polygons are triangles (common Revo Scan binary PLY)
            if (
                len(props) == 1
                and props[0]["is_list"]
                and props[0]["count_type"] in _PLY_SCALAR_STRUCT
                and props[0]["item_type"] in _PLY_SCALAR_STRUCT
            ):
                cnt_fmt, cnt_sz = _PLY_SCALAR_STRUCT[props[0]["count_type"]]
                itm_fmt, itm_sz = _PLY_SCALAR_STRUCT[props[0]["item_type"]]
                tri_rec_sz = cnt_sz + 3 * itm_sz
                if offset + count * tri_rec_sz <= total_len:
                    tri_dtype = np.dtype(
                        [("n", endian + cnt_fmt), ("idx", endian + itm_fmt, (3,))]
                    )
                    probe = np.frombuffer(body, dtype=tri_dtype, count=count, offset=offset)
                    if np.all(probe["n"] == 3):
                        faces_arr = probe["idx"].astype(np.uint32)
                        offset += count * tri_rec_sz
                        if verts is None:
                            raise ScanModelError("EMPTY_MESH", "PLY 未解析到顶点。")
                        v_total = verts.shape[0]
                        mask = np.all((faces_arr >= 0) & (faces_arr < v_total), axis=1)
                        return verts, np.ascontiguousarray(faces_arr[mask], dtype=np.uint32)

            # General variable-polygon binary PLY face parse
            for _ in range(count):
                poly: list[int] = []
                for p_idx, p in enumerate(props):
                    if p["is_list"]:
                        cnt_spec = _PLY_SCALAR_STRUCT.get(p["count_type"])
                        itm_spec = _PLY_SCALAR_STRUCT.get(p["item_type"])
                        if cnt_spec is None or itm_spec is None:
                            raise ScanModelError("INVALID_PLY", "二进制 PLY face 列表类型无效。")
                        if offset + cnt_spec[1] > total_len:
                            raise ScanModelError("INVALID_PLY", "二进制 PLY 面片数据被截断。")
                        n_items = int(struct.unpack_from(endian + cnt_spec[0], body, offset)[0])
                        offset += cnt_spec[1]
                        bytes_need = n_items * itm_spec[1]
                        if offset + bytes_need > total_len:
                            raise ScanModelError("INVALID_PLY", "二进制 PLY 面片索引被截断。")
                        if p_idx == list_prop_idx:
                            vals = struct.unpack_from(f"{endian}{n_items}{itm_spec[0]}", body, offset)
                            poly = [int(v) for v in vals]
                        offset += bytes_need
                    else:
                        spec = _PLY_SCALAR_STRUCT.get(p["type"])
                        if spec is None:
                            raise ScanModelError("INVALID_PLY", f"不支持的 PLY 属性类型：{p['type']}")
                        offset += spec[1]
                if len(poly) >= 3:
                    a = poly[0]
                    for k in range(1, len(poly) - 1):
                        faces_list.append((a, poly[k], poly[k + 1]))
            continue

        # Skip any other unknown element cleanly
        if not has_list:
            rec_sz = 0
            for p in props:
                spec = _PLY_SCALAR_STRUCT.get(p["type"])
                if spec is None:
                    raise ScanModelError("INVALID_PLY", f"不支持的 PLY 属性类型：{p['type']}")
                rec_sz += spec[1]
            offset += count * rec_sz
        else:
            for _ in range(count):
                for p in props:
                    if p["is_list"]:
                        cnt_spec = _PLY_SCALAR_STRUCT[p["count_type"]]
                        itm_spec = _PLY_SCALAR_STRUCT[p["item_type"]]
                        n_items = int(struct.unpack_from(endian + cnt_spec[0], body, offset)[0])
                        offset += cnt_spec[1] + n_items * itm_spec[1]
                    else:
                        offset += _PLY_SCALAR_STRUCT[p["type"]][1]

    if verts is None:
        raise ScanModelError("EMPTY_MESH", "PLY 未解析到顶点。")
    v_total = verts.shape[0]
    valid_faces = [
        f for f in faces_list if 0 <= f[0] < v_total and 0 <= f[1] < v_total and 0 <= f[2] < v_total
    ]
    return verts, np.asarray(valid_faces, dtype=np.uint32).reshape(-1, 3)


def validate_model_units(
    raw_bbox_mm: Mapping[str, float],
    task_dims_mm: Mapping[str, float | None] | None = None,
) -> dict[str, Any]:
    """Check whether raw parsed model dimensions look anomalous (e.g. meters or cm).

    NEVER modifies geometry silently; returns structured warning and explicit
    one-click conversion options for user confirmation.
    """
    lx = float(raw_bbox_mm["length_x_mm"])
    wy = float(raw_bbox_mm["width_y_mm"])
    hz = float(raw_bbox_mm["height_z_mm"])
    max_dim = max(lx, wy, hz)

    task_vals: list[float] = []
    if task_dims_mm is not None:
        for k in ("length_mm", "width_mm", "height_mm"):
            v = task_dims_mm.get(k)
            if v is not None and math.isfinite(float(v)) and float(v) > 0:
                task_vals.append(float(v))
    task_max = max(task_vals) if task_vals else None

    def _option(scale: float, label: str, unit_from: str, recommended: bool = False) -> dict[str, Any]:
        return {
            "scale_factor": scale,
            "label": label,
            "unit_from": unit_from,
            "recommended": recommended,
            "preview_bbox_mm": {
                "length_x_mm": _round_mm(lx * scale),
                "width_y_mm": _round_mm(wy * scale),
                "height_z_mm": _round_mm(hz * scale),
            },
        }

    # Case 1: Extremely small (< 5 mm) OR matches task_max / 1000 -> suspected meters (m)
    ratio_to_task = (task_max / max_dim) if (task_max is not None and max_dim > 1e-9) else None

    if max_dim < 5.0 or (ratio_to_task is not None and 500.0 <= ratio_to_task <= 1500.0):
        return {
            "status": "warning",
            "severity": "warning",
            "suspected_unit": "m",
            "suggested_scale_factor": 1000.0,
            "reason_code": "SUSPECTED_METERS",
            "title": "尺寸异常：疑似以「米 (m)」为单位导出",
            "message": (
                f"模型原始包围盒为 {lx:.3f} × {wy:.3f} × {hz:.3f}（最大边 {max_dim:.3f}），"
                f"远小于常见文物毫米尺寸，疑似以「米 (m)」导出。换算为毫米（×1000）后约为 "
                f"{lx * 1000.0:.1f} × {wy * 1000.0:.1f} × {hz * 1000.0:.1f} mm。"
                "系统不会静默修改，请核对后手动选择换算倍率或保持原值。"
            ),
            "options": [
                _option(1000.0, "米 → 毫米 (×1000)", "m", recommended=True),
                _option(10.0, "厘米 → 毫米 (×10)", "cm", recommended=False),
                _option(25.4, "英寸 → 毫米 (×25.4)", "in", recommended=False),
                _option(1.0, "保持原数值 (×1，按毫米导入)", "mm", recommended=False),
            ],
        }

    # Case 2: Small (5..50 mm) OR matches task_max / 10 -> suspected centimeters (cm)
    if max_dim < 50.0 or (ratio_to_task is not None and 7.0 <= ratio_to_task <= 13.5):
        return {
            "status": "warning",
            "severity": "warning",
            "suspected_unit": "cm",
            "suggested_scale_factor": 10.0,
            "reason_code": "SUSPECTED_CENTIMETERS",
            "title": "尺寸异常：疑似以「厘米 (cm)」为单位导出",
            "message": (
                f"模型原始包围盒为 {lx:.2f} × {wy:.2f} × {hz:.2f}（最大边 {max_dim:.2f}），"
                f"疑似以「厘米 (cm)」导出。换算为毫米（×10）后约为 "
                f"{lx * 10.0:.1f} × {wy * 10.0:.1f} × {hz * 10.0:.1f} mm。"
                "若器物本身为小型器物（如印章/玉佩），可选择保持原值；系统不会静默修改。"
            ),
            "options": [
                _option(10.0, "厘米 → 毫米 (×10)", "cm", recommended=True),
                _option(25.4, "英寸 → 毫米 (×25.4)", "in", recommended=False),
                _option(1000.0, "米 → 毫米 (×1000)", "m", recommended=False),
                _option(1.0, "保持原数值 (×1，按毫米导入)", "mm", recommended=False),
            ],
        }

    # Case 3: Matches task_max / 25.4 -> suspected inches (in)
    if ratio_to_task is not None and 21.0 <= ratio_to_task <= 30.0:
        return {
            "status": "warning",
            "severity": "warning",
            "suspected_unit": "in",
            "suggested_scale_factor": 25.4,
            "reason_code": "SUSPECTED_INCHES",
            "title": "尺寸异常：疑似以「英寸 (in)」为单位导出",
            "message": (
                f"模型原始最大边 {max_dim:.2f} 与任务录入最大边 {task_max:.1f} mm 比例接近 1:25.4，"
                f"疑似以「英寸 (in)」导出。换算为毫米（×25.4）后约为 "
                f"{lx * 25.4:.1f} × {wy * 25.4:.1f} × {hz * 25.4:.1f} mm。"
                "请核对后手动确认是否换算。"
            ),
            "options": [
                _option(25.4, "英寸 → 毫米 (×25.4)", "in", recommended=True),
                _option(10.0, "厘米 → 毫米 (×10)", "cm", recommended=False),
                _option(1.0, "保持原数值 (×1，按毫米导入)", "mm", recommended=False),
            ],
        }

    # Case 4: Oversized (> 5000 mm = 5 m) -> suspected micrometers or 0.1mm
    if max_dim > 5000.0:
        suggested = 0.001 if max_dim > 50_000.0 else 0.1
        return {
            "status": "warning",
            "severity": "warning",
            "suspected_unit": "um" if suggested == 0.001 else "0.1mm",
            "suggested_scale_factor": suggested,
            "reason_code": "SUSPECTED_OVERSIZED",
            "title": "尺寸异常：包围盒超过 5000 mm（5 米）",
            "message": (
                f"模型原始包围盒为 {lx:.1f} × {wy:.1f} × {hz:.1f}（最大边 {max_dim:.1f}），"
                "数值偏大，疑似导出单位非毫米（如微米 μm 或 0.1mm）。"
                "请核对后手动选择换算倍率或确认保持原值，系统不会静默修改。"
            ),
            "options": [
                _option(0.001, "微米 → 毫米 (÷1000)", "um", recommended=(suggested == 0.001)),
                _option(0.1, "缩小十倍 (×0.1)", "0.1mm", recommended=(suggested == 0.1)),
                _option(1.0, "保持原数值 (×1，按毫米导入)", "mm", recommended=False),
            ],
        }

    return {
        "status": "ok",
        "severity": "ok",
        "suspected_unit": "mm",
        "suggested_scale_factor": 1.0,
        "reason_code": "OK_MM",
        "title": "单位校验正常（毫米 mm）",
        "message": f"包围盒尺寸 {lx:.1f} × {wy:.1f} × {hz:.1f} mm 处于合理毫米范围内。",
        "options": [
            _option(1.0, "保持原数值 (×1，毫米)", "mm", recommended=True),
            _option(10.0, "厘米 → 毫米 (×10)", "cm", recommended=False),
            _option(1000.0, "米 → 毫米 (×1000)", "m", recommended=False),
        ],
    }


STRIDE_FALLBACK_DECIMATION_WARNING = (
    "模型面片分布极端不均，预览已回退为均匀抽稀（画面可能出现局部稀疏，原始模型文件与分层切片精度不受影响）。"
)


def _decimate_preview_mesh_voxel(
    vertices_f32: np.ndarray,
    faces_u32: np.ndarray,
    max_preview_triangles: int,
) -> tuple[np.ndarray, np.ndarray, str, str | None]:
    """Fast pure-NumPy 3D voxel vertex clustering LOD for huge (>80k face) preview meshes.

    Produces a continuous, non-porous surface preview in ~100-200 ms for 1M-face scans
    without ever modifying original mesh geometry on disk or used by slicing.
    Uses fixed-width structured row views for unique clustering and face deduplication
    so vertex/cluster indices never risk int64 packing overflow.
    """
    face_count = int(faces_u32.shape[0])
    if face_count <= max_preview_triangles or max_preview_triangles <= 0:
        return (
            np.ascontiguousarray(vertices_f32, dtype=np.float32),
            np.ascontiguousarray(faces_u32, dtype=np.uint32),
            "none",
            None,
        )

    mins = np.min(vertices_f32, axis=0).astype(np.float64)
    maxs = np.max(vertices_f32, axis=0).astype(np.float64)
    extents = np.maximum(maxs - mins, 1e-3)
    # Estimate surface area proxy from bbox to pick grid resolution so surface cells
    # yield ~0.65 * max_preview_triangles triangles (typically 2 tris per surface cell).
    surf_area_proxy = 2.0 * (
        extents[0] * extents[1] + extents[1] * extents[2] + extents[2] * extents[0]
    )
    target_cells = max(400.0, float(max_preview_triangles) * 0.42)
    cell_size = max(float(np.max(extents)) / 420.0, math.sqrt(surf_area_proxy / target_cells))

    void12 = np.dtype((np.void, 12))

    for _attempt in range(4):
        q_f64 = np.floor((vertices_f32.astype(np.float64) - mins[None, :]) / cell_size)
        q_i32 = np.ascontiguousarray(np.clip(q_f64, 0, 2_000_000_000), dtype=np.int32)
        q_view = q_i32.view(void12).ravel()
        uniq_cells, inverse = np.unique(q_view, return_inverse=True)
        n_clusters = int(uniq_cells.shape[0])

        remapped = inverse[faces_u32]
        valid = (
            (remapped[:, 0] != remapped[:, 1])
            & (remapped[:, 1] != remapped[:, 2])
            & (remapped[:, 2] != remapped[:, 0])
        )
        valid_faces = remapped[valid]
        if valid_faces.shape[0] == 0:
            break

        # Deduplicate faces by sorted uint32 triple via 12-byte row view (zero int64 overflow risk)
        sorted_f = np.ascontiguousarray(np.sort(valid_faces.astype(np.uint32, copy=False), axis=1))
        f_view = sorted_f.view(void12).ravel()
        _, first_idx = np.unique(f_view, return_index=True)
        dedup_faces = valid_faces[first_idx]

        if dedup_faces.shape[0] <= max_preview_triangles:
            # Compute mean position per cluster
            counts = np.bincount(inverse, minlength=n_clusters).astype(np.float64)
            counts = np.maximum(counts, 1.0)
            cx = np.bincount(inverse, weights=vertices_f32[:, 0], minlength=n_clusters) / counts
            cy = np.bincount(inverse, weights=vertices_f32[:, 1], minlength=n_clusters) / counts
            cz = np.bincount(inverse, weights=vertices_f32[:, 2], minlength=n_clusters) / counts
            cluster_verts = np.column_stack([cx, cy, cz]).astype(np.float32)

            used_v, v_inv = np.unique(dedup_faces.ravel(), return_inverse=True)
            out_verts = np.ascontiguousarray(cluster_verts[used_v], dtype=np.float32)
            out_faces = np.ascontiguousarray(v_inv.astype(np.uint32).reshape(-1, 3))
            return out_verts, out_faces, "voxel_clustering", None

        # Increase cell size proportionally to shrink triangle count inside budget
        ratio = math.sqrt(float(dedup_faces.shape[0]) / float(max_preview_triangles))
        cell_size *= max(1.22, ratio * 1.12)

    # Deterministic stride fallback if geometry is extremely irregular (surfaced explicitly!)
    step = max(1, int(math.ceil(face_count / float(max_preview_triangles))))
    sub_faces = faces_u32[::step]
    used_v, inverse = np.unique(sub_faces.ravel(), return_inverse=True)
    return (
        np.ascontiguousarray(vertices_f32[used_v], dtype=np.float32),
        np.ascontiguousarray(inverse.astype(np.uint32).reshape(-1, 3)),
        "stride_fallback",
        STRIDE_FALLBACK_DECIMATION_WARNING,
    )


def _build_preview_mesh(
    vertices_mm: np.ndarray,
    faces: np.ndarray,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any]:
    """Prepare centered Three.js preview buffers (vertices centered in XY, Z base at 0)."""
    mins = np.min(vertices_mm, axis=0)
    maxs = np.max(vertices_mm, axis=0)
    cx = 0.5 * (float(mins[0]) + float(maxs[0]))
    cy = 0.5 * (float(mins[1]) + float(maxs[1]))
    min_z = float(mins[2])

    centered = vertices_mm.astype(np.float32, copy=True)
    centered[:, 0] -= cx
    centered[:, 1] -= cy
    centered[:, 2] -= min_z

    face_count = int(faces.shape[0])
    is_decimated = False
    decimation_method = "none"
    decimation_warning: str | None = None
    preview_verts = centered
    preview_faces = faces.astype(np.uint32, copy=False)

    if face_count > max_preview_triangles and max_preview_triangles > 0:
        is_decimated = True
        preview_verts, preview_faces, decimation_method, decimation_warning = (
            _decimate_preview_mesh_voxel(
                centered, preview_faces, max_preview_triangles=max_preview_triangles
            )
        )
    else:
        preview_verts = np.ascontiguousarray(preview_verts, dtype=np.float32)
        preview_faces = np.ascontiguousarray(preview_faces, dtype=np.uint32)

    v_b64 = base64.b64encode(preview_verts.astype("<f4", copy=False).tobytes()).decode("ascii")
    i_b64 = base64.b64encode(preview_faces.astype("<u4", copy=False).tobytes()).decode("ascii")

    return {
        "vertices_f32_b64": v_b64,
        "indices_u32_b64": i_b64,
        "preview_vertex_count": int(preview_verts.shape[0]),
        "preview_triangle_count": int(preview_faces.shape[0]),
        "is_decimated": is_decimated,
        "decimation_method": decimation_method,
        "decimation_warning": decimation_warning,
        "center_offset_mm": [_round_mm(cx), _round_mm(cy), _round_mm(min_z)],
    }


def inspect_scan_model(
    file_path: str,
    scale_factor: float = 1.0,
    include_preview: bool = True,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
    task_dims_mm: Mapping[str, float | None] | None = None,
    pose_rotation_deg: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Parse STL/OBJ/PLY model file, compute vertex/face counts, bbox (mm), unit check, and preview mesh.

    When pose_rotation_deg is provided, the same non-destructive pose rotation
    transform is applied to vertices before computing bbox_mm and preview_mesh;
    the original file is never written and raw_bbox_mm remains unscaled raw data.
    """
    path = Path(file_path)
    if not path.is_file():
        raise ScanModelError("FILE_NOT_FOUND", f"模型文件不存在：{file_path}")

    ext = path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED_SCAN_FORMATS:
        raise ScanModelError(
            "UNSUPPORTED_FORMAT",
            f"不支持的三维模型格式「.{ext or '未知'}」，仅支持 STL、OBJ、PLY 格式。",
        )

    scale = float(scale_factor)
    if not math.isfinite(scale) or scale <= 0.0 or scale > 100_000.0:
        raise ScanModelError("INVALID_SCALE", "换算倍率必须为大于 0 的有限数值。")

    data = path.read_bytes()
    if len(data) == 0:
        raise ScanModelError("EMPTY_FILE", "模型文件为空（0 字节）。")

    if ext == "stl":
        verts, faces, variant = _parse_stl_bytes(data)
    elif ext == "obj":
        verts, faces, variant = _parse_obj_bytes(data)
    else:
        verts, faces, variant = _parse_ply_bytes(data)

    raw_bbox_mm = _compute_bbox_mm(verts)
    scaled_verts_f64 = verts.astype(np.float64) * scale
    raw_scaled_bbox_mm = _compute_bbox_mm(scaled_verts_f64)
    applied_angles: list[float] = [0.0, 0.0, 0.0]
    use_pose = False
    if pose_rotation_deg is not None:
        if len(pose_rotation_deg) != 3:
            raise ScanModelError("INVALID_ROTATION", "姿态旋转必须包含 X/Y/Z 三个角度值。")
        parsed_angles = [float(v) for v in pose_rotation_deg]
        if not all(math.isfinite(v) for v in parsed_angles):
            raise ScanModelError("INVALID_ROTATION", "姿态旋转角度必须为有限数值。")
        applied_angles = parsed_angles
        use_pose = any(abs(v) > 1e-9 for v in applied_angles)
    bbox_reference = scaled_verts_f64
    if use_pose:
        from .mesh_pose import apply_pose_rotation

        posed_verts, _ = apply_pose_rotation(scaled_verts_f64, applied_angles)
        bbox_reference = posed_verts
        view_verts = posed_verts.astype(np.float32)
    else:
        view_verts = scaled_verts_f64.astype(np.float32)
    bbox_mm = _compute_bbox_mm(bbox_reference)
    unit_check = validate_model_units(raw_bbox_mm, task_dims_mm=task_dims_mm)

    result: dict[str, Any] = {
        "unit": "mm",
        "file_path": str(path),
        "filename": path.name,
        "file_format": ext,
        "format_variant": variant,
        "file_size_bytes": len(data),
        "vertex_count": int(verts.shape[0]),
        "face_count": int(faces.shape[0]),
        "scale_factor": scale,
        "raw_bbox_mm": raw_bbox_mm,
        "raw_scaled_bbox_mm": raw_scaled_bbox_mm,
        "bbox_mm": bbox_mm,
        "pose_rotation_deg": [round(v, 6) for v in applied_angles],
        "pose_applied": use_pose,
        "unit_check": unit_check,
        "preview_mesh": None,
    }

    if include_preview:
        result["preview_mesh"] = _build_preview_mesh(
            view_verts, faces, max_preview_triangles=max_preview_triangles
        )

    return result


def parse_scan_mesh_file(
    file_path: str,
    scale_factor: float = 1.0,
) -> dict[str, Any]:
    """Parse a scan mesh file and return raw and scaled-mm vertices plus faces.

    Geometry is never modified; shared by inspection, pose suggestion and
    non-destructive pose preview rendering.
    """
    path = Path(file_path)
    if not path.is_file():
        raise ScanModelError("FILE_NOT_FOUND", f"模型文件不存在：{file_path}")
    ext = path.suffix.lower().lstrip(".")
    if ext not in SUPPORTED_SCAN_FORMATS:
        raise ScanModelError(
            "UNSUPPORTED_FORMAT",
            f"不支持的三维模型格式「.{ext or '未知'}」，仅支持 STL、OBJ、PLY 格式。",
        )
    scale = float(scale_factor)
    if not math.isfinite(scale) or scale <= 0.0 or scale > 100_000.0:
        raise ScanModelError("INVALID_SCALE", "换算倍率必须为大于 0 的有限数值。")
    data = path.read_bytes()
    if len(data) == 0:
        raise ScanModelError("EMPTY_FILE", "模型文件为空（0 字节）。")
    if ext == "stl":
        verts, faces, variant = _parse_stl_bytes(data)
    elif ext == "obj":
        verts, faces, variant = _parse_obj_bytes(data)
    else:
        verts, faces, variant = _parse_ply_bytes(data)
    raw_bbox_mm = _compute_bbox_mm(verts)
    raw_vertices = verts.astype(np.float64, copy=True)
    scaled_vertices = raw_vertices * scale if abs(scale - 1.0) > 1e-12 else raw_vertices.copy()
    return {
        "unit": "mm",
        "file_path": str(path),
        "filename": path.name,
        "file_format": ext,
        "format_variant": variant,
        "file_size_bytes": len(data),
        "raw_vertices": raw_vertices,
        "scaled_vertices": scaled_vertices,
        "faces": faces.astype(np.int64, copy=False),
        "raw_bbox_mm": raw_bbox_mm,
        "scale_factor": scale,
    }


def _bottle_profile_points(
    max_radius_mm: float = DEMO_BOTTLE_LENGTH_X_MM / 2.0,
    height_mm: float = DEMO_BOTTLE_HEIGHT_Z_MM,
) -> list[tuple[float, float]]:
    """Return (z_mm, radius_mm) profile for a classic Meiping porcelain bottle.

    Guarantees exact min_z = 0, max_z = height_mm, and peak radius == max_radius_mm.
    """
    # Normalized (z_frac, r_frac) profile with exact peak r_frac = 1.0 at shoulder/belly
    norm_profile = [
        (0.000, 0.56),  # Foot ring base
        (0.030, 0.58),
        (0.080, 0.62),
        (0.150, 0.70),
        (0.240, 0.80),
        (0.350, 0.90),
        (0.470, 0.97),
        (0.570, 1.00),  # Exact widest belly diameter = 120.0 mm
        (0.660, 0.98),
        (0.740, 0.90),
        (0.805, 0.74),  # Shoulder taper
        (0.855, 0.50),
        (0.895, 0.34),  # Narrow neck
        (0.935, 0.32),
        (0.968, 0.37),  # Slight flared lip
        (1.000, 0.42),  # Exact top rim height = 240.0 mm
    ]
    return [(zf * height_mm, rf * max_radius_mm) for zf, rf in norm_profile]


def _write_binary_stl(output_path: Path, triangles: np.ndarray, header_text: str) -> int:
    """Write an (F, 3, 3) float32 array of triangles to binary STL."""
    tri_count = int(triangles.shape[0])
    v0 = triangles[:, 0, :]
    v1 = triangles[:, 1, :]
    v2 = triangles[:, 2, :]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    safe_norms = np.where(norms > 1e-9, norms, 1.0)
    normals = (normals / safe_norms).astype(np.float32)

    stl_dtype = np.dtype(
        [
            ("normal", "<f4", (3,)),
            ("v0", "<f4", (3,)),
            ("v1", "<f4", (3,)),
            ("v2", "<f4", (3,)),
            ("attr", "<u2"),
        ]
    )
    records = np.zeros(tri_count, dtype=stl_dtype)
    records["normal"] = normals
    records["v0"] = v0.astype("<f4")
    records["v1"] = v1.astype("<f4")
    records["v2"] = v2.astype("<f4")
    records["attr"] = 0

    header_bytes = header_text.encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        fh.write(header_bytes)
        fh.write(struct.pack("<I", tri_count))
        fh.write(records.tobytes())
    return output_path.stat().st_size


def generate_demo_bottle_stl(
    output_path: str,
    length_x_mm: float = DEMO_BOTTLE_LENGTH_X_MM,
    width_y_mm: float = DEMO_BOTTLE_WIDTH_Y_MM,
    height_z_mm: float = DEMO_BOTTLE_HEIGHT_Z_MM,
    radial_segments: int = 64,
) -> dict[str, Any]:
    """Generate a watertight synthetic bottle binary STL with exact mm bounding box.

    Default preset: 120.0 × 120.0 × 240.0 mm (Meiping porcelain bottle).
    radial_segments is rounded up to a multiple of 4 so cardinal axes hit exact ±L/2, ±W/2.
    """
    n_theta = max(16, int(math.ceil(radial_segments / 4.0)) * 4)
    rx_scale = float(length_x_mm) / 2.0
    ry_scale = float(width_y_mm) / 2.0
    height = float(height_z_mm)
    if rx_scale <= 0 or ry_scale <= 0 or height <= 0:
        raise ScanModelError("INVALID_DIMENSIONS", "演示瓶体长宽高必须大于 0 mm。")

    profile = _bottle_profile_points(max_radius_mm=1.0, height_mm=height)
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)
    # Snap cardinal angles to exact 0 / ±1 so float32 bounding box is mathematically exact
    cos_t[0] = 1.0
    sin_t[0] = 0.0
    cos_t[n_theta // 4] = 0.0
    sin_t[n_theta // 4] = 1.0
    cos_t[n_theta // 2] = -1.0
    sin_t[n_theta // 2] = 0.0
    cos_t[3 * n_theta // 4] = 0.0
    sin_t[3 * n_theta // 4] = -1.0

    rings: list[np.ndarray] = []
    for z_mm, r_norm in profile:
        ring = np.column_stack(
            [
                (r_norm * rx_scale * cos_t).astype(np.float32),
                (r_norm * ry_scale * sin_t).astype(np.float32),
                np.full(n_theta, z_mm, dtype=np.float32),
            ]
        )
        rings.append(ring)

    tri_list: list[np.ndarray] = []

    # Side surface quads split into two outward-facing triangles
    for r_idx in range(len(rings) - 1):
        lower = rings[r_idx]
        upper = rings[r_idx + 1]
        lower_next = np.roll(lower, -1, axis=0)
        upper_next = np.roll(upper, -1, axis=0)
        tri_a = np.stack([lower, lower_next, upper_next], axis=1)
        tri_b = np.stack([lower, upper_next, upper], axis=1)
        tri_list.append(tri_a)
        tri_list.append(tri_b)

    # Bottom cap (outward normal -Z)
    bottom_ring = rings[0]
    bottom_next = np.roll(bottom_ring, -1, axis=0)
    bottom_center = np.broadcast_to(
        np.array([[0.0, 0.0, 0.0]], dtype=np.float32), (n_theta, 3)
    )
    tri_list.append(np.stack([bottom_center, bottom_next, bottom_ring], axis=1))

    # Top cap (outward normal +Z)
    top_ring = rings[-1]
    top_next = np.roll(top_ring, -1, axis=0)
    top_center = np.broadcast_to(
        np.array([[0.0, 0.0, height]], dtype=np.float32), (n_theta, 3)
    )
    tri_list.append(np.stack([top_center, top_ring, top_next], axis=1))

    all_tris = np.concatenate(tri_list, axis=0).astype(np.float32)
    out = Path(output_path)
    file_size = _write_binary_stl(
        out,
        all_tris,
        header_text="PackStudio POP4 Demo Bottle STL (unit: mm)",
    )

    inspected = inspect_scan_model(str(out), scale_factor=1.0, include_preview=False)
    return {
        "unit": "mm",
        "output_path": str(out),
        "filename": out.name,
        "preset_filename": DEMO_BOTTLE_FILENAME,
        "scanner_model": DEFAULT_SCANNER_MODEL,
        "file_size_bytes": file_size,
        "vertex_count": inspected["vertex_count"],
        "face_count": inspected["face_count"],
        "bbox_mm": inspected["bbox_mm"],
    }
