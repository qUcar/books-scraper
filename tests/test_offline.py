"""Offline proof: run the pure parsers against saved fixtures (no network)."""
import pandas as pd
from scraper import parse_listing, parse_rating, find_next_page, parse_detail

base = "http://books.toscrape.com/catalogue/page-1.html"
listing_html = open("tests/listing_fixture.html", encoding="utf-8").read()
detail_html = open("tests/detail_fixture.html", encoding="utf-8").read()

rows = parse_listing(listing_html, base)
nxt = find_next_page(listing_html, base)
detail = parse_detail(detail_html)

# merge detail into first row to mimic enrichment
rows[0].update(detail)

print("== parse_listing ==")
for r in rows:
    print(r)
print("\n== find_next_page ==")
print(nxt)
print("\n== parse_detail (enriched into book #1) ==")
print(rows[0])

# basic assertions to PROVE correctness
assert len(rows) == 3
assert rows[0]["title"] == "A Light in the Attic"
assert rows[0]["price_gbp"] == 51.77
assert rows[1]["rating"] == 1 and rows[2]["rating"] == 5
assert rows[0]["availability"] == "In stock"
assert nxt.endswith("/catalogue/page-2.html")
assert detail["category"] == "Poetry"
assert detail["upc"] == "a897fe39b1053632"
assert detail["stock_count"] == 22
print("\n[OK] all assertions passed -- parser logic verified.")

# write a sample products.csv so the output format is visible
df = pd.DataFrame(rows).reindex(columns=["title","price_gbp","availability",
      "stock_count","rating","category","upc","url"])
df.to_csv("products_sample.csv", index=False, encoding="utf-8")
print("\nsample CSV written -> products_sample.csv")
