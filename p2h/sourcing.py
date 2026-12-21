"""Live parts sourcing adapters (price and stock lookup only; nothing here can place an order).

Backends, tried in order, each enabled only when its credentials are set:
  - Digi-Key Product Information v4 (OAuth2 client credentials: DIGIKEY_CLIENT_ID, DIGIKEY_CLIENT_SECRET)
  - Mouser Search API (MOUSER_API_KEY)
  - Nexar / Octopart GraphQL (NEXAR_TOKEN)
  - jlcsearch.tscircuit.com (no key; JLCPCB/LCSC catalogue, good for passives, MCUs, regulators)
Fallback: the curated catalog.json (prices read by hand with a date and a URL).

UNTESTED in the build sandbox: its network proxy refused jlcsearch.tscircuit.com (HTTP 403), and
no API keys were available. Endpoint shapes follow each provider's public docs as read on
2026-12-21; verify on first use. Hobby servos (Feetech, TowerPro) are mostly NOT on Digi-Key or
Mouser; for those the agent must use vendor pages (browser / computer use), which is why the
catalog keeps a source URL and a read date for every price.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Offer:
    source: str
    mpn: str
    description: str
    price_usd: float | None
    stock: int | None
    url: str | None
    read_at: str


def _get(url, headers=None, data=None, timeout=20):
    req = urllib.request.Request(url, headers=headers or {}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def jlcsearch(q, limit=5):
    js = _get(f"https://jlcsearch.tscircuit.com/api/search?q={urllib.parse.quote(q)}&limit={limit}")
    now = time.strftime("%Y-%m-%d")
    return [Offer("jlcsearch", c.get("mfr", ""), c.get("description", ""), float(c["price"]) if c.get("price") else None,
                  c.get("stock"), f"https://jlcpcb.com/partdetail/C{c.get('lcsc')}", now) for c in js.get("components", [])]


def mouser(q, limit=5):
    key = os.environ["MOUSER_API_KEY"]
    body = json.dumps({"SearchByKeywordRequest": {"keyword": q, "records": limit}}).encode()
    js = _get(f"https://api.mouser.com/api/v1/search/keyword?apiKey={key}", {"Content-Type": "application/json"}, body)
    out, now = [], time.strftime("%Y-%m-%d")
    for p in js.get("SearchResults", {}).get("Parts", []):
        pb = p.get("PriceBreaks") or []
        price = float(pb[0]["Price"].replace("$", "").replace(",", "")) if pb else None
        stock = int("".join(ch for ch in (p.get("Availability") or "0") if ch.isdigit()) or 0)
        out.append(Offer("mouser", p.get("ManufacturerPartNumber", ""), p.get("Description", ""), price, stock, p.get("ProductDetailUrl"), now))
    return out


def digikey(q, limit=5):
    tok = _get("https://api.digikey.com/v1/oauth2/token", {"Content-Type": "application/x-www-form-urlencoded"},
               urllib.parse.urlencode({"client_id": os.environ["DIGIKEY_CLIENT_ID"], "client_secret": os.environ["DIGIKEY_CLIENT_SECRET"],
                                       "grant_type": "client_credentials"}).encode())["access_token"]
    body = json.dumps({"Keywords": q, "Limit": limit}).encode()
    js = _get("https://api.digikey.com/products/v4/search/keyword",
              {"Authorization": f"Bearer {tok}", "X-DIGIKEY-Client-Id": os.environ["DIGIKEY_CLIENT_ID"], "Content-Type": "application/json"}, body)
    now = time.strftime("%Y-%m-%d")
    return [Offer("digikey", p.get("ManufacturerProductNumber", ""), (p.get("Description") or {}).get("ProductDescription", ""),
                  p.get("UnitPrice"), p.get("QuantityAvailable"), p.get("ProductUrl"), now) for p in js.get("Products", [])]


def nexar(q, limit=5):
    query = """query($q:String!,$n:Int!){supSearch(q:$q,limit:$n){results{part{mpn shortDescription
      sellers{company{name} offers{inventoryLevel prices{quantity price currency} clickUrl}}}}}}"""
    body = json.dumps({"query": query, "variables": {"q": q, "n": limit}}).encode()
    js = _get("https://api.nexar.com/graphql", {"Authorization": f"Bearer {os.environ['NEXAR_TOKEN']}", "Content-Type": "application/json"}, body)
    out, now = [], time.strftime("%Y-%m-%d")
    for r in js["data"]["supSearch"]["results"]:
        p = r["part"]
        for s in p["sellers"][:3]:
            for o in s["offers"][:1]:
                usd = [x["price"] for x in o["prices"] if x["currency"] == "USD" and x["quantity"] <= 1]
                out.append(Offer(f"nexar:{s['company']['name']}", p["mpn"], p["shortDescription"], usd[0] if usd else None,
                                 o["inventoryLevel"], o["clickUrl"], now))
    return out


BACKENDS = [("digikey", lambda: "DIGIKEY_CLIENT_ID" in os.environ, digikey),
            ("mouser", lambda: "MOUSER_API_KEY" in os.environ, mouser),
            ("nexar", lambda: "NEXAR_TOKEN" in os.environ, nexar),
            ("jlcsearch", lambda: True, jlcsearch)]


def lookup(q, limit=5):
    """Best-effort live lookup; returns (offers, notes). Never raises."""
    offers, notes = [], []
    for name, enabled, fn in BACKENDS:
        if not enabled():
            notes.append(f"{name}: skipped (no credentials)")
            continue
        try:
            got = fn(q, limit)
            offers += got
            notes.append(f"{name}: {len(got)} offers")
        except Exception as e:
            notes.append(f"{name}: failed ({type(e).__name__}: {str(e)[:80]})")
    return offers, notes


if __name__ == "__main__":
    import sys
    offs, notes = lookup(" ".join(sys.argv[1:]) or "MG90S")
    print("\n".join(notes))
    for o in offs:
        print(o)
