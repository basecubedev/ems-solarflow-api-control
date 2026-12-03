# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read a QR code back from the SVG ``tools/build_community_chat_qr.py`` draws, without a QR library.

Enough of ISO/IEC 18004 for a committed image: versions 1 to 6, every error
correction level, numeric, alphanumeric and byte segments (bytes read as UTF-8,
as a phone reads an address). Every module is checked: the finder, separator,
timing and alignment patterns and the dark module must be as the standard draws
them, both copies of the format information must be the same valid word, every
block's error correction codewords must be the Reed-Solomon remainder of its
data and the remainder bits must be zero, so a single wrong module fails the
read instead of being corrected or ignored.
"""

import re

FORMAT_XOR = 0x5412
LEVELS = {1: "L", 0: "M", 3: "Q", 2: "H"}
ECC_PER_BLOCK = {"L": (7, 10, 15, 20, 26, 18), "M": (10, 16, 26, 18, 24, 16), "Q": (13, 22, 18, 26, 18, 24), "H": (17, 28, 22, 16, 22, 28)}
BLOCKS = {"L": (1, 1, 1, 1, 1, 2), "M": (1, 1, 1, 2, 2, 4), "Q": (1, 1, 2, 2, 4, 4), "H": (1, 1, 2, 4, 4, 4)}
ALIGNMENT = {1: (), 2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34)}
ALPHANUMERIC = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


class QrReadError(ValueError):
    """The image is no QR code this reader can read without correcting it."""


def svg_modules(svg_text):
    """The modules of the drawn code (dark is True), its quiet zone cut away."""

    dark = set()
    for x, y, width in re.findall(r"M(\d+) (\d+)\.5h(\d+)", svg_text):
        dark.update((int(x) + offset, int(y)) for offset in range(int(width)))
    if not dark:
        raise QrReadError("no dark modules in the image")
    left = min(x for x, _ in dark)
    top = min(y for _, y in dark)
    size = max(x for x, _ in dark) - left + 1
    return [[(left + x, top + y) in dark for x in range(size)] for y in range(size)]


def _format_word(data):
    remainder = data
    for _ in range(10):
        remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
    return ((data << 10) | remainder) ^ FORMAT_XOR


def _format(modules):
    size = len(modules)
    first = [(8, i) for i in range(6)] + [(8, 7), (8, 8), (7, 8)] + [(14 - i, 8) for i in range(9, 15)]
    second = [(size - 1 - i, 8) for i in range(8)] + [(8, size - 15 + i) for i in range(8, 15)]
    word = sum(modules[y][x] << bit for bit, (x, y) in enumerate(first))
    if word != sum(modules[y][x] << bit for bit, (x, y) in enumerate(second)):
        raise QrReadError("the two copies of the format information differ")
    for data in range(32):
        if _format_word(data) == word:
            return LEVELS[data >> 3], data & 7
    raise QrReadError("the format information is no valid word")


def _alignment_centres(version):
    centres = ALIGNMENT[version]
    corners = {(centres[0], centres[0]), (centres[0], centres[-1]), (centres[-1], centres[0])} if centres else set()
    return [(cx, cy) for cx in centres for cy in centres if (cx, cy) not in corners]


def _check_patterns(modules, version):
    size = len(modules)
    expected = {}
    for index in range(8, size - 8):
        expected[(index, 6)] = expected[(6, index)] = index % 2 == 0
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    expected[(x, y)] = max(abs(dx), abs(dy)) not in (2, 4)
    for cx, cy in _alignment_centres(version):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                expected[(cx + dx, cy + dy)] = max(abs(dx), abs(dy)) != 1
    expected[(8, size - 8)] = True
    wrong = sorted((x, y) for (x, y), dark in expected.items() if modules[y][x] != dark)
    if wrong:
        raise QrReadError(f"the function patterns differ at {wrong[:4]}")


def _function_modules(size, version):
    def is_function(x, y):
        if (x < 9 and y < 9) or (x >= size - 8 and y < 9) or (x < 9 and y >= size - 8):
            return True
        if x == 6 or y == 6:
            return True
        return any(abs(x - cx) <= 2 and abs(y - cy) <= 2 for cx, cy in centres)

    centres = _alignment_centres(version)

    return is_function


def _raw_codewords(version):
    modules = (16 * version + 128) * version + 64
    if version >= 2:
        modules -= 25
    return modules // 8


def _gf_multiply(x, y):
    product = 0
    for bit in reversed(range(8)):
        product = (product << 1) ^ ((product >> 7) * 0x11D)
        product ^= ((y >> bit) & 1) * x
    return product


def _rs_remainder(data, degree):
    divisor = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for index in range(degree):
            divisor[index] = _gf_multiply(divisor[index], root)
            if index + 1 < degree:
                divisor[index] ^= divisor[index + 1]
        root = _gf_multiply(root, 0x02)
    remainder = [0] * degree
    for byte in data:
        factor = byte ^ remainder.pop(0)
        remainder.append(0)
        for index, coefficient in enumerate(divisor):
            remainder[index] ^= _gf_multiply(coefficient, factor)
    return remainder


def _codewords(modules, version, mask):
    size = len(modules)
    is_function = _function_modules(size, version)
    bits = []
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vertical in range(size):
            for offset in range(2):
                x = right - offset
                upward = ((right + 1) & 2) == 0
                y = size - 1 - vertical if upward else vertical
                if not is_function(x, y):
                    bits.append(modules[y][x] ^ MASKS[mask](x, y))
        right -= 2
    count = _raw_codewords(version)
    if any(bits[count * 8 :]):
        raise QrReadError("a remainder bit is set")
    return [int("".join("1" if bit else "0" for bit in bits[index * 8 : index * 8 + 8]), 2) for index in range(count)]


def _data_codewords(codewords, version, level):
    blocks = BLOCKS[level][version - 1]
    ecc = ECC_PER_BLOCK[level][version - 1]
    short_count = blocks - len(codewords) % blocks
    short_length = len(codewords) // blocks
    split = [[] for _ in range(blocks)]
    stream = iter(codewords)
    for index in range(short_length + 1):
        for block in range(blocks):
            if index != short_length - ecc or block >= short_count:
                split[block].append(next(stream))
    data = []
    for block in split:
        payload, correction = block[: len(block) - ecc], block[len(block) - ecc :]
        if _rs_remainder(payload, ecc) != correction:
            raise QrReadError("a block's error correction does not match its data")
        data.extend(payload)
    return data


def _segments(data):
    bits = "".join(f"{byte:08b}" for byte in data)
    position = 0

    def take(count):
        nonlocal position
        if position + count > len(bits):
            raise QrReadError("a segment runs past the data")
        value = int(bits[position : position + count], 2)
        position += count
        return value

    text = []
    while len(bits) - position >= 4:
        mode = take(4)
        if mode == 0:
            break
        if mode == 0b0100:
            try:
                text.append(bytes(take(8) for _ in range(take(8))).decode("utf-8"))
            except UnicodeDecodeError as error:
                raise QrReadError("a byte segment is no UTF-8") from error
        elif mode == 0b0010:
            length = take(9)
            values = [take(11) for _ in range(length // 2)] + ([take(6)] if length % 2 else [])
            if any(value >= 45 * 45 for value in values[: length // 2]) or (length % 2 and values[-1] >= 45):
                raise QrReadError("an alphanumeric segment holds no alphanumeric text")
            chunk = "".join(ALPHANUMERIC[pair // 45] + ALPHANUMERIC[pair % 45] for pair in values[: length // 2])
            text.append(chunk + (ALPHANUMERIC[values[-1]] if length % 2 else ""))
        elif mode == 0b0001:
            length = take(10)
            rest = length % 3
            groups = [(take(10), 3) for _ in range(length // 3)] + ([(take(7 if rest == 2 else 4), rest)] if rest else [])
            if any(value >= 10**width for value, width in groups):
                raise QrReadError("a numeric segment holds no digits")
            text.append("".join(f"{value:0{width}d}" for value, width in groups))
        else:
            raise QrReadError(f"segment mode {mode:04b} is not read here")
    return "".join(text)


def read(modules):
    """The text a QR code holds and its error correction level."""

    size = len(modules)
    version = (size - 17) // 4
    if size != 17 + 4 * version or not 1 <= version <= 6 or any(len(row) != size for row in modules):
        raise QrReadError(f"a {size} module wide code is no QR code of version 1 to 6")
    _check_patterns(modules, version)
    level, mask = _format(modules)
    data = _data_codewords(_codewords(modules, version, mask), version, level)
    return _segments(data), level
