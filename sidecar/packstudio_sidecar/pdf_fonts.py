"""TrueType CJK font discovery, subsetting, and PDF Type0/CIDFontType2 embedding.

Embeds a compact, standards-compliant TrueType font subset (``/FontFile2``) together
with exact ``/W`` glyph widths, ``/CIDToGIDMap /Identity``, and a ``/ToUnicode`` CMap
so Simplified Chinese, ASCII, and technical symbols render identically and extract
cleanly (e.g., via ``pdftotext`` or macOS PDFKit) in any PDF viewer on any OS.

Uses ``fontTools`` (already locked via ``ezdxf``) and system TrueType CJK fonts
(with optional ``PACKSTUDIO_PDF_CJK_FONT`` override), requiring zero extra dependencies
and avoiding third-party font redistribution in the repository.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTFont

# Silence benign fontTools.subset info/warning logs (e.g., unsubsetted 'meta' table)
# so sidecar stdio/stderr remains clean.
logging.getLogger("fontTools.subset").setLevel(logging.ERROR)
logging.getLogger("fontTools.ttLib").setLevel(logging.ERROR)

_DROP_TABLES = [
    "CBDT",
    "CBLC",
    "COLR",
    "CPAL",
    "DSIG",
    "GDEF",
    "GPOS",
    "GSUB",
    "VORG",
    "Zapf",
    "bsln",
    "fdsc",
    "feat",
    "just",
    "kern",
    "lcar",
    "meta",
    "mort",
    "morx",
    "opbd",
    "prop",
    "sbix",
    "trak",
    "vhea",
    "vmtx",
]

# Ordered candidate system TrueType CJK fonts (path, ttc_font_number)
_REGULAR_FONT_CANDIDATES: tuple[tuple[str, int], ...] = (
    # macOS built-in Simplified Chinese sans-serif TrueType (Heiti SC)
    ("/System/Library/Fonts/STHeiti Light.ttc", 1),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("/System/Library/Fonts/Supplemental/Songti.ttc", 0),
    # Linux common TrueType CJK fonts
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/arphic/uming.ttc", 0),
    ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", 0),
    # Windows common TrueType CJK fonts
    (f"{os.environ.get('WINDIR', 'C:/Windows')}/Fonts/msyh.ttc", 0),
    (f"{os.environ.get('WINDIR', 'C:/Windows')}/Fonts/simhei.ttf", 0),
    (f"{os.environ.get('WINDIR', 'C:/Windows')}/Fonts/simsun.ttc", 0),
    ("C:/Windows/Fonts/msyh.ttc", 0),
    ("C:/Windows/Fonts/simhei.ttf", 0),
    ("C:/Windows/Fonts/simsun.ttc", 0),
)

_BOLD_FONT_CANDIDATES: tuple[tuple[str, int], ...] = (
    # macOS built-in Simplified Chinese medium-weight TrueType (Heiti SC Medium)
    ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/STHeiti Light.ttc", 1),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    # Linux / Windows bold fallbacks
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 2),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc", 0),
    (f"{os.environ.get('WINDIR', 'C:/Windows')}/Fonts/msyhbd.ttc", 0),
    ("C:/Windows/Fonts/msyhbd.ttc", 0),
    *_REGULAR_FONT_CANDIDATES,
)


@dataclass(frozen=True)
class CjkFontSource:
    path: str
    font_number: int
    ps_name: str
    units_per_em: int
    bbox: tuple[int, int, int, int]
    ascent: int
    descent: int
    cap_height: int
    italic_angle: float
    stem_v: int


@dataclass
class _CachedFontMetrics:
    source: CjkFontSource
    cmap: dict[int, str]
    hmtx: dict[str, tuple[int, int]]


@dataclass(frozen=True)
class EmbeddedPdfFont:
    """Prepared TrueType font subset ready to serialize into PDF 1.4 objects."""

    source_ps_name: str
    subset_ps_name: str
    char_to_gid: dict[str, int]
    fallback_gid: int
    widths_array: str
    tounicode_cmap_bytes: bytes
    raw_ttf_length: int
    compressed_ttf_bytes: bytes
    bbox: tuple[int, int, int, int]
    ascent: int
    descent: int
    cap_height: int
    italic_angle: float
    stem_v: int

    def encode_text_hex(self, text: str) -> str:
        """Encode Unicode string into big-endian 16-bit GID hex string for PDF ``<...> Tj``."""
        parts: list[str] = []
        for ch in text:
            gid = self.char_to_gid.get(ch, self.fallback_gid)
            parts.append(f"{gid:04X}")
        return "".join(parts)


def _sanitize_ps_name(raw: str | None, fallback: str) -> str:
    if not raw:
        return fallback
    cleaned = "".join(ch for ch in raw if 33 <= ord(ch) <= 126 and ch not in "()<>[]{}/%")
    return cleaned or fallback


def _probe_ttf_face(path: str, font_number: int, is_bold: bool) -> _CachedFontMetrics | None:
    p = Path(path).expanduser()
    if not p.is_file():
        return None
    tt: TTFont | None = None
    try:
        kwargs = {"fontNumber": font_number} if p.suffix.lower() in (".ttc", ".otc") else {}
        tt = TTFont(str(p), lazy=True, **kwargs)
        # Must be TrueType (glyf outlines) for PDF /CIDFontType2 + /FontFile2 embedding
        if "glyf" not in tt:
            return None
        cmap = tt.getBestCmap() or {}
        # Must support Simplified Chinese characters
        if ord("中") not in cmap or ord("文") not in cmap:
            return None

        head = tt["head"]
        hhea = tt["hhea"]
        upm = int(head.unitsPerEm) or 1000
        scale = 1000.0 / float(upm)
        bbox = (
            int(round(head.xMin * scale)),
            int(round(head.yMin * scale)),
            int(round(head.xMax * scale)),
            int(round(head.yMax * scale)),
        )
        ascent = int(round(hhea.ascent * scale))
        descent = int(round(hhea.descent * scale))
        cap_height = ascent
        if "OS/2" in tt:
            os2 = tt["OS/2"]
            if getattr(os2, "sCapHeight", 0):
                cap_height = int(round(os2.sCapHeight * scale))
        italic_angle = float(getattr(tt["post"], "italicAngle", 0.0)) if "post" in tt else 0.0
        ps_name = _sanitize_ps_name(
            tt["name"].getDebugName(6) if "name" in tt else None,
            fallback="PackStudioCJK-Bold" if is_bold else "PackStudioCJK",
        )
        hmtx_dict = dict(tt["hmtx"].metrics)
        source = CjkFontSource(
            path=str(p.resolve()),
            font_number=font_number if p.suffix.lower() in (".ttc", ".otc") else 0,
            ps_name=ps_name,
            units_per_em=upm,
            bbox=bbox,
            ascent=ascent,
            descent=descent,
            cap_height=cap_height,
            italic_angle=italic_angle,
            stem_v=110 if is_bold else 80,
        )
        return _CachedFontMetrics(source=source, cmap=dict(cmap), hmtx=hmtx_dict)
    except Exception:
        return None
    finally:
        if tt is not None:
            try:
                tt.close()
            except Exception:
                pass


@lru_cache(maxsize=4)
def _resolve_cached_metrics(bold: bool, env_override: str) -> _CachedFontMetrics:
    candidates: list[tuple[str, int]] = []
    if env_override:
        # Try TTC index 1 then 0 (index 1 is Simplified Chinese in macOS STHeiti TTCs)
        candidates.append((env_override, 1))
        candidates.append((env_override, 0))
    candidates.extend(_BOLD_FONT_CANDIDATES if bold else _REGULAR_FONT_CANDIDATES)

    seen: set[tuple[str, int]] = set()
    for path, idx in candidates:
        key = (path, idx)
        if key in seen:
            continue
        seen.add(key)
        metrics = _probe_ttf_face(path, idx, is_bold=bold)
        if metrics is not None:
            return metrics

    raise RuntimeError(
        "未找到可嵌入 PDF 的 TrueType 中文字体（需包含 glyf 轮廓表）。"
        "可通过环境变量 PACKSTUDIO_PDF_CJK_FONT 指定本地 .ttf/.ttc 中文字体路径。"
    )


def get_cjk_font_metrics(bold: bool = False) -> _CachedFontMetrics:
    env_key = "PACKSTUDIO_PDF_CJK_FONT_BOLD" if bold else "PACKSTUDIO_PDF_CJK_FONT"
    override = os.environ.get(env_key, "").strip() or os.environ.get("PACKSTUDIO_PDF_CJK_FONT", "").strip()
    return _resolve_cached_metrics(bool(bold), override)


def measure_text_width_pt(text: str, font_size_pt: float, bold: bool = False) -> float:
    """Measure exact text advance width in PDF points using the embedded TrueType font's hmtx."""
    if not text:
        return 0.0
    metrics = get_cjk_font_metrics(bold=bold)
    cmap = metrics.cmap
    hmtx = metrics.hmtx
    upm = float(metrics.source.units_per_em)
    space_gname = cmap.get(ord(" "))
    default_adv = hmtx.get(space_gname, (int(upm * 0.5), 0))[0] if space_gname else int(upm * 0.5)

    total_units = 0
    for ch in text:
        gname = cmap.get(ord(ch))
        if gname is not None and gname in hmtx:
            total_units += hmtx[gname][0]
        else:
            total_units += default_adv
    return (float(total_units) / upm) * float(font_size_pt)


