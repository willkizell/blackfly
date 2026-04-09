#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path
from PIL import Image


def is_bg(px: tuple[int, int, int, int], threshold: int) -> bool:
    r, g, b, a = px
    return a > 0 and r >= threshold and g >= threshold and b >= threshold


def remove_edge_connected_white(img: Image.Image, threshold: int) -> Image.Image:
    rgba = img.convert("RGBA")
    w, h = rgba.size
    pix = rgba.load()

    visited = [[False] * w for _ in range(h)]
    q: deque[tuple[int, int]] = deque()

    for x in range(w):
        for y in (0, h - 1):
            if not visited[y][x] and is_bg(pix[x, y], threshold):
                visited[y][x] = True
                q.append((x, y))

    for y in range(h):
        for x in (0, w - 1):
            if not visited[y][x] and is_bg(pix[x, y], threshold):
                visited[y][x] = True
                q.append((x, y))

    while q:
        x, y = q.popleft()
        r, g, b, _ = pix[x, y]
        pix[x, y] = (r, g, b, 0)

        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx]:
                if is_bg(pix[nx, ny], threshold):
                    visited[ny][nx] = True
                    q.append((nx, ny))

    return rgba


def process_folder(input_dir: Path, output_dir: Path, threshold: int) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    files = sorted([p for p in input_dir.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}])

    print(f"Found {len(files)} images")
    done = 0

    for src in files:
        try:
            img = Image.open(src)
            out = remove_edge_connected_white(img, threshold)
            dst = output_dir / f"{src.stem}.png"
            out.save(dst, format="PNG")
            done += 1
        except Exception as e:
            print(f"SKIP {src.name}: {e}")

    print(f"Saved {done} transparent images to {output_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Remove white backgrounds from product images")
    parser.add_argument("--input", default="blackfly_scrape_output/images", help="Input folder")
    parser.add_argument("--output", default="blackfly_scrape_output/images_transparent", help="Output folder")
    parser.add_argument("--threshold", type=int, default=245, help="White threshold 0-255")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    process_folder(Path(args.input).expanduser().resolve(), Path(args.output).expanduser().resolve(), args.threshold)
