"""Minimal, zero-dependency ISO/IEC 18004 QR Code (Byte mode, ECC Level L) SVG generator.

Supports Versions 1 through 10 (up to 271 UTF-8 bytes), enough for Tailscale
MagicDNS HTTPS pairing URLs (`https://airdeck-mac.<tailnet>.ts.net/pair?token=...`).
"""

from __future__ import annotations

# (version, total_codewords, ec_per_block, group1_blocks, group1_data, group2_blocks, group2_data, align_coords)
_VERSIONS: tuple[tuple[int, int, int, int, int, int, int, tuple[int, ...]], ...] = (
    (1, 26, 7, 1, 19, 0, 0, ()),
    (2, 44, 10, 1, 34, 0, 0, (6, 18)),
    (3, 70, 15, 1, 55, 0, 0, (6, 22)),
    (4, 100, 20, 1, 80, 0, 0, (6, 26)),
    (5, 134, 26, 1, 108, 0, 0, (6, 30)),
    (6, 172, 18, 2, 68, 0, 0, (6, 34)),
    (7, 196, 20, 2, 78, 0, 0, (6, 22, 38)),
    (8, 242, 24, 2, 97, 0, 0, (6, 24, 42)),
    (9, 292, 30, 2, 116, 0, 0, (6, 26, 46)),
    (10, 346, 18, 2, 68, 2, 69, (6, 28, 50)),
)

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11d.
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coef in enumerate(poly):
            next_poly[j] ^= coef
            next_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data) :]


def _format_bits(mask: int) -> int:
    # Level L = 0b01; 5-bit format data = (01 << 3) | mask.
    data = (0b01 << 3) | (mask & 0b111)
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    for i in range(17, 11, -1):
        if rem & (1 << i):
            rem ^= 0x1F25 << (i - 12)
    return (version << 12) | rem


def encode_matrix(text: str) -> list[list[bool]]:
    """Encode `text` into a QR code boolean matrix (True = dark module)."""
    raw = text.encode("utf-8")
    spec = None
    for row in _VERSIONS:
        ver, _, _, g1, d1, g2, d2, _ = row
        cap = g1 * d1 + g2 * d2
        cc_bits = 8 if ver <= 9 else 16
        needed_bits = 4 + cc_bits + len(raw) * 8
        if (needed_bits + 7) // 8 <= cap:
            spec = row
            break
    if spec is None:
        raise ValueError(f"QR payload too long ({len(raw)} bytes > 271 bytes)")

    ver, _, ec_len, g1, d1, g2, d2, align = spec
    data_cap = g1 * d1 + g2 * d2
    cc_bits = 8 if ver <= 9 else 16

    bits: list[int] = []

    def push(val: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(raw), cc_bits)
    for b in raw:
        push(b, 8)
    term = min(4, data_cap * 8 - len(bits))
    push(0, term)
    while len(bits) % 8:
        bits.append(0)
    codewords = [
        sum(bits[i + k] << (7 - k) for k in range(8)) for i in range(0, len(bits), 8)
    ]
    pad = (0xEC, 0x11)
    idx = 0
    while len(codewords) < data_cap:
        codewords.append(pad[idx & 1])
        idx += 1

    # Split into RS blocks & interleave.
    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    pos = 0
    for count, size in ((g1, d1), (g2, d2)):
        for _ in range(count):
            blk = codewords[pos : pos + size]
            pos += size
            blocks_data.append(blk)
            blocks_ec.append(_rs_remainder(blk, ec_len))

    interleaved: list[int] = []
    max_d = max(len(b) for b in blocks_data)
    for i in range(max_d):
        for blk in blocks_data:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for ec in blocks_ec:
            interleaved.append(ec[i])

    stream_bits: list[int] = []
    for cw in interleaved:
        for shift in range(7, -1, -1):
            stream_bits.append((cw >> shift) & 1)

    n = ver * 4 + 17
    modules: list[list[bool]] = [[False] * n for _ in range(n)]
    reserved: list[list[bool]] = [[False] * n for _ in range(n)]

    def set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < n and 0 <= c < n:
            modules[r][c] = dark
            reserved[r][c] = True

    # Finder patterns + separators
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < n and 0 <= c < n:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = in_outer and (
                        dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    set_func(r, c, dark)

    # Timing patterns
    for i in range(8, n - 8):
        set_func(6, i, i % 2 == 0)
        set_func(i, 6, i % 2 == 0)

    # Alignment patterns
    for r0 in align:
        for c0 in align:
            if reserved[r0][c0]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    set_func(r0 + dr, c0 + dc, dark)

    # Dark module + reserve format info areas
    set_func(n - 8, 8, True)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][n - 1 - i] = True
        reserved[n - 1 - i][8] = True

    # Version information for v >= 7
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            r = i // 3
            c = n - 11 + (i % 3)
            set_func(r, c, dark)
            set_func(c, r, dark)

    # Place data bits in zigzag columns
    bit_i = 0
    up = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if up else range(n)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[row][c]:
                    val = bool(stream_bits[bit_i]) if bit_i < len(stream_bits) else False
                    modules[row][c] = val
                    bit_i += 1
        up = not up
        col -= 2

    # Apply mask 0 ((r + c) % 2 == 0) and write format bits (compact, reliable for pairing URLs)
    mask_id = 0
    for r in range(n):
        for c in range(n):
            if not reserved[r][c] and (r + c) % 2 == 0:
                modules[r][c] = not modules[r][c]

    fbits = _format_bits(mask_id)
    fmt_coords_1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    fmt_coords_2 = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    for i in range(15):
        dark = bool((fbits >> (14 - i)) & 1)
        r1, c1 = fmt_coords_1[i]
        r2, c2 = fmt_coords_2[i]
        modules[r1][c1] = dark
        modules[r2][c2] = dark

    return modules


def render_svg(text: str, *, border: int = 4, dark: str = "#0b0e14", light: str = "#ffffff") -> str:
    """Render `text` as a crisp standalone SVG QR code."""
    mat = encode_matrix(text)
    n = len(mat)
    size = n + border * 2
    rects = []
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                rects.append(f"M{c + border},{r + border}h1v1h-1z")
    path_data = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="{light}"/>'
        f'<path d="{path_data}" fill="{dark}"/>'
        f"</svg>"
    )
