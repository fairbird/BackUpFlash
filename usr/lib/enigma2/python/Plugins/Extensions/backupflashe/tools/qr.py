# -*- coding: utf-8 -*-
# Small QR Code generator for BackupFlash Web UI.
# Uses only the Python standard library; QR Version 4, error correction L.

import struct
import zlib


def _append_bits(bits, value, count):
    for shift in range(count - 1, -1, -1):
        bits.append((value >> shift) & 1)


def _gf_multiply(x, y):
    result = 0
    while y:
        if y & 1:
            result ^= x
        y >>= 1
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return result


def _reed_solomon_remainder(data, degree):
    divisor = [0] * degree
    divisor[-1] = 1
    root = 1
    for _ in range(degree):
        for j in range(degree):
            divisor[j] = _gf_multiply(divisor[j], root)
            if j + 1 < degree:
                divisor[j] ^= divisor[j + 1]
        root = _gf_multiply(root, 2)

    result = [0] * degree
    for value in data:
        factor = value ^ result[0]
        result = result[1:] + [0]
        for j in range(degree):
            result[j] ^= _gf_multiply(divisor[j], factor)
    return result


def _format_bits(mask):
    data = (1 << 3) | mask       # Error correction level L = 01
    remainder = data << 10
    while remainder.bit_length() > 10:
        remainder ^= 0x537 << (remainder.bit_length() - 11)
    return ((data << 10) | remainder) ^ 0x5412


def _set_module(matrix, x, y, value):
    matrix[y][x] = bool(value)


def _draw_finder(matrix, center_x, center_y):
    size = len(matrix)
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            x = center_x + dx
            y = center_y + dy
            if 0 <= x < size and 0 <= y < size:
                distance = max(abs(dx), abs(dy))
                _set_module(matrix, x, y, distance not in (2, 4))


def _draw_alignment(matrix, center_x, center_y):
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            distance = max(abs(dx), abs(dy))
            _set_module(matrix, center_x + dx, center_y + dy, distance != 1)


def _draw_format(matrix, mask):
    size = len(matrix)
    bits = _format_bits(mask)
    for i in range(6):
        _set_module(matrix, 8, i, (bits >> i) & 1)
    _set_module(matrix, 8, 7, (bits >> 6) & 1)
    _set_module(matrix, 8, 8, (bits >> 7) & 1)
    _set_module(matrix, 7, 8, (bits >> 8) & 1)
    for i in range(9, 15):
        _set_module(matrix, 14 - i, 8, (bits >> i) & 1)

    for i in range(8):
        _set_module(matrix, size - 1 - i, 8, (bits >> i) & 1)
    for i in range(8, 15):
        _set_module(matrix, 8, size - 15 + i, (bits >> i) & 1)
    _set_module(matrix, 8, size - 8, True)


def _make_codewords(text):
    payload = text.encode('utf-8')
    if len(payload) > 78:
        raise ValueError('URL is too long for this QR generator')

    bits = []
    _append_bits(bits, 4, 4)             # Byte mode
    _append_bits(bits, len(payload), 8)  # Version 1-9 byte count
    for value in bytearray(payload):
        _append_bits(bits, value, 8)

    capacity = 80 * 8                  # Version 4-L has 80 data codewords
    bits.extend([0] * min(4, capacity - len(bits)))
    while len(bits) % 8:
        bits.append(0)

    data = []
    for start in range(0, len(bits), 8):
        value = 0
        for bit in bits[start:start + 8]:
            value = (value << 1) | bit
        data.append(value)

    pad = (0xEC, 0x11)
    index = 0
    while len(data) < 80:
        data.append(pad[index % 2])
        index += 1

    return data + _reed_solomon_remainder(data, 20)


def _make_matrix(text):
    version = 4
    size = version * 4 + 17
    matrix = [[None for _ in range(size)] for _ in range(size)]

    _draw_finder(matrix, 3, 3)
    _draw_finder(matrix, size - 4, 3)
    _draw_finder(matrix, 3, size - 4)
    _draw_alignment(matrix, 26, 26)

    for i in range(8, size - 8):
        if matrix[6][i] is None:
            _set_module(matrix, i, 6, i % 2 == 0)
        if matrix[i][6] is None:
            _set_module(matrix, 6, i, i % 2 == 0)

    mask = 0
    _draw_format(matrix, mask)

    codewords = _make_codewords(text)
    bits = []
    for value in codewords:
        _append_bits(bits, value, 8)

    bit_index = 0
    right = size - 1
    while right >= 1:
        if right == 6:
            right -= 1
        for vertical in range(size):
            y = size - 1 - vertical if ((right + 1) & 2) == 0 else vertical
            for offset in range(2):
                x = right - offset
                if matrix[y][x] is None:
                    bit = bits[bit_index] if bit_index < len(bits) else 0
                    bit_index += 1
                    if (x + y) % 2 == 0:  # Mask pattern 0
                        bit ^= 1
                    _set_module(matrix, x, y, bit)
        right -= 2

    return matrix


def _png_chunk(kind, data):
    return (struct.pack('>I', len(data)) + kind + data +
            struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF))


def makeQR(text, filename, scale=4, border=4):
    """Write a QR PNG using only Python's standard library."""
    matrix = _make_matrix(text)
    size = len(matrix)
    full_size = (size + border * 2) * scale
    rows = []

    for y in range(-border, size + border):
        row = []
        for x in range(-border, size + border):
            black = 0 <= x < size and 0 <= y < size and matrix[y][x]
            row.extend([0 if black else 255] * scale)
        packed = struct.pack('B' * full_size, *row)
        for _ in range(scale):
            rows.append(b'\x00' + packed)

    raw = b''.join(rows)
    header = struct.pack('>IIBBBBB', full_size, full_size, 8, 0, 0, 0, 0)
    png = (b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', header) +
           _png_chunk(b'IDAT', zlib.compress(raw, 9)) +
           _png_chunk(b'IEND', b''))
    with open(filename, 'wb') as output:
        output.write(png)
    return filename
