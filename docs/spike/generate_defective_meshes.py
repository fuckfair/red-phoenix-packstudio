"""Generate clean watertight reference meshes and synthetic defective scan meshes (strictly in mm).

Cases:
1. bottle_std        : Standard PackStudio Meiping demo bottle (120 x 120 x 240 mm, 2,048 faces)
2. ornament_irregular: Asymmetric irregular artifact with concave waist & side lug (160 x 110 x 90 mm, ~4,736 faces)
3. bottle_dense      : High-density POP 4-like Meiping bottle (120 x 120 x 240 mm, 32,768 faces)

Defects deterministically injected into each clean mesh:
- Holes: turntable bottom blind-spot large hole + curved/non-convex side hole + small hole
- Isolated fragments: 3 floating scan-noise clusters outside the artifact (+15..30 mm, distorting bbox)
- Inverted normals: 15% of main-body faces have reversed vertex winding
- Duplicate faces: 3% duplicated (half same-winding, half opposite-winding)
- Degenerate faces: 12 zero-area faces (repeated vertices & collinear triangles)
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from mesh_metrics import evaluate_mesh, write_binary_stl


def _meiping_norm_profile() -> list[tuple[float, float]]:
    """Exact PackStudio Meiping bottle profile (z_frac, r_frac)."""
    return [
        (0.000, 0.56),
        (0.030, 0.58),
        (0.080, 0.62),
        (0.150, 0.70),
        (0.240, 0.80),
        (0.350, 0.90),
        (0.470, 0.97),
        (0.570, 1.00),
        (0.660, 0.98),
        (0.740, 0.90),
        (0.805, 0.74),
        (0.855, 0.50),
        (0.895, 0.34),
        (0.935, 0.32),
        (0.968, 0.37),
        (1.000, 0.42),
    ]


def _interp_profile(base: list[tuple[float, float]], target_rings: int) -> list[tuple[float, float]]:
    if target_rings <= len(base):
        return base
    zs = np.array([p[0] for p in base], dtype=np.float64)
    rs = np.array([p[1] for p in base], dtype=np.float64)
    z_new = np.linspace(0.0, 1.0, target_rings)
    r_new = np.interp(z_new, zs, rs)
    # Preserve exact max radius 1.0
    r_new = r_new / float(np.max(r_new))
    return [(float(z), float(r)) for z, r in zip(z_new, r_new)]


def build_bottle_mesh(
    length_x_mm: float = 120.0,
    width_y_mm: float = 120.0,
    height_z_mm: float = 240.0,
    radial_segments: int = 64,
    num_rings: int = 16,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Build a watertight Meiping bottle mesh (exact mm bbox) + ring metadata for hole injection."""
    n_theta = max(16, int(math.ceil(radial_segments / 4.0)) * 4)
    profile = _interp_profile(_meiping_norm_profile(), num_rings)
    rx = length_x_mm / 2.0
    ry = width_y_mm / 2.0

    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)
    cos_t[0], sin_t[0] = 1.0, 0.0
    cos_t[n_theta // 4], sin_t[n_theta // 4] = 0.0, 1.0
    cos_t[n_theta // 2], sin_t[n_theta // 2] = -1.0, 0.0
    cos_t[3 * n_theta // 4], sin_t[3 * n_theta // 4] = 0.0, -1.0

    verts: list[np.ndarray] = []
    for zf, rf in profile:
        ring = np.column_stack(
            [
                rf * rx * cos_t,
                rf * ry * sin_t,
                np.full(n_theta, zf * height_z_mm, dtype=np.float64),
            ]
        )
        verts.append(ring)

    # Bottom center & top center vertices
    bottom_center_idx = len(profile) * n_theta
    top_center_idx = bottom_center_idx + 1
    verts.append(np.array([[0.0, 0.0, 0.0], [0.0, 0.0, height_z_mm]], dtype=np.float64))
    vertices = np.vstack(verts)

    faces: list[tuple[int, int, int]] = []
    face_tags: list[tuple[str, int, int]] = []  # (region, ring_idx, seg_idx)

    for r in range(len(profile) - 1):
        base0 = r * n_theta
        base1 = (r + 1) * n_theta
        for s in range(n_theta):
            sn = (s + 1) % n_theta
            a, b = base0 + s, base0 + sn
            c, d = base1 + sn, base1 + s
            faces.append((a, b, c))
            face_tags.append(("side", r, s))
            faces.append((a, c, d))
            face_tags.append(("side", r, s))

    # Bottom cap (outward normal -Z)
    for s in range(n_theta):
        sn = (s + 1) % n_theta
        faces.append((bottom_center_idx, sn, s))
        face_tags.append(("bottom", 0, s))

    # Top cap (outward normal +Z)
    top_base = (len(profile) - 1) * n_theta
    for s in range(n_theta):
        sn = (s + 1) % n_theta
        faces.append((top_center_idx, top_base + s, top_base + sn))
        face_tags.append(("top", len(profile) - 1, s))

    return (
        vertices,
        np.asarray(faces, dtype=np.int64),
        {"n_theta": n_theta, "n_rings": len(profile), "face_tags": face_tags},
    )


def build_irregular_ornament_mesh(
    target_length_x_mm: float = 160.0,
    target_width_y_mm: float = 110.0,
    target_height_z_mm: float = 90.0,
    radial_segments: int = 72,
    num_rings: int = 32,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Build an asymmetric, concave-waisted irregular ornament (exact 160 x 110 x 90 mm).

    Mimics PackStudio DEMO-PS-V1-ORNAMENT: sculpted body with asymmetrical protruding
    wing/ear, pinched concave waist, flat pedestal foot, and domed crest.
    """
    n_theta = radial_segments
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    z_fracs = np.linspace(0.0, 1.0, num_rings)

    rings: list[np.ndarray] = []
    for zf in z_fracs:
        # Base envelope: pedestal foot -> concave waist -> protruding asymmetric wing -> crest
        waist = 1.0 - 0.30 * math.exp(-((zf - 0.36) / 0.14) ** 2)
        crown_taper = 1.0 - 0.58 * (max(0.0, (zf - 0.62) / 0.38) ** 1.6)
        base_r = waist * crown_taper

        # Asymmetric directional lobes (wing on +X, stubby ear on -X/+Y, concave back)
        wing_z = math.exp(-((zf - 0.55) / 0.22) ** 2)
        ear_z = math.exp(-((zf - 0.42) / 0.18) ** 2)
        r_theta = (
            base_r * (1.0 + 0.16 * np.cos(2.0 * thetas) - 0.08 * np.sin(3.0 * thetas))
            + 0.42 * wing_z * np.exp(-((np.arctan2(np.sin(thetas - 0.25), np.cos(thetas - 0.25))) / 0.52) ** 2)
            + 0.26 * ear_z * np.exp(-((np.arctan2(np.sin(thetas - 2.35), np.cos(thetas - 2.35))) / 0.48) ** 2)
        )
        r_theta = np.maximum(r_theta, 0.18)
        # Subtle spine S-curve shift along X/Y
        shift_x = 0.08 * math.sin(math.pi * zf)
        shift_y = -0.05 * math.sin(2.0 * math.pi * zf)
        x = r_theta * np.cos(thetas) + shift_x
        y = 0.72 * r_theta * np.sin(thetas) + shift_y
        z = np.full(n_theta, zf, dtype=np.float64)
        rings.append(np.column_stack([x, y, z]))

    raw = np.vstack(rings)
    # Normalize to exact target bbox: X in [-L/2, L/2], Y in [-W/2, W/2], Z in [0, H]
    mins = np.min(raw, axis=0)
    maxs = np.max(raw, axis=0)
    spans = maxs - mins
    norm = np.empty_like(raw)
    norm[:, 0] = ((raw[:, 0] - mins[0]) / spans[0] - 0.5) * target_length_x_mm
    norm[:, 1] = ((raw[:, 1] - mins[1]) / spans[1] - 0.5) * target_width_y_mm
    norm[:, 2] = ((raw[:, 2] - mins[2]) / spans[2]) * target_height_z_mm

    bottom_ring = norm[:n_theta]
    top_ring = norm[(num_rings - 1) * n_theta : num_rings * n_theta]
    bottom_center = np.array([[float(np.mean(bottom_ring[:, 0])), float(np.mean(bottom_ring[:, 1])), 0.0]])
    top_center = np.array(
        [[float(np.mean(top_ring[:, 0])), float(np.mean(top_ring[:, 1])), target_height_z_mm]]
    )
    bottom_center_idx = num_rings * n_theta
    top_center_idx = bottom_center_idx + 1
    vertices = np.vstack([norm, bottom_center, top_center])

    faces: list[tuple[int, int, int]] = []
    face_tags: list[tuple[str, int, int]] = []

    for r in range(num_rings - 1):
        b0 = r * n_theta
        b1 = (r + 1) * n_theta
        for s in range(n_theta):
            sn = (s + 1) % n_theta
            a, b = b0 + s, b0 + sn
            c, d = b1 + sn, b1 + s
            faces.append((a, b, c))
            face_tags.append(("side", r, s))
            faces.append((a, c, d))
            face_tags.append(("side", r, s))

    for s in range(n_theta):
        sn = (s + 1) % n_theta
        faces.append((bottom_center_idx, sn, s))
        face_tags.append(("bottom", 0, s))

    top_base = (num_rings - 1) * n_theta
    for s in range(n_theta):
        sn = (s + 1) % n_theta
        faces.append((top_center_idx, top_base + s, top_base + sn))
        face_tags.append(("top", num_rings - 1, s))

    return (
        vertices,
        np.asarray(faces, dtype=np.int64),
        {"n_theta": n_theta, "n_rings": num_rings, "face_tags": face_tags},
    )


def _make_octahedron_fragment(center_mm: np.ndarray, radius_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """Create a tiny closed octahedron noise fragment (6 verts, 8 faces) in mm."""
    v = np.array(
        [
            [radius_mm, 0.0, 0.0],
            [-radius_mm, 0.0, 0.0],
            [0.0, radius_mm, 0.0],
            [0.0, -radius_mm, 0.0],
            [0.0, 0.0, radius_mm],
            [0.0, 0.0, -radius_mm],
        ],
        dtype=np.float64,
    ) + center_mm[None, :]
    f = np.array(
        [
            [0, 2, 4],
            [2, 1, 4],
            [1, 3, 4],
            [3, 0, 4],
            [2, 0, 5],
            [1, 2, 5],
            [3, 1, 5],
            [0, 3, 5],
        ],
        dtype=np.int64,
    )
    return v, f


def _make_sheet_fragment(center_mm: np.ndarray, size_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """Create a small open 2x2 quad patch (9 verts, 8 faces) mimicking turntable rim noise."""
    xs = np.linspace(-size_mm / 2.0, size_mm / 2.0, 3)
    ys = np.linspace(-size_mm / 2.0, size_mm / 2.0, 3)
    pts = []
    for yi, y in enumerate(ys):
        for xi, x in enumerate(xs):
            pts.append([x, y, 0.25 * size_mm * math.sin(xi + yi)])
    v = np.asarray(pts, dtype=np.float64) + center_mm[None, :]
    f = []
    for r in range(2):
        for c in range(2):
            a = r * 3 + c
            b = a + 1
            d = a + 3
            e = d + 1
            f.append([a, b, e])
            f.append([a, e, d])
    return v, np.asarray(f, dtype=np.int64)


def inject_defects(
    vertices: np.ndarray,
    faces: np.ndarray,
    meta: dict[str, Any],
    case_name: str,
    seed: int = 202604,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Deterministically inject realistic 3D scan defects into a clean watertight mesh."""
    rng = np.random.default_rng(seed)
    n_theta = int(meta["n_theta"])
    n_rings = int(meta["n_rings"])
    tags: list[tuple[str, int, int]] = meta["face_tags"]

    remove_mask = np.zeros(faces.shape[0], dtype=bool)
    hole_spec: list[str] = []

    if case_name in ("bottle_std", "bottle_dense"):
        # 1) Large turntable bottom blind-spot hole (remove entire bottom cap fan)
        for idx, (reg, r, s) in enumerate(tags):
            if reg == "bottom":
                remove_mask[idx] = True
        hole_spec.append(f"bottom_cap_hole ({n_theta} boundary edges)")

        # 2) Curved belly hole (reflective glaze blind spot)
        r_mid = max(2, int(n_rings * 0.45))
        r_span = max(2, n_rings // 8)
        s_start = n_theta // 6
        s_span = max(3, n_theta // 14)
        for idx, (reg, r, s) in enumerate(tags):
            if reg == "side" and r_mid <= r < r_mid + r_span and s_start <= s < s_start + s_span:
                remove_mask[idx] = True
        hole_spec.append(f"curved_belly_hole ({r_span}x{s_span} quads)")

        # 3) Small shoulder pinhole (1 quad = 2 tris, 4 boundary edges)
        r_sh = min(n_rings - 3, int(n_rings * 0.78))
        s_sh = (3 * n_theta) // 5
        for idx, (reg, r, s) in enumerate(tags):
            if reg == "side" and r == r_sh and s == s_sh:
                remove_mask[idx] = True
        hole_spec.append("small_shoulder_hole (1 quad, 4 boundary edges)")
    else:
        # Irregular ornament:
        # 1) Bottom turntable blind-spot hole (half-open base cap: 24-edge sector + center)
        for idx, (reg, r, s) in enumerate(tags):
            if reg == "bottom":
                remove_mask[idx] = True
        hole_spec.append(f"bottom_cap_hole ({n_theta} boundary edges)")

        # 2) Non-convex L-shaped hole across the concave waist + wing boundary
        #    Specifically designed to stress-test naive fan triangulation!
        for idx, (reg, r, s) in enumerate(tags):
            if reg != "side":
                continue
            in_vert_bar = (10 <= r <= 17) and (6 <= s <= 8)
            in_horiz_bar = (10 <= r <= 12) and (6 <= s <= 15)
            if in_vert_bar or in_horiz_bar:
                remove_mask[idx] = True
        hole_spec.append("non_convex_L_shaped_waist_hole")

        # 3) Small back-side hole (2 quads)
        for idx, (reg, r, s) in enumerate(tags):
            if reg == "side" and r == 20 and s in (44, 45):
                remove_mask[idx] = True
        hole_spec.append("small_back_hole (2 quads, 6 boundary edges)")

    kept_faces = faces[~remove_mask].copy()
    removed_hole_faces = int(np.sum(remove_mask))

    # 4) Flip 15% of main-body face normals (winding reversal)
    n_main = kept_faces.shape[0]
    flip_count = max(1, int(round(n_main * 0.15)))
    flip_indices = rng.choice(n_main, size=flip_count, replace=False)
    kept_faces[flip_indices] = kept_faces[flip_indices][:, [0, 2, 1]]

    # 5) Inject 3% duplicate faces (half exact duplicates, half opposite-winding duplicates)
    dup_count = max(2, int(round(n_main * 0.03)))
    dup_indices = rng.choice(n_main, size=dup_count, replace=False)
    dup_faces = kept_faces[dup_indices].copy()
    half = dup_count // 2
    dup_faces[half:] = dup_faces[half:][:, [0, 2, 1]]

    # 6) Inject 12 degenerate zero-area faces (6 repeated-vertex, 6 collinear)
    degen_faces: list[list[int]] = []
    sample_f = kept_faces[:6]
    for f in sample_f:
        degen_faces.append([int(f[0]), int(f[0]), int(f[1])])
    # Collinear points appended as extra vertices on an existing edge
    extra_verts_list: list[np.ndarray] = [vertices]
    v_offset = vertices.shape[0]
    for k in range(6):
        ia, ib = int(kept_faces[k, 0]), int(kept_faces[k, 1])
        mid = 0.5 * (vertices[ia] + vertices[ib])
        extra_verts_list.append(mid.reshape(1, 3))
        degen_faces.append([ia, v_offset, ib])
        v_offset += 1

    # 7) Inject 3 isolated floating scan-noise fragments outside the artifact bbox (+18..28 mm)
    #    Intentionally inflates raw bbox so fragment removal is measurable on bbox_mm!
    mins = np.min(vertices, axis=0)
    maxs = np.max(vertices, axis=0)
    frag_faces_list: list[np.ndarray] = []
    frag_centers = [
        np.array([maxs[0] + 22.0, 0.0, maxs[2] * 0.35]),
        np.array([mins[0] - 18.0, maxs[1] + 16.0, maxs[2] * 0.12]),
        np.array([0.0, mins[1] - 24.0, maxs[2] + 15.0]),
    ]
    frag_face_count = 0
    for fi, center in enumerate(frag_centers):
        if fi % 2 == 0:
            fv, ff = _make_octahedron_fragment(center, radius_mm=3.5)
        else:
            fv, ff = _make_sheet_fragment(center, size_mm=6.0)
        extra_verts_list.append(fv)
        frag_faces_list.append(ff + v_offset)
        v_offset += fv.shape[0]
        frag_face_count += ff.shape[0]

    out_verts = np.vstack(extra_verts_list)
    out_faces = np.vstack(
        [
            kept_faces,
            dup_faces,
            np.asarray(degen_faces, dtype=np.int64),
            *frag_faces_list,
        ]
    )

    defect_log = {
        "seed": seed,
        "holes": hole_spec,
        "removed_hole_faces": removed_hole_faces,
        "flipped_faces": int(flip_count),
        "duplicate_faces_injected": int(dup_count),
        "degenerate_faces_injected": len(degen_faces),
        "floating_fragments": len(frag_centers),
        "floating_fragment_faces": frag_face_count,
    }
    return out_verts, out_faces, defect_log


def generate_all_cases(out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("bottle_std", lambda: build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=64, num_rings=16)),
        (
            "ornament_irregular",
            lambda: build_irregular_ornament_mesh(160.0, 110.0, 90.0, radial_segments=72, num_rings=32),
        ),
        (
            "bottle_dense",
            lambda: build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=128, num_rings=128),
        ),
    ]

    manifest: dict[str, Any] = {"unit": "mm", "cases": {}}
    for idx, (name, builder) in enumerate(specs):
        clean_v, clean_f, meta = builder()
        clean_path = out_dir / f"{name}_clean.stl"
        write_binary_stl(clean_path, clean_v, clean_f, f"PackStudio Spike Clean {name} (mm)")
        clean_metrics = evaluate_mesh(clean_v, clean_f)
        if not clean_metrics["is_watertight"] or not clean_metrics["outward_normals_ok"]:
            raise RuntimeError(f"Clean reference mesh {name} failed sanity check: {clean_metrics}")

        broken_v, broken_f, defect_log = inject_defects(clean_v, clean_f, meta, name, seed=202604 + idx)
        broken_path = out_dir / f"{name}_broken.stl"
        write_binary_stl(broken_path, broken_v, broken_f, f"PackStudio Spike Broken {name} (mm)")
        broken_metrics = evaluate_mesh(broken_v, broken_f, reference=clean_metrics)

        manifest["cases"][name] = {
            "clean_stl": str(clean_path),
            "broken_stl": str(broken_path),
            "defects": defect_log,
            "clean_metrics": clean_metrics,
            "broken_metrics": broken_metrics,
        }

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic defective 3D scan meshes (mm).")
    parser.add_argument(
        "--out-dir",
        default="/tmp/pack27_spike_meshes",
        help="Output directory for generated STL files and manifest.json.",
    )
    args = parser.parse_args()
    manifest = generate_all_cases(Path(args.out_dir))
    for name, info in manifest["cases"].items():
        cm = info["clean_metrics"]
        bm = info["broken_metrics"]
        cb = cm["bbox_mm"]
        bb = bm["bbox_mm"]
        print(
            f"[{name}]\n"
            f"  clean : V={cm['vertex_count']:6d} F={cm['face_count']:6d} "
            f"bbox={cb['length_x_mm']:.1f}x{cb['width_y_mm']:.1f}x{cb['height_z_mm']:.1f} mm "
            f"watertight={cm['is_watertight']} outward={cm['outward_normals_ok']} vol={cm['signed_volume_mm3']:.0f}\n"
            f"  broken: V={bm['vertex_count']:6d} F={bm['face_count']:6d} "
            f"bbox={bb['length_x_mm']:.1f}x{bb['width_y_mm']:.1f}x{bb['height_z_mm']:.1f} mm "
            f"(dev={bm['bbox_dim_max_dev_mm']:.1f} mm) "
            f"watertight={bm['is_watertight']} bnd={bm['boundary_edges']} non_man={bm['non_manifold_edges']} "
            f"comp={bm['connected_components']} dup={bm['duplicate_faces']} deg={bm['degenerate_faces']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
