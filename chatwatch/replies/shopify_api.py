"""Read-only Shopify lookups for the AI: products, and a customer's orders.

The watchdog's own Shopify app (not serp's), with read_orders,
read_products, read_inventory, read_customers and name and phone access, and
the client credentials grant: a Client ID and secret exchanged for a 24-hour
token (serp's docs/decisions/04-shopify.md has why and how). Measured
2026-12-27: Shopify answers 200 with ``errors`` when something is refused,
so every answer's ``errors`` is checked, never just the status.

What the AI is given about an order is the order's own progress (number,
date, payment, delivery, items, tracking), never the address; and an order
found by number only is described only when the chat's number matches the
order's, which on Instagram (no number) means it is not described at all.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

import httpx

from .settings import Keys

_tokens: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


class ShopifyError(RuntimeError):
    pass


def same_number(a: str | None, b: str | None) -> bool:
    """The same Pakistani or foreign number however it is written: the last
    ten digits (+92 300 1234567, 0300-1234567 and 923001234567 agree)."""
    da, db = re.sub(r"\D", "", a or ""), re.sub(r"\D", "", b or "")
    return len(da) >= 10 and len(db) >= 10 and da[-10:] == db[-10:]


class Shopify:
    def __init__(self, keys: Keys, client: httpx.Client):
        self.keys, self.client = keys, client

    def _token(self) -> str:
        k = self.keys
        cache_key = f"{k.shopify_shop_domain}:{k.shopify_client_id}"
        with _lock:
            hit = _tokens.get(cache_key)
            if hit and hit[1] > time.monotonic():
                return hit[0]
            r = self.client.post(
                f"https://{k.shopify_shop_domain}/admin/oauth/access_token",
                data={"grant_type": "client_credentials", "client_id": k.shopify_client_id,
                      "client_secret": k.shopify_client_secret},
                headers={"Accept": "application/json"}, timeout=20,
            )
            if r.status_code != 200 or "access_token" not in (r.json() if r.content else {}):
                raise ShopifyError(f"Shopify refused the app's credentials (HTTP {r.status_code})")
            d = r.json()
            _tokens[cache_key] = (d["access_token"], time.monotonic() + max(60, int(d.get("expires_in") or 3600) - 300))
            return d["access_token"]

    def gql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.keys.shopify_ready:
            raise ShopifyError("Shopify is not set up")
        r = self.client.post(
            f"https://{self.keys.shopify_shop_domain}/admin/api/{self.keys.shopify_api_version}/graphql.json",
            json={"query": query, "variables": variables or {}},
            headers={"X-Shopify-Access-Token": self._token()}, timeout=20,
        )
        if r.status_code != 200:
            raise ShopifyError(f"Shopify HTTP {r.status_code}")
        d = r.json()
        if d.get("errors"):
            codes = {(e.get("extensions") or {}).get("code") or "error" for e in d["errors"]}
            raise ShopifyError("Shopify refused: " + ",".join(sorted(codes)))
        return d.get("data") or {}

    # -- products -------------------------------------------------------------------------------

    def search_products(self, words: str, limit: int = 5) -> list[dict[str, Any]]:
        q = " ".join(re.sub(r"[^\w\s\-]", " ", words or "").split()[:8])
        if not q:
            return []
        data = self.gql(
            """query($q: String!, $n: Int!) { products(first: $n, query: $q, sortKey: RELEVANCE) { nodes {
                 title handle onlineStoreUrl status
                 priceRangeV2 { minVariantPrice { amount currencyCode } maxVariantPrice { amount } }
                 variants(first: 12) { nodes { title price availableForSale } } } } }""",
            {"q": f"status:active {q}", "n": limit},
        )
        out = []
        for p in (data.get("products") or {}).get("nodes") or []:
            pr = p.get("priceRangeV2") or {}
            variants = (p.get("variants") or {}).get("nodes") or []
            out.append({
                "title": p.get("title"),
                "url": p.get("onlineStoreUrl") or f"https://stuffeez.pk/products/{p.get('handle')}",
                "price_from": (pr.get("minVariantPrice") or {}).get("amount"),
                "price_to": (pr.get("maxVariantPrice") or {}).get("amount"),
                "currency": (pr.get("minVariantPrice") or {}).get("currencyCode"),
                "in_stock": any(v.get("availableForSale") for v in variants),
                "options": [{"name": v.get("title"), "price": v.get("price"), "in_stock": bool(v.get("availableForSale"))}
                            for v in variants if v.get("title") and v.get("title") != "Default Title"],
            })
        return out

    # -- orders ---------------------------------------------------------------------------------

    ORDER = """name createdAt cancelledAt displayFinancialStatus displayFulfillmentStatus
               totalPriceSet { shopMoney { amount currencyCode } }
               lineItems(first: 10) { nodes { title quantity } }
               fulfillments(first: 3) { displayStatus trackingInfo(first: 2) { company number url } }"""
    PHONES = "phone customer { phone } shippingAddress { phone } billingAddress { phone }"

    @staticmethod
    def describe(o: dict[str, Any]) -> dict[str, Any]:
        money = (o.get("totalPriceSet") or {}).get("shopMoney") or {}
        return {
            "order": o.get("name"),
            "placed": (o.get("createdAt") or "")[:10],
            "cancelled": bool(o.get("cancelledAt")),
            "payment": o.get("displayFinancialStatus"),
            "delivery": o.get("displayFulfillmentStatus"),
            "total": f"{money.get('amount')} {money.get('currencyCode')}" if money else None,
            "items": [f"{li.get('quantity')} x {li.get('title')}" for li in (o.get("lineItems") or {}).get("nodes") or []],
            "shipments": [
                {"status": f.get("displayStatus"),
                 "tracking": [{"courier": t.get("company"), "number": t.get("number"), "link": t.get("url")}
                              for t in f.get("trackingInfo") or []]}
                for f in o.get("fulfillments") or []
            ],
        }

    @classmethod
    def phones_of(cls, o: dict[str, Any]) -> list[str]:
        return [p for p in (o.get("phone"), (o.get("customer") or {}).get("phone"),
                            (o.get("shippingAddress") or {}).get("phone"), (o.get("billingAddress") or {}).get("phone")) if p]

    def orders_for_phone(self, phone: str, limit: int = 3) -> list[dict[str, Any]]:
        digits = re.sub(r"\D", "", phone or "")
        if len(digits) < 10:
            return []
        data = self.gql(
            f"""query($q: String!, $n: Int!) {{ customers(first: 3, query: $q) {{ nodes {{
                  orders(first: $n, sortKey: CREATED_AT, reverse: true) {{ nodes {{ {self.ORDER} }} }} }} }} }}""",
            {"q": f"phone:+{digits}", "n": limit},
        )
        orders = [o for c in (data.get("customers") or {}).get("nodes") or []
                  for o in (c.get("orders") or {}).get("nodes") or []]
        orders.sort(key=lambda o: o.get("createdAt") or "", reverse=True)
        return [self.describe(o) for o in orders[:limit]]

    def order_by_number(self, number: str, chat_phone: str | None) -> dict[str, Any]:
        n = re.sub(r"[^\w\-]", "", number or "")
        if not n:
            return {"found": False}
        names = [n] if not n.isdigit() else [f"#{n}", n]
        for name in names:
            data = self.gql(
                f"""query($q: String!) {{ orders(first: 1, query: $q) {{ nodes {{ {self.ORDER} {self.PHONES} }} }} }}""",
                {"q": f"name:{name}"},
            )
            nodes = (data.get("orders") or {}).get("nodes") or []
            if nodes:
                o = nodes[0]
                if chat_phone and any(same_number(chat_phone, p) for p in self.phones_of(o)):
                    return {"found": True, **self.describe(o)}
                return {"found": True, "matches_this_customer": False,
                        "note": "This order is under another number. Do not describe it; hand over to staff."}
        return {"found": False}
