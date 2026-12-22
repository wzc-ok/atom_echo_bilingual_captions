"""Refresh the offline English names from M5Stack's public catalogs."""

import json
import re
import tempfile
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

import requests

DOCS = "https://docs.m5stack.com/en/products"
STORE = "https://shop.m5stack.com/products.json"
LEGACY = "https://raw.githubusercontent.com/m5stack/m5-docs/e5354c5dcc61d16fdc1dff9d92c2c760728d0b60/docs/en/product_list.json"
OUTPUT = Path(__file__).resolve().parents[1] / "config/m5-products.json"


def get(url, **kwargs):
    response = requests.get(url, timeout=45, **kwargs)
    response.raise_for_status()
    return response


def documentation_names():
    # The rendered cards hide retired products. The same page publishes the
    # complete catalog in its Nuxt state. Read literal data without running JS.
    page = get(DOCS).text
    path = re.search(r'src="([^"]+/en/products/state\.js)"', page)[1]
    state = get(urljoin(DOCS, path)).text.strip()
    parameters = state.split("(function(", 1)[1].split("){", 1)[0].split(",")
    arguments = state.rsplit("}(", 1)[1].removesuffix("));")
    literals = dict(zip(parameters, json.loads("[" + arguments + "]"), strict=True))
    records = state.split(".Products=[", 1)[1].split("];", 1)[0]
    fields = re.findall(r'\bname:("(?:[^"\\]|\\.)*"|[\w$]+),sku:', records)
    if not fields or len(fields) != records.count("{category:"):
        raise ValueError("Unrecognized documentation catalog format")
    return [json.loads(f) if f.startswith('"') else literals[f] for f in fields]


def store_names():
    products = {}
    page = 1
    while True:
        batch = get(STORE, params={"limit": 250, "page": page}).json()["products"]
        if not batch:
            return list(products.values())
        previous = len(products)
        products.update((p["id"], p["title"]) for p in batch)
        if len(products) == previous:
            raise ValueError("Store pagination repeated a page")
        page += 1


def main():
    docs = documentation_names()
    shop = store_names()
    legacy = [
        product["p"]
        for sections in get(LEGACY).json().values()
        for rows in sections.values()
        for product in rows if "p" in product
    ]
    if not all((docs, shop, legacy)):
        raise ValueError("Incomplete product catalog")
    names = {}
    for title in docs + shop + legacy:
        name = " ".join(title.split()).removeprefix("[EOL] ").strip()
        if name:
            names.setdefault(name.casefold(), name)
    catalog = {
        "retrieved": date.today().isoformat(),
        "sources": [DOCS, STORE, LEGACY],
        "source_counts": {"documentation": len(docs), "store": len(shop), "legacy": len(legacy)},
        "names": sorted(names.values(), key=str.casefold),
    }
    with tempfile.NamedTemporaryFile(dir=OUTPUT.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(OUTPUT)
    finally:
        temporary.unlink(missing_ok=True)
    print(f"{len(names)} distinct English names from {catalog['source_counts']}")


if __name__ == "__main__":
    main()
