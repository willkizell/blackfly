#!/usr/bin/env python3
"""Scrape Black Fly product pages and build a structured local product library.

Outputs:
- <out>/products.json
- <out>/products.csv
- <out>/products/<slug>/... (individual product files)
- <out>/images, <out>/images_raw (if transparent conversion is enabled)
- <catalog-js> for products.html rendering
- <site-assets>/<slug>/image.png for website use
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import deque
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image

BASE_URL = "https://www.blackflybooze.com"
INDEX_PATH = "/our-products"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

VIDEO_HOST_HINTS = ("youtube.com", "youtu.be", "vimeo.com", "tiktok.com")
COCKTAIL_HINTS = (
    "margarita", "sunrise", "paloma", "mojito", "pina", "colada", "punch",
    "runner", "vice", "cosmopolitan", "long-island", "bramble", "greyhound",
    "lemon-drop", "cocktail", "fizz", "sour"
)


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    session.cookies.set("is_over_19", "true", domain="www.blackflybooze.com")
    session.cookies.set("is_over_19", "true", domain="blackflybooze.com")
    return session


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def absolute_url(src: str) -> str:
    src = (src or "").strip()
    if not src:
        return ""
    if src.startswith("//"):
        return "https:" + src
    return urljoin(BASE_URL, src)


def normalize_product_url(href: str) -> str:
    href = href.strip()
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    if href.startswith("http://") or href.startswith("https://"):
        url = href
    else:
        url = urljoin(BASE_URL, href)

    parsed = urlparse(url)
    if "blackflybooze.com" not in parsed.netloc:
        return ""

    path = parsed.path.rstrip("/")
    if not path.startswith("/our-products/"):
        return ""
    if path in {"/our-products", "/our-products/blackfly-cocktails"}:
        return ""

    return f"{parsed.scheme}://{parsed.netloc}{path}"


def collect_product_urls(session: requests.Session) -> List[str]:
    index_url = urljoin(BASE_URL, INDEX_PATH)
    resp = session.get(index_url, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    urls: set[str] = set()
    for a in soup.select('a[href*="/our-products/"]'):
        normalized = normalize_product_url(a.get("href", ""))
        if normalized:
            urls.add(normalized)

    return sorted(urls)


def guess_extension(image_url: str) -> str:
    path = urlparse(image_url).path.lower()
    if path.endswith(".png"):
        return ".png"
    if path.endswith(".webp"):
        return ".webp"
    if path.endswith(".jpg") or path.endswith(".jpeg"):
        return ".jpg"
    return ".img"


def infer_series(name: str, slug: str, bullets: List[str]) -> str:
    text = f"{name} {slug} {' '.join(bullets)}".lower()
    if "maxx" in text:
        return "maxx"
    if "tequila" in text:
        return "tequila"
    if "vodka" in text:
        return "vodka"
    if "gin" in text:
        return "gin"
    if "rum" in text:
        return "rum"
    if "mixer" in text or "mix pack" in text:
        return "mixer"
    return "other"


def infer_is_cocktail(name: str, slug: str, bullets: List[str], series: str) -> bool:
    text = f"{name} {slug} {' '.join(bullets)}".lower()
    if series in {"tequila", "gin", "rum"}:
        return True
    return any(h in text for h in COCKTAIL_HINTS)


def parse_abv_size(bullets: List[str], product_numbers: str) -> tuple[str, str]:
    blob = " ".join(bullets + [product_numbers])

    abv = ""
    size = ""

    abv_match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:alc\.?/vol\.?|abv)?", blob, flags=re.I)
    if abv_match:
        abv = f"{abv_match.group(1)}% ABV"

    size_match = re.search(r"\b(\d{3,4})\s*ML\b", blob, flags=re.I)
    if size_match:
        size = f"{size_match.group(1)}ML"

    return abv, size


def extract_links(soup: BeautifulSoup) -> tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    links: List[Dict[str, str]] = []
    videos: List[Dict[str, str]] = []

    seen = set()
    for a in soup.select(".productInfo a[href], .product-info-list a[href], .product-image-block-left a[href], a[href]"):
        href = absolute_url(a.get("href", ""))
        if not href or href in seen:
            continue
        seen.add(href)

        label = clean_text(a.get_text(" ", strip=True)) or "Link"
        link_obj = {"label": label, "url": href}

        links.append(link_obj)

        parsed = urlparse(href)
        host = parsed.netloc.lower()
        if any(h in host for h in VIDEO_HOST_HINTS) or "video" in label.lower():
            videos.append(link_obj)

    return links, videos


def extract_product(session: requests.Session, url: str) -> Dict[str, Any]:
    resp = session.get(url, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    title_el = soup.select_one(".product-title")
    if not title_el:
        return {}

    name = clean_text(title_el.get_text(" ", strip=True))
    slug = url.rstrip("/").split("/")[-1]

    bullets = [
        clean_text(li.get_text(" ", strip=True))
        for li in soup.select(".product-info-list li")
        if clean_text(li.get_text(" ", strip=True))
    ]

    number_el = soup.select_one(".productNumber")
    product_numbers = clean_text(number_el.get_text(" ", strip=True)) if number_el else ""

    image_url = ""
    img = soup.select_one(".product-image-block-left img")
    if img:
        image_url = absolute_url(img.get("src") or img.get("data-src") or "")
    if not image_url:
        candidates = soup.select('img[src*="/a/i/site/products/"]')
        if candidates:
            image_url = absolute_url(candidates[0].get("src", ""))

    description = ""
    product_info_container = soup.select_one(".productInfo")
    if product_info_container:
        raw = clean_text(product_info_container.get_text(" ", strip=True))
        description = raw
        if bullets:
            bullets_blob = " ".join(bullets)
            description = clean_text(raw.replace(bullets_blob, ""))
            description = re.sub(r"\b(Where to buy|Cocktail Ideas|More Products|Post a comment)\b.*$", "", description, flags=re.I)
            description = clean_text(description)
    if not description and bullets:
        description = bullets[0]

    links, video_links = extract_links(soup)

    series = infer_series(name, slug, bullets)
    is_cocktail = infer_is_cocktail(name, slug, bullets, series)
    abv, size = parse_abv_size(bullets, product_numbers)

    return {
        "name": name,
        "slug": slug,
        "url": url,
        "series": series,
        "is_cocktail": is_cocktail,
        "abv": abv,
        "size": size,
        "image_url": image_url,
        "description": description,
        "bullets": bullets,
        "details": " | ".join(bullets),
        "product_numbers": product_numbers,
        "video_links": video_links,
        "links": links,
    }


def download_image(session: requests.Session, image_url: str, dest: Path) -> bool:
    if not image_url:
        return False
    try:
        resp = session.get(image_url, timeout=45)
        resp.raise_for_status()
    except requests.RequestException:
        return False

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(resp.content)
    return True


def remove_edge_connected_white(src: Path, dst: Path, threshold: int = 245) -> bool:
    try:
        rgba = Image.open(src).convert("RGBA")
    except Exception:
        return False

    w, h = rgba.size
    pix = rgba.load()
    visited = [[False] * w for _ in range(h)]
    q: deque[tuple[int, int]] = deque()

    def is_bg(px: tuple[int, int, int, int]) -> bool:
        r, g, b, a = px
        return a > 0 and r >= threshold and g >= threshold and b >= threshold

    for x in range(w):
        for y in (0, h - 1):
            if not visited[y][x] and is_bg(pix[x, y]):
                visited[y][x] = True
                q.append((x, y))
    for y in range(h):
        for x in (0, w - 1):
            if not visited[y][x] and is_bg(pix[x, y]):
                visited[y][x] = True
                q.append((x, y))

    while q:
        x, y = q.popleft()
        r, g, b, _ = pix[x, y]
        pix[x, y] = (r, g, b, 0)
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] and is_bg(pix[nx, ny]):
                visited[ny][nx] = True
                q.append((nx, ny))

    dst.parent.mkdir(parents=True, exist_ok=True)
    rgba.save(dst, format="PNG")
    return True


def save_outputs(products: List[Dict[str, Any]], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "products.json"
    csv_path = out_dir / "products.csv"

    json_path.write_text(json.dumps(products, indent=2, ensure_ascii=False), encoding="utf-8")

    fieldnames = [
        "name", "slug", "series", "is_cocktail", "abv", "size", "url", "image_url", "local_image",
        "site_image", "description", "details", "product_numbers",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in products:
            row = {k: p.get(k, "") for k in fieldnames}
            writer.writerow(row)


def write_product_folder(product: Dict[str, Any], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)

    (folder / "metadata.json").write_text(json.dumps(product, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "source_url.txt").write_text(product.get("url", "") + "\n", encoding="utf-8")
    (folder / "name.txt").write_text(product.get("name", "") + "\n", encoding="utf-8")
    (folder / "description.txt").write_text(product.get("description", "") + "\n", encoding="utf-8")
    (folder / "bullets.txt").write_text("\n".join(product.get("bullets", [])) + "\n", encoding="utf-8")
    (folder / "product_numbers.txt").write_text(product.get("product_numbers", "") + "\n", encoding="utf-8")

    links = product.get("links", [])
    (folder / "links.json").write_text(json.dumps(links, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "links.txt").write_text(
        "\n".join(f"{item.get('label','Link')} | {item.get('url','')}" for item in links) + "\n",
        encoding="utf-8",
    )

    videos = product.get("video_links", [])
    (folder / "video_links.json").write_text(json.dumps(videos, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "video_links.txt").write_text(
        "\n".join(item.get("url", "") for item in videos) + "\n",
        encoding="utf-8",
    )


def export_catalog_js(products: List[Dict[str, Any]], catalog_js: Path) -> None:
    catalog_js.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(products, ensure_ascii=False, separators=(",", ":"))
    catalog_js.write_text(f"window.BLACKFLY_PRODUCTS = {payload};\n", encoding="utf-8")


def run(
    out_dir: Path,
    transparent_bg: bool,
    site_assets: Path,
    catalog_js: Path,
) -> None:
    session = make_session()

    print("Collecting product URLs...")
    urls = collect_product_urls(session)
    print(f"Found {len(urls)} product links")

    products: List[Dict[str, Any]] = []
    images_dir = out_dir / "images"
    raw_dir = out_dir / "images_raw"
    product_root = out_dir / "products"

    for i, url in enumerate(urls, start=1):
        try:
            product = extract_product(session, url)
        except requests.RequestException as exc:
            print(f"[{i}/{len(urls)}] ERROR fetching {url}: {exc}")
            continue

        if not product:
            print(f"[{i}/{len(urls)}] Skipped non-product page: {url}")
            continue

        slug = product["slug"]
        image_ext = ".png" if transparent_bg else guess_extension(product.get("image_url", ""))
        image_name = f"{slug}{image_ext}"
        local_image_path = images_dir / image_name

        if transparent_bg:
            raw_path = raw_dir / f"{slug}{guess_extension(product.get('image_url', ''))}"
            downloaded = download_image(session, product.get("image_url", ""), raw_path)
            if downloaded:
                downloaded = remove_edge_connected_white(raw_path, local_image_path)
        else:
            downloaded = download_image(session, product.get("image_url", ""), local_image_path)

        site_product_folder = site_assets / slug
        site_product_folder.mkdir(parents=True, exist_ok=True)
        site_image_path = site_product_folder / "image.png"
        if downloaded:
            Image.open(local_image_path).convert("RGBA").save(site_image_path, format="PNG")

        product["local_image"] = str(local_image_path) if downloaded else ""
        product["site_image"] = str(site_image_path).replace(str(Path.cwd()) + "/", "") if downloaded else ""

        write_product_folder(product, product_root / slug)
        if downloaded:
            # mirror key files and image into each product folder
            Image.open(local_image_path).convert("RGBA").save(product_root / slug / "image.png", format="PNG")

        products.append(product)
        print(f"[{i}/{len(urls)}] OK {product['name']}" + (" (image saved)" if downloaded else " (no image)"))

    save_outputs(products, out_dir)
    export_catalog_js(products, catalog_js)

    print(f"\nSaved {len(products)} products")
    print(f"- JSON: {out_dir / 'products.json'}")
    print(f"- CSV:  {out_dir / 'products.csv'}")
    print(f"- Product folders: {product_root}")
    print(f"- Site assets: {site_assets}")
    print(f"- Catalog JS: {catalog_js}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Scrape Black Fly products and build product library")
    parser.add_argument("--out", default="blackfly_content", help="Output directory")
    parser.add_argument("--transparent-bg", action="store_true", help="Remove white edge-connected background")
    parser.add_argument("--site-assets", default="Assets/ProductLibrary", help="Folder for site-ready product assets")
    parser.add_argument("--catalog-js", default="Assets/data/products_catalog.js", help="Output JS data file for products page")
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run(
        out_dir=Path(args.out).expanduser().resolve(),
        transparent_bg=args.transparent_bg,
        site_assets=Path(args.site_assets).expanduser().resolve(),
        catalog_js=Path(args.catalog_js).expanduser().resolve(),
    )