def _make_subset_tag(seed_bytes: bytes) -> str:
    """Generate a deterministic 6-uppercase-letter PDF font subset tag (e.g. 'ABCDEF')."""
    digest = hashlib.sha256(seed_bytes).digest()
    return "".join(chr(ord("A") + (digest[i] % 26)) for i in range(6))


def _unicode_to_utf16be_hex(cp: int) -> str:
    return chr(cp).encode("utf-16-be").hex().upper()


def _build_tounicode_cmap(gid_to_unicode: dict[int, int]) -> bytes:
    """Build a PDF 1.4 /ToUnicode CMap mapping 16-bit GIDs back to Unicode codepoints."""
    entries = sorted(gid_to_unicode.items(), key=lambda kv: kv[0])
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]

    # PDF CMap spec requires at most 100 entries per beginbfchar..endbfchar block.
    chunk_size = 100
    for start in range(0, len(entries), chunk_size):
        chunk = entries[start : start + chunk_size]
        lines.append(f"{len(chunk)} beginbfchar")
        for gid, cp in chunk:
            lines.append(f"<{gid:04X}> <{_unicode_to_utf16be_hex(cp)}>")
        lines.append("endbfchar")

    lines.extend(
        [
            "endcmap",
            "CMapName currentdict /CMap defineresource pop",
            "end",
            "end",
        ]
    )
    return ("\n".join(lines) + "\n").encode("ascii")


