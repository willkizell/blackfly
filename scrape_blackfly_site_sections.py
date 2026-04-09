#!/usr/bin/env python3
"""Scrape Black Fly website pages/subpages into organized local folders.

Outputs (default: blackfly_site_content):
- pages.json / pages.csv (global index)
- pages/<page-slug>/metadata.json
- pages/<page-slug>/content.txt
- pages/<page-slug>/links.json
- pages/<page-slug>/images.json
- pages/<page-slug>/page.html
- pages/<page-slug>/assets/images/* (downloaded page images)
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import deque
from pathlib import Path
from typing import Dict, List, Set, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

BASE = "https://www.blackflybooze.com"
START_URLS = [
    "https://www.blackflybooze.com/",
    "https://www.blackflybooze.com/our-story",
    "https://www.blackflybooze.com/our-team",
    "https://www.blackflybooze.com/canadian",
    "https://www.blackflybooze.com/green-initiatives",
    "https://www.blackflybooze.com/our-plant",
    "https://www.blackflybooze.com/faq",
    "https://www.blackflybooze.com/our-products",
    "https://www.blackflybooze.com/media",
    "https://www.blackflybooze.com/where-to-buy",
    "https://www.blackflybooze.com/contact-us",
    "https://www.blackflybooze.com/testimonials",
]

ALLOW_PREFIXES = (
    "/",
    "/our-story",
    "/our-team",
    "/canadian",
    "/green-initiatives",
    "/our-plant",
    "/faq",
    "/our-products",
    "/media",
    "/where-to-buy",
    "/contact-us",
    "/testimonials",
)

BINARY_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".zip", ".mp4", ".mov", ".mp3",
}

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    s.cookies.set("is_over_19", "true", domain="www.blackflybooze.com")
    s.cookies.set("is_over_19", "true", domain="blackflybooze.com")
    return s


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def canonicalize(url: str) -> str:
    p = urlparse(url)
    scheme = p.scheme or "https"
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]

    path = p.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    if path != "/":
        path = path.rstrip("/")

    query_items = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if not k.lower().startswith("utm_")]
    query = urlencode(sorted(query_items))

    return urlunparse((scheme, netloc, path, "", query, ""))


def is_internal_page(url: str) -> bool:
    p = urlparse(url)
    if p.scheme not in {"http", "https"}:
        return False

    netloc = p.netloc.lower().replace("www.", "")
    if netloc != "blackflybooze.com":
        return False

    path = p.path or "/"
    lower_path = path.lower()
    if any(lower_path.endswith(ext) for ext in BINARY_EXTS):
        return False

    return any(lower_path == pref or lower_path.startswith(pref + "/") for pref in ALLOW_PREFIXES)


def url_to_slug(url: str) -> str:
    p = urlparse(url)
    path = p.path.strip("/")
    if not path:
        base = "home"
    else:
        base = re.sub(r"[^a-zA-Z0-9]+", "-", path).strip("-").lower()

    if p.query:
        qhash = hashlib.sha1(p.query.encode("utf-8")).hexdigest()[:8]
        base = f"{base}--q-{qhash}"
    return base


def extract_page_data(url: str, html: str) -> Dict:
    soup = BeautifulSoup(html, "html.parser")

    title = clean_text(soup.title.get_text(" ", strip=True) if soup.title else "")
    meta_desc_el = soup.find("meta", attrs={"name": re.compile(r"description", re.I)})
    meta_desc = clean_text(meta_desc_el.get("content", "") if meta_desc_el else "")

    headings = {
        "h1": [clean_text(el.get_text(" ", strip=True)) for el in soup.find_all("h1") if clean_text(el.get_text(" ", strip=True))],
        "h2": [clean_text(el.get_text(" ", strip=True)) for el in soup.find_all("h2") if clean_text(el.get_text(" ", strip=True))],
        "h3": [clean_text(el.get_text(" ", strip=True)) for el in soup.find_all("h3") if clean_text(el.get_text(" ", strip=True))],
    }

    paragraphs = [clean_text(el.get_text(" ", strip=True)) for el in soup.find_all("p")]
    paragraphs = [p for p in paragraphs if p]

    page_text = clean_text(soup.get_text(" ", strip=True))

    links: List[Dict[str, str]] = []
    seen_links: Set[str] = set()
    for a in soup.find_all("a", href=True):
        href = urljoin(url, a.get("href", "").strip())
        href = canonicalize(href)
        label = clean_text(a.get_text(" ", strip=True)) or "Link"
        if href and href not in seen_links:
            seen_links.add(href)
            links.append({"label": label, "url": href})

    images: List[Dict[str, str]] = []
    seen_imgs: Set[str] = set()
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if not src:
            continue
        abs_src = canonicalize(urljoin(url, src))
        if abs_src in seen_imgs:
            continue
        seen_imgs.add(abs_src)
        images.append({
            "url": abs_src,
            "alt": clean_text(img.get("alt", "")),
            "title": clean_text(img.get("title", "")),
        })

    return {
        "url": url,
        "title": title,
        "meta_description": meta_desc,
        "headings": headings,
        "paragraphs": paragraphs,
        "text": page_text,
        "links": links,
        "images": images,
    }


def save_page_bundle(out_pages: Path, page: Dict, session: requests.Session) -> Dict:
    slug = url_to_slug(page["url"])
    folder = out_pages / slug
    assets_img_dir = folder / "assets" / "images"
    folder.mkdir(parents=True, exist_ok=True)
    assets_img_dir.mkdir(parents=True, exist_ok=True)

    downloaded_images: List[Dict[str, str]] = []
    for idx, img in enumerate(page["images"], start=1):
        img_url = img["url"]
        parsed = urlparse(img_url)
        ext = Path(parsed.path).suffix.lower() or ".img"
        safe_ext = ext if re.fullmatch(r"\.[a-z0-9]{1,6}", ext) else ".img"
        name = f"img-{idx:03d}{safe_ext}"
        local = assets_img_dir / name

        try:
            r = session.get(img_url, timeout=30)
            r.raise_for_status()
            local.write_bytes(r.content)
            downloaded_images.append({
                "url": img_url,
                "local": str(local.relative_to(folder)),
                "alt": img.get("alt", ""),
                "title": img.get("title", ""),
            })
        except requests.RequestException:
            downloaded_images.append({
                "url": img_url,
                "local": "",
                "alt": img.get("alt", ""),
                "title": img.get("title", ""),
            })

    metadata = {
        "url": page["url"],
        "slug": slug,
        "title": page["title"],
        "meta_description": page["meta_description"],
        "headings": page["headings"],
        "paragraph_count": len(page["paragraphs"]),
        "link_count": len(page["links"]),
        "image_count": len(page["images"]),
        "downloaded_image_count": sum(1 for i in downloaded_images if i["local"]),
    }

    (folder / "metadata.json").write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "content.txt").write_text("\n\n".join(page["paragraphs"]) + "\n", encoding="utf-8")
    (folder / "links.json").write_text(json.dumps(page["links"], indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "images.json").write_text(json.dumps(downloaded_images, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "page.html").write_text(page.get("html", ""), encoding="utf-8")

    return metadata


def crawl(max_pages: int, out_dir: Path) -> None:
    session = make_session()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_pages = out_dir / "pages"
    out_pages.mkdir(parents=True, exist_ok=True)

    queue: deque[str] = deque(canonicalize(u) for u in START_URLS)
    seen: Set[str] = set()
    saved_meta: List[Dict] = []

    while queue and len(seen) < max_pages:
        url = queue.popleft()
        if url in seen:
            continue
        seen.add(url)

        try:
            resp = session.get(url, timeout=30)
            resp.raise_for_status()
        except requests.RequestException as exc:
            print(f"[skip] {url} :: {exc}")
            continue

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/html" not in ctype:
            print(f"[skip] non-html {url}")
            continue

        html = resp.text
        page = extract_page_data(url, html)
        page["html"] = html
        meta = save_page_bundle(out_pages, page, session)
        saved_meta.append(meta)
        print(f"[ok] {url}  (links={meta['link_count']} images={meta['image_count']})")

        for link in page["links"]:
            link_url = link["url"]
            if is_internal_page(link_url) and link_url not in seen:
                queue.append(link_url)

    # global outputs
    pages_json = out_dir / "pages.json"
    pages_csv = out_dir / "pages.csv"
    pages_json.write_text(json.dumps(saved_meta, indent=2, ensure_ascii=False), encoding="utf-8")

    with pages_csv.open("w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "slug", "url", "title", "meta_description", "paragraph_count",
            "link_count", "image_count", "downloaded_image_count",
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in saved_meta:
            writer.writerow({k: row.get(k, "") for k in fieldnames})

    print("\nDone.")
    print(f"Pages saved: {len(saved_meta)}")
    print(f"Output: {out_dir}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Scrape Black Fly pages/subpages with assets")
    p.add_argument("--out", default="blackfly_site_content", help="Output folder")
    p.add_argument("--max-pages", type=int, default=220, help="Max pages to crawl")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    crawl(max_pages=args.max_pages, out_dir=Path(args.out).expanduser().resolve())
