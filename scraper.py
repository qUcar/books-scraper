"""
books.toscrape.com scraper -- portfolio-grade.

Scrapes the public scraping sandbox http://books.toscrape.com, which is built
specifically for scraping practice (no ToS issues). Extracts every book across
all pages, optionally enriches with category/UPC/stock from each product page,
and writes a clean products.csv plus a summary.

Usage:
    python scraper.py                 # all pages, with detail enrichment
    python scraper.py --max-pages 2   # quick demo (first 2 listing pages)
    python scraper.py --no-details    # faster: listing fields only
    python scraper.py --out books.csv # custom output path

Built to be polite (delay + custom User-Agent), robust (retries, graceful
errors), and readable.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx
import pandas as pd
from bs4 import BeautifulSoup

try:
    from tqdm import tqdm
except ImportError:  # graceful fallback if tqdm missing
    def tqdm(x, **kwargs):
        return x

BASE_URL = "http://books.toscrape.com/"
START_URL = urljoin(BASE_URL, "catalogue/page-1.html")
USER_AGENT = "PortfolioScraper/1.0 (+contact: you@example.com)"
REQUEST_DELAY = 0.4  # seconds between requests (politeness)
RATING_MAP = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}

logging.basicConfig(level=logging.INFO, format="%(levelname)-7s %(message)s")
log = logging.getLogger("scraper")


# --------------------------------------------------------------------------- #
# Pure parsing functions (no network -> fully unit-testable on saved HTML)
# --------------------------------------------------------------------------- #
def parse_price(text: str) -> float | None:
    """'£51.77' -> 51.77 (tolerates the 'Â' mojibake some encodings produce)."""
    cleaned = text.strip().lstrip("£Â ").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_rating(article) -> int | None:
    """Rating is encoded as a CSS class, e.g. <p class="star-rating Three">."""
    p = article.select_one("p.star-rating")
    if not p:
        return None
    for cls in p.get("class", []):
        if cls in RATING_MAP:
            return RATING_MAP[cls]
    return None


def parse_listing(html: str, page_url: str) -> list[dict]:
    """Extract the core fields available on a catalogue listing page."""
    soup = BeautifulSoup(html, "lxml")
    rows: list[dict] = []
    for art in soup.select("article.product_pod"):
        link = art.select_one("h3 a")
        title = link.get("title", "").strip() if link else ""
        url = urljoin(page_url, link.get("href", "")) if link else ""
        price_el = art.select_one("p.price_color")
        avail_el = art.select_one("p.instock.availability")
        rows.append(
            {
                "title": title,
                "price_gbp": parse_price(price_el.text) if price_el else None,
                "availability": avail_el.text.strip() if avail_el else "",
                "rating": parse_rating(art),
                "url": url,
            }
        )
    return rows


def find_next_page(html: str, page_url: str) -> str | None:
    """Return the absolute URL of the 'next' page, or None if last page."""
    soup = BeautifulSoup(html, "lxml")
    nxt = soup.select_one("li.next a")
    return urljoin(page_url, nxt["href"]) if (nxt and nxt.get("href")) else None


def parse_detail(html: str) -> dict:
    """Extract category (breadcrumb), UPC and exact stock count from a product page."""
    soup = BeautifulSoup(html, "lxml")
    crumbs = soup.select("ul.breadcrumb li a")
    category = crumbs[-1].text.strip() if len(crumbs) >= 3 else None

    info: dict[str, str] = {}
    for tr in soup.select("table.table tr"):
        th, td = tr.select_one("th"), tr.select_one("td")
        if th and td:
            info[th.text.strip()] = td.text.strip()

    stock_count = None
    if m := re.search(r"(\d+)\s+available", info.get("Availability", "")):
        stock_count = int(m.group(1))

    return {"category": category, "upc": info.get("UPC"), "stock_count": stock_count}


# --------------------------------------------------------------------------- #
# Network layer
# --------------------------------------------------------------------------- #
def make_client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=20.0, follow_redirects=True
    )


def check_robots(client: httpx.Client) -> None:
    """Fetch and respect robots.txt before scraping anything."""
    robots_url = urljoin(BASE_URL, "robots.txt")
    try:
        resp = client.get(robots_url)
        rp = RobotFileParser()
        rp.parse(resp.text.splitlines())
        allowed = rp.can_fetch(USER_AGENT, START_URL)
        log.info("robots.txt (%s) -> allowed to scrape: %s", resp.status_code, allowed)
        if not allowed:
            log.error("robots.txt disallows scraping. Stopping.")
            sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not read robots.txt (%s). Proceeding politely.", exc)


def get_html(client: httpx.Client, url: str, retries: int = 3) -> str:
    for attempt in range(1, retries + 1):
        try:
            resp = client.get(url)
            resp.raise_for_status()
            return resp.text
        except Exception as exc:  # noqa: BLE001
            log.warning("fetch failed [%d/%d] %s -> %s", attempt, retries, url, exc)
            time.sleep(1.5 * attempt)
    raise RuntimeError(f"Giving up on {url}")


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def scrape(max_pages: int | None, with_details: bool) -> pd.DataFrame:
    client = make_client()
    check_robots(client)

    listing: list[dict] = []
    url, page = START_URL, 0
    while url:
        page += 1
        html = get_html(client, url)
        rows = parse_listing(html, url)
        listing.extend(rows)
        log.info("listing page %d: %d books (total %d)", page, len(rows), len(listing))
        if max_pages and page >= max_pages:
            break
        url = find_next_page(html, url)
        time.sleep(REQUEST_DELAY)

    if with_details:
        for row in tqdm(listing, desc="enriching", unit="book"):
            try:
                row.update(parse_detail(get_html(client, row["url"])))
                time.sleep(REQUEST_DELAY)
            except Exception as exc:  # noqa: BLE001
                log.warning("detail failed %s -> %s", row["url"], exc)
                row.update({"category": None, "upc": None, "stock_count": None})

    client.close()
    cols = ["title", "price_gbp", "availability", "stock_count", "rating",
            "category", "upc", "url"]
    df = pd.DataFrame(listing)
    return df.reindex(columns=cols)


def summarize(df: pd.DataFrame) -> None:
    print("\n" + "=" * 52)
    print(f"  TOTAL BOOKS:        {len(df)}")
    if df["price_gbp"].notna().any():
        print(f"  AVG PRICE (GBP):    {df['price_gbp'].mean():.2f}")
        print(f"  PRICE RANGE:        {df['price_gbp'].min():.2f} - {df['price_gbp'].max():.2f}")
    if df["rating"].notna().any():
        print("  RATING COUNTS:      " +
              ", ".join(f"{int(k)}*:{v}" for k, v in
                        sorted(df['rating'].value_counts().items())))
    if df["category"].notna().any():
        top = df["category"].value_counts().head(5)
        print("  TOP CATEGORIES:     " +
              ", ".join(f"{k} ({v})" for k, v in top.items()))
    print("=" * 52 + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description="Scrape books.toscrape.com -> CSV")
    ap.add_argument("--max-pages", type=int, default=None,
                    help="limit listing pages (omit = all 50 pages)")
    ap.add_argument("--no-details", action="store_true",
                    help="skip per-product detail enrichment (faster)")
    ap.add_argument("--out", default="products.csv", help="output CSV path")
    args = ap.parse_args()

    df = scrape(max_pages=args.max_pages, with_details=not args.no_details)
    df.to_csv(args.out, index=False, encoding="utf-8")
    log.info("saved %d rows -> %s", len(df), args.out)
    summarize(df)
    print(df.head().to_string(index=False))


if __name__ == "__main__":
    main()