def build_embedded_cjk_subset(used_chars: Iterable[str], bold: bool = False) -> EmbeddedPdfFont:
    """Subset the resolved TrueType CJK font strictly to ``used_chars`` for PDF embedding."""
    metrics = get_cjk_font_metrics(bold=bold)
    src = metrics.source

    char_set = set(used_chars)
    char_set.add(" ")
    # Keep only codepoints supported by the font
    valid_unicodes = sorted(ord(ch) for ch in char_set if ord(ch) in metrics.cmap)
    if not valid_unicodes:
        valid_unicodes = [ord(" ")]

    kwargs = {"fontNumber": src.font_number} if src.path.lower().endswith((".ttc", ".otc")) else {}
    tt = TTFont(src.path, lazy=True, **kwargs)
    try:
        opts = Options()
        opts.retain_gids = False
        opts.layout_features = []
        opts.hinting = False
        opts.desubroutinize = True
        opts.notdef_glyph = True
        opts.notdef_outline = True
        opts.name_IDs = [0, 1, 2, 3, 4, 5, 6]
        opts.drop_tables = list(set(opts.drop_tables) | set(_DROP_TABLES))

        subsetter = Subsetter(options=opts)
        subsetter.populate(unicodes=valid_unicodes)
        subsetter.subset(tt)

        buf = io.BytesIO()
        tt.save(buf)
        raw_ttf = buf.getvalue()
    finally:
        tt.close()

    # Re-open compact subset from memory to extract final sequential GIDs and exact advance widths
    sub_tt = TTFont(io.BytesIO(raw_ttf))
    try:
        sub_cmap = sub_tt.getBestCmap() or {}
        glyph_order = sub_tt.getGlyphOrder()
        sub_hmtx = sub_tt["hmtx"].metrics
        upm = float(sub_tt["head"].unitsPerEm) or 1000.0
        scale = 1000.0 / upm

        char_to_gid: dict[str, int] = {}
        gid_to_unicode: dict[int, int] = {}
        for cp in valid_unicodes:
            gname = sub_cmap.get(cp)
            if gname is None:
                continue
            gid = sub_tt.getGlyphID(gname)
            char_to_gid[chr(cp)] = gid
            if gid not in gid_to_unicode:
                gid_to_unicode[gid] = cp

        fallback_gid = char_to_gid.get(" ", 0)

        widths = [
            int(round(sub_hmtx.get(gname, (int(upm), 0))[0] * scale))
            for gname in glyph_order
        ]
        widths_array = f"[ 0 [{' '.join(str(w) for w in widths)}] ]"
    finally:
        sub_tt.close()

    compressed_ttf = zlib.compress(raw_ttf, level=9)
    tag = _make_subset_tag(raw_ttf)
    subset_ps_name = f"{tag}+{src.ps_name}"
    tounicode_bytes = _build_tounicode_cmap(gid_to_unicode)

    return EmbeddedPdfFont(
        source_ps_name=src.ps_name,
        subset_ps_name=subset_ps_name,
        char_to_gid=char_to_gid,
        fallback_gid=fallback_gid,
        widths_array=widths_array,
        tounicode_cmap_bytes=tounicode_bytes,
        raw_ttf_length=len(raw_ttf),
        compressed_ttf_bytes=compressed_ttf,
        bbox=src.bbox,
        ascent=src.ascent,
        descent=src.descent,
        cap_height=src.cap_height,
        italic_angle=src.italic_angle,
        stem_v=src.stem_v,
    )


