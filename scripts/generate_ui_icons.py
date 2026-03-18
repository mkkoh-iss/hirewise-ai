#!/usr/bin/env python3
"""Generate favicon and install icon assets from a shared vector-free raster design.

This keeps the icon assets reproducible without introducing an image-library dependency.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = ROOT / "services" / "orchestrator" / "static"


def _pack_png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def _gradient_color(x: int, y: int, size: int) -> tuple[int, int, int]:
    start = (15, 118, 110)
    end = (29, 78, 216)
    ratio = ((x + y) / max(1, (size - 1) * 2))
    return tuple(
        int(round(start[idx] + (end[idx] - start[idx]) * ratio))
        for idx in range(3)
    )


def _in_rounded_rect(x: int, y: int, size: int, radius: float) -> bool:
    dx = 0.0
    if x < radius:
        dx = radius - x
    elif x > size - 1 - radius:
        dx = x - (size - 1 - radius)

    dy = 0.0
    if y < radius:
        dy = radius - y
    elif y > size - 1 - radius:
        dy = y - (size - 1 - radius)

    return dx * dx + dy * dy <= radius * radius


def _render_icon_rgba(size: int) -> bytes:
    radius = size * 0.26
    pad = max(1, int(round(size * 0.22)))
    bar = max(1, int(round(size * 0.12)))
    bridge_height = max(1, int(round(size * 0.12)))
    bridge_top = (size - bridge_height) // 2
    bridge_bottom = bridge_top + bridge_height

    left_x0 = pad
    left_x1 = min(size, left_x0 + bar)
    right_x1 = size - pad
    right_x0 = max(0, right_x1 - bar)

    cross_x0 = left_x1
    cross_x1 = right_x0
    fill = (255, 248, 234, 255)

    rows = bytearray()
    for y in range(size):
        rows.append(0)
        for x in range(size):
            if not _in_rounded_rect(x, y, size, radius):
                rows.extend((0, 0, 0, 0))
                continue

            color = list(_gradient_color(x, y, size))
            alpha = 255
            in_left = left_x0 <= x < left_x1
            in_right = right_x0 <= x < right_x1
            in_bridge = cross_x0 <= x < cross_x1 and bridge_top <= y < bridge_bottom
            if in_left or in_right or in_bridge:
                color = list(fill[:3])
            rows.extend((*color, alpha))
    return bytes(rows)


def _encode_png(size: int) -> bytes:
    raw_rows = _render_icon_rgba(size)
    compressed = zlib.compress(raw_rows, level=9)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _pack_png_chunk(b"IHDR", ihdr)
        + _pack_png_chunk(b"IDAT", compressed)
        + _pack_png_chunk(b"IEND", b"")
    )


def _encode_ico(sizes: Iterable[int]) -> bytes:
    png_images = [(size, _encode_png(size)) for size in sizes]
    count = len(png_images)
    header = struct.pack("<HHH", 0, 1, count)
    directory = bytearray()
    image_data = bytearray()
    offset = 6 + (16 * count)

    for size, png in png_images:
        width = 0 if size >= 256 else size
        height = 0 if size >= 256 else size
        directory.extend(
            struct.pack(
                "<BBBBHHII",
                width,
                height,
                0,
                0,
                1,
                32,
                len(png),
                offset,
            )
        )
        image_data.extend(png)
        offset += len(png)

    return header + directory + image_data


def main() -> None:
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    (STATIC_DIR / "apple-touch-icon.png").write_bytes(_encode_png(180))
    (STATIC_DIR / "icon-192.png").write_bytes(_encode_png(192))
    (STATIC_DIR / "icon-512.png").write_bytes(_encode_png(512))
    (STATIC_DIR / "favicon.ico").write_bytes(_encode_ico((16, 32, 48, 64)))


if __name__ == "__main__":
    main()
