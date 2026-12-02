"""
Маленький генератор QR-кодов на чистом Python (без сторонних библиотек).
Режим: байты (UTF-8), уровень коррекции ошибок M, версии 1-10 (до ~210 символов).

Использование:
    from miniqr import qr_svg
    svg = qr_svg("https://example.com")   # строка с готовым <svg>...</svg>
"""

# (байты коррекции на блок, [(число блоков, байт данных в блоке), ...]) для уровня M
EC_M = {
    1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]),
    5: (24, [(2, 43)]), 6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]),
    9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)]),
}
ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
         7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}


def _gf_mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return r


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(len(result)):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < len(result):
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 2)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _data_capacity(version):
    return sum(n * d for n, d in EC_M[version][1])


def _make_codewords(data_bytes, version):
    bits = []
    bits += [0, 1, 0, 0]                                   # режим: байты
    count_bits = 8 if version < 10 else 16
    bits += [(len(data_bytes) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for b in data_bytes:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    cap_bits = _data_capacity(version) * 8
    bits += [0] * min(4, cap_bits - len(bits))             # терминатор
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = [0xEC, 0x11]
    while len(words) < _data_capacity(version):
        words.append(pad[len(words) % 2])
    # разбиваем на блоки, считаем коррекцию, перемешиваем
    ec_len, groups = EC_M[version]
    blocks, pos = [], 0
    for n, d in groups:
        for _ in range(n):
            blocks.append(words[pos:pos + d])
            pos += d
    divisor = _rs_divisor(ec_len)
    ecs = [_rs_remainder(b, divisor) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        for b in blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(ec_len):
        for e in ecs:
            out.append(e[i])
    return out


class _Matrix:
    def __init__(self, version):
        self.v = version
        self.size = 17 + 4 * version
        self.m = [[False] * self.size for _ in range(self.size)]
        self.fn = [[False] * self.size for _ in range(self.size)]
        self._draw_function_patterns()

    def _set(self, x, y, dark):
        self.m[y][x] = dark
        self.fn[y][x] = True

    def _draw_function_patterns(self):
        n = self.size
        for i in range(n):
            self._set(6, i, i % 2 == 0)
            self._set(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < n and 0 <= y < n:
                        self._set(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        pos = ALIGN[self.v]
        for i, cx in enumerate(pos):
            for j, cy in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self._set(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
        self._draw_format(0)  # резервируем область под формат
        if self.v >= 7:
            rem = self.v
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.v << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = n - 11 + i % 3, i // 3
                self._set(a, b, bit)
                self._set(b, a, bit)

    def _draw_format(self, mask):
        n = self.size
        data = 0 << 3 | mask  # уровень M = 00
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (data << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 == 1
        for i in range(0, 6):
            self._set(8, i, bit(i))
        self._set(8, 7, bit(6))
        self._set(8, 8, bit(7))
        self._set(7, 8, bit(8))
        for i in range(9, 15):
            self._set(14 - i, 8, bit(i))
        for i in range(0, 8):
            self._set(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self._set(8, n - 15 + i, bit(i))
        self._set(8, n - 8, True)

    def place_data(self, codewords):
        n, i = self.size, 0
        total = len(codewords) * 8
        for right in range(n - 1, 0, -2):
            if right == 6:
                right = 5
            for vert in range(n):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = n - 1 - vert if upward else vert
                    if not self.fn[y][x] and i < total:
                        self.m[y][x] = (codewords[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1

    def apply_mask(self, mask):
        conds = [
            lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0,
            lambda x, y: (x + y) % 3 == 0, lambda x, y: (x // 3 + y // 2) % 2 == 0,
            lambda x, y: x * y % 2 + x * y % 3 == 0, lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
        ]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fn[y][x] and conds[mask](x, y):
                    self.m[y][x] = not self.m[y][x]

    def penalty(self):
        n, m, score = self.size, self.m, 0
        rows = m
        cols = [[m[y][x] for y in range(n)] for x in range(n)]
        for lines in (rows, cols):
            for line in lines:
                run = 1
                for i in range(1, n):
                    if line[i] == line[i - 1]:
                        run += 1
                    else:
                        if run >= 5:
                            score += 3 + run - 5
                        run = 1
                if run >= 5:
                    score += 3 + run - 5
                s = "".join("1" if c else "0" for c in line)
                score += 40 * (s.count("10111010000") + s.count("00001011101"))
        for y in range(n - 1):
            for x in range(n - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3
        dark = sum(c for row in m for c in row)
        score += (abs(dark * 20 - n * n * 10) + n * n - 1) // (n * n) * 10 - 10 if dark * 2 != n * n else 0
        return score


def make_matrix(text):
    """Вернуть QR как список строк из True/False (True = тёмный модуль)."""
    data = text.encode("utf-8")
    version = next((v for v in range(1, 11)
                    if len(data) <= _data_capacity(v) - (2 if v < 10 else 3)), None)
    if version is None:
        raise ValueError("Текст слишком длинный для встроенного QR-генератора")
    codewords = _make_codewords(data, version)
    best = None
    for mask in range(8):
        mx = _Matrix(version)
        mx.place_data(codewords)
        mx.apply_mask(mask)
        mx._draw_format(mask)
        p = mx.penalty()
        if best is None or p < best[0]:
            best = (p, mx)
    return best[1].m


def qr_svg(text, scale=8, border=4, dark="#111", light="#fff"):
    """QR-код в виде строки SVG."""
    m = make_matrix(text)
    n = len(m)
    size = (n + 2 * border) * scale
    rects = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                rects.append(f'<rect x="{(start + border) * scale}" y="{(y + border) * scale}" '
                             f'width="{(x - start) * scale}" height="{scale}"/>')
            else:
                x += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
            f'shape-rendering="crispEdges"><rect width="{size}" height="{size}" fill="{light}"/>'
            f'<g fill="{dark}">{"".join(rects)}</g></svg>')