def build_pdf_font_objects(
    embedded: EmbeddedPdfFont,
    start_obj_id: int,
) -> tuple[int, list[bytes], int]:
    """Build the 5 PDF objects for one embedded Type0/CIDFontType2 font.

    Object layout starting at ``start_obj_id``:
    - ``+0``: Type0 Font dictionary (``/Encoding /Identity-H``, ``/ToUnicode``)
    - ``+1``: CIDFontType2 dictionary (``/CIDToGIDMap /Identity``, ``/W``)
    - ``+2``: FontDescriptor dictionary (``/FontFile2``)
    - ``+3``: FontFile2 compressed TrueType subset stream (``/Filter /FlateDecode``, ``/Length1``)
    - ``+4``: ToUnicode CMap stream (``/Filter /FlateDecode``)

    Returns ``(type0_obj_id, objects_bytes_list, next_free_obj_id)``.
    """
    type0_id = start_obj_id
    cid_id = start_obj_id + 1
    desc_id = start_obj_id + 2
    file2_id = start_obj_id + 3
    tounicode_id = start_obj_id + 4

    ps = embedded.subset_ps_name
    x0, y0, x1, y1 = embedded.bbox
    tounicode_comp = zlib.compress(embedded.tounicode_cmap_bytes, level=9)

    objs = [
        (
            f"{type0_id} 0 obj\n"
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{ps} "
            f"/Encoding /Identity-H /DescendantFonts [{cid_id} 0 R] "
            f"/ToUnicode {tounicode_id} 0 R >>\n"
            f"endobj\n"
        ).encode("ascii"),
        (
            f"{cid_id} 0 obj\n"
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{ps} "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/FontDescriptor {desc_id} 0 R "
            f"/DW 1000 /W {embedded.widths_array} "
            f"/CIDToGIDMap /Identity >>\n"
            f"endobj\n"
        ).encode("ascii"),
        (
            f"{desc_id} 0 obj\n"
            f"<< /Type /FontDescriptor /FontName /{ps} "
            f"/Flags 32 /FontBBox [{x0} {y0} {x1} {y1}] "
            f"/ItalicAngle {embedded.italic_angle:.1f} "
            f"/Ascent {embedded.ascent} /Descent {embedded.descent} "
            f"/CapHeight {embedded.cap_height} /StemV {embedded.stem_v} "
            f"/FontFile2 {file2_id} 0 R >>\n"
            f"endobj\n"
        ).encode("ascii"),
        (
            f"{file2_id} 0 obj\n"
            f"<< /Length {len(embedded.compressed_ttf_bytes)} "
            f"/Length1 {embedded.raw_ttf_length} /Filter /FlateDecode >>\n"
            f"stream\n"
        ).encode("ascii")
        + embedded.compressed_ttf_bytes
        + b"\nendstream\nendobj\n",
        (
            f"{tounicode_id} 0 obj\n"
            f"<< /Length {len(tounicode_comp)} /Filter /FlateDecode >>\n"
            f"stream\n"
        ).encode("ascii")
        + tounicode_comp
        + b"\nendstream\nendobj\n",
    ]
    return type0_id, objs, start_obj_id + 5


