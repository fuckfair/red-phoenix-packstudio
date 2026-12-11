"""Pure-Python ISO/IEC 18004 QR Code encoder (Byte mode, ECC Level M, Versions 1–6).

Zero external dependencies; generates a boolean module matrix (True = dark, False = light)
for crisp vector rendering on PackStudio job sheet PDFs.
"""

from __future__ import annotations

from dataclasses import dataclass

# GF(256) arithmetic with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256


def _init_gf() -> None:
    x = 1
    for i in range(255):
        _GF_EXP[i] = x
        _GF_LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        _GF_EXP[i] = _GF_EXP[i - 255]


_init_gf()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        factor = [1, _GF_EXP[i]]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= _gf_mul(coeff, factor[0])
            nxt[j + 1] ^= _gf_mul(coeff, factor[1])
        poly = nxt
    return poly


def _rs_compute_remainder(data: list[int], ec_count: int) -> list[int]:
    gen = _rs_generator_poly(ec_count)
    rem = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data) :]


@dataclass(frozen=True)
class _QrVersionSpec:
    version: int
    size: int
    total_data_cw: int
    ec_per_block: int
    num_blocks: int
    align_centers: tuple[int, ...]


# ISO/IEC 18004 Table 9 — ECC Level M, Versions 1..6 (all have uniform block sizes)
_QR_SPECS_M: tuple[_QrVersionSpec, ...] = (
    _QrVersionSpec(1, 21, 16, 10, 1, ()),
    _QrVersionSpec(2, 25, 28, 16, 1, (6, 18)),
    _QrVersionSpec(3, 29, 44, 26, 1, (6, 22)),
    _QrVersionSpec(4, 33, 64, 18, 2, (6, 26)),
    _QrVersionSpec(5, 37, 86, 24, 2, (6, 30)),
    _QrVersionSpec(6, 41, 108, 16, 4, (6, 34)),
)


def _select_spec(payload_len: int) -> _QrVersionSpec:
    for spec in _QR_SPECS_M:
        # Byte mode header = 4 bits mode (0100) + 8 bits char count (Versions 1..9)
        max_bytes = (spec.total_data_cw * 8 - 12) // 8
        if payload_len <= max_bytes:
            return spec
    raise ValueError(
        f"QR payload too long ({payload_len} bytes); maximum supported is 106 UTF-8 bytes."
    )


def _encode_data_codewords(payload: bytes, spec: _QrVersionSpec) -> list[int]:
    bits: list[int] = []

    def append_bits(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Mode indicator: Byte mode = 0100
    append_bits(0b0100, 4)
    # Character count indicator (8 bits for versions 1..9)
    append_bits(len(payload), 8)
    for b in payload:
        append_bits(b, 8)

    capacity_bits = spec.total_data_cw * 8
    # Terminator (up to 4 zero bits)
    term_len = min(4, capacity_bits - len(bits))
    append_bits(0, term_len)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for bit in bits[i : i + 8]:
            val = (val << 1) | bit
        codewords.append(val)

    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < spec.total_data_cw:
        codewords.append(pad_bytes[pad_idx])
        pad_idx ^= 1
    return codewords


def _build_interleaved_bits(data_cw: list[int], spec: _QrVersionSpec) -> list[int]:
    block_data_len = spec.total_data_cw // spec.num_blocks
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    for b_idx in range(spec.num_blocks):
        chunk = data_cw[b_idx * block_data_len : (b_idx + 1) * block_data_len]
        data_blocks.append(chunk)
        ec_blocks.append(_rs_compute_remainder(chunk, spec.ec_per_block))

    interleaved: list[int] = []
    for i in range(block_data_len):
        for blk in data_blocks:
            interleaved.append(blk[i])
    for i in range(spec.ec_per_block):
        for blk in ec_blocks:
            interleaved.append(blk[i])

    out_bits: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            out_bits.append((cw >> shift) & 1)
    return out_bits


def _compute_format_bits_level_m(mask_id: int) -> int:
    # ECC Level M indicator = 00
    data = (0b00 << 3) | (mask_id & 0b111)
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _mask_condition(mask_id: int, r: int, c: int) -> bool:
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _build_function_grid(spec: _QrVersionSpec) -> tuple[list[list[bool]], list[list[bool]]]:
    """Return ``(modules, is_function)`` grids with finder, separator, timing, alignment, format reserve."""
    n = spec.size
    modules = [[False] * n for _ in range(n)]
    is_func = [[False] * n for _ in range(n)]

    def set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < n and 0 <= c < n:
            modules[r][c] = dark
            is_func[r][c] = True

    # Finder patterns + 1-module white separator
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < n and 0 <= c < n):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    dist = max(abs(dr - 3), abs(dc - 3))
                    dark = dist != 2
                else:
                    dark = False
                set_func(r, c, dark)

    # Timing patterns (row 6 and col 6)
    for i in range(8, n - 8):
        dark = (i % 2) == 0
        if not is_func[6][i]:
            set_func(6, i, dark)
        if not is_func[i][6]:
            set_func(i, 6, dark)

    # Alignment patterns (skip corners overlapping finder patterns)
    for cr in spec.align_centers:
        for cc in spec.align_centers:
            if is_func[cr][cc]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dist = max(abs(dr), abs(dc))
                    set_func(cr + dr, cc + dc, dist != 1)

    # Reserve format info strips & fixed dark module
    for i in range(9):
        if i != 6:
            set_func(8, i, False)
            set_func(i, 8, False)
    for i in range(8):
        set_func(8, n - 1 - i, False)
        set_func(n - 1 - i, 8, False)
    set_func(n - 8, 8, True)  # Fixed dark module at (4*version + 9, 8)

    return modules, is_func