def extract_pdf_embedded_text(pdf_bytes: bytes) -> str:
    """Decode text drawn with embedded Type0 /ToUnicode fonts (mirrors pdftotext decoding).

    Parses ``/Font`` resources, decompresses each font's ``/ToUnicode`` CMap, and decodes
    every ``/F# ... Tf <HEX> Tj`` operator in the page ``/Contents`` stream back to Unicode.
    """
    import re

    # Index objects by object number
    obj_map: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+0\s+obj\b(.*?)endobj", pdf_bytes, flags=re.DOTALL):
        obj_map[int(m.group(1))] = m.group(2)

    def _extract_stream(obj_body: bytes) -> bytes:
        sm = re.search(rb"stream\r?\n(.*?)\r?\n?endstream", obj_body, flags=re.DOTALL)
        if not sm:
            return b""
        raw_stream = sm.group(1)
        if b"/FlateDecode" in obj_body:
            # Strip trailing newline if present before decompressing
            try:
                return zlib.decompress(raw_stream)
            except zlib.error:
                return zlib.decompress(raw_stream.rstrip(b"\r\n"))
        return raw_stream

    # Collect Page objects in /Pages /Kids order (supports both single-page and multi-page PDFs)
    page_bodies: list[bytes] = []
    kids_ids: list[int] = []
    for body in obj_map.values():
        if b"/Type /Pages" in body:
            km = re.search(rb"/Kids\s*\[(.*?)\]", body, flags=re.DOTALL)
            if km:
                kids_ids = [int(x) for x in re.findall(rb"(\d+)\s+0\s+R", km.group(1))]
                break
    if kids_ids:
        for pid in kids_ids:
            pbody = obj_map.get(pid, b"")
            if pbody and b"/Type /Page" in pbody and b"/Type /Pages" not in pbody:
                page_bodies.append(pbody)
    if not page_bodies:
        for oid in sorted(obj_map.keys()):
            body = obj_map[oid]
            if b"/Type /Page" in body and b"/Type /Pages" not in body:
                page_bodies.append(body)
    if not page_bodies:
        return ""

    out_lines: list[str] = []
    for page_body in page_bodies:
        # Parse /Font << /F1 5 0 R ... >>
        font_cmaps: dict[str, dict[int, str]] = {}
        font_dict_match = re.search(rb"/Font\s*<<(.*?)>>", page_body, flags=re.DOTALL)
        if font_dict_match:
            for fm in re.finditer(rb"/(F\d+)\s+(\d+)\s+0\s+R", font_dict_match.group(1)):
                fname = fm.group(1).decode("ascii")
                type0_id = int(fm.group(2))
                type0_body = obj_map.get(type0_id, b"")
                tu_match = re.search(rb"/ToUnicode\s+(\d+)\s+0\s+R", type0_body)
                if not tu_match:
                    continue
                cmap_bytes = _extract_stream(obj_map.get(int(tu_match.group(1)), b""))
                cmap_text = cmap_bytes.decode("ascii", errors="ignore")
                mapping: dict[int, str] = {}
                for bm in re.finditer(r"<([0-9A-Fa-f]{4})>\s+<([0-9A-Fa-f]+)>", cmap_text):
                    gid = int(bm.group(1), 16)
                    u_bytes = bytes.fromhex(bm.group(2))
                    mapping[gid] = u_bytes.decode("utf-16-be")
                font_cmaps[fname] = mapping

        # Extract page contents stream
        contents_match = re.search(rb"/Contents\s+(\d+)\s+0\s+R", page_body)
        if not contents_match:
            continue
        content_text = _extract_stream(obj_map.get(int(contents_match.group(1)), b"")).decode(
            "ascii", errors="ignore"
        )

        current_font = ""
        for token in re.finditer(r"/(F\d+)\s+[\d.]+\s+Tf|<([0-9A-Fa-f]+)>\s+Tj", content_text):
            if token.group(1):
                current_font = token.group(1)
            elif token.group(2):
                hex_str = token.group(2)
                cmap = font_cmaps.get(current_font, {})
                chars: list[str] = []
                for i in range(0, len(hex_str), 4):
                    gid = int(hex_str[i : i + 4], 16)
                    chars.append(cmap.get(gid, ""))
                out_lines.append("".join(chars))
    return "\n".join(out_lines)