def _write_format_info(modules: list[list[bool]], n: int, mask_id: int) -> None:
    fmt = _compute_format_bits_level_m(mask_id)
    # Bit 14 is MSB, Bit 0 is LSB.
    # Copy 1: around top-left finder
    tl_coords = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for idx, (r, c) in enumerate(tl_coords):
        modules[r][c] = bool((fmt >> (14 - idx)) & 1)

    # Copy 2: bottom-left (bits 14..8) + top-right (bits 7..0)
    bl_tr_coords = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    for idx, (r, c) in enumerate(bl_tr_coords):
        modules[r][c] = bool((fmt >> (14 - idx)) & 1)


def _penalty_score(modules: list[list[bool]]) -> int:
    n = len(modules)
    score = 0

    # Rule 1: adjacent modules in row/col of same color
    for r in range(n):
        run_color = modules[r][0]
        run_len = 1
        for c in range(1, n):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(n):
        run_color = modules[0][c]
        run_len = 1
        for r in range(1, n):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 blocks of same color
    for r in range(n - 1):
        for c in range(n - 1):
            v = modules[r][c]
            if v == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3

    # Rule 4: dark/light balance
    dark_count = sum(1 for row in modules for v in row if v)
    ratio = (dark_count * 100) / (n * n)
    score += int(abs(ratio - 50) // 5) * 10
    return score


def generate_qr_matrix(text: str) -> list[list[bool]]:
    """Encode ``text`` into a standards-compliant ISO/IEC 18004 QR boolean matrix.

    Returns an ``N x N`` list of booleans (``True`` = black module, ``False`` = white module)
    without quiet zone (callers should render >= 2–4 modules of white quiet zone around it).
    """
    payload = str(text).encode("utf-8")
    if not payload:
        raise ValueError("QR code content must not be empty.")

    spec = _select_spec(payload_len=len(payload))
    data_cw = _encode_data_codewords(payload, spec)
    bits = _build_interleaved_bits(data_cw, spec)

    base_modules, is_func = _build_function_grid(spec)
    n = spec.size

    # Place data bits in standard 2-column upward/downward zigzag
    bit_idx = 0
    upward = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        row_iter = range(n - 1, -1, -1) if upward else range(n)
        for r in row_iter:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    bit = bits[bit_idx] if bit_idx < len(bits) else 0
                    base_modules[r][c] = bool(bit)
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Evaluate masks 0..7 and pick lowest penalty
    best_modules: list[list[bool]] | None = None
    best_score: int | None = None
    for mask_id in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(n):
            for c in range(n):
                if not is_func[r][c] and _mask_condition(mask_id, r, c):
                    cand[r][c] = not cand[r][c]
        _write_format_info(cand, n, mask_id)
        sc = _penalty_score(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_modules = cand

    assert best_modules is not None
    return best_modules
