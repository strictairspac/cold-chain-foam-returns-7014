"""Scanner-gun adapter for query orders (查单) and re-queries (补查).

Thin vocabulary alias over :mod:`app.orders`; the canonical service surface is
``CatalogService.requery`` / ``CatalogService.order_stats``.
"""

from app import orders
from app.orders import (
    extract_query,
    extract_request_no,
    list_orders,
    mark_allocated,
    order_view,
    request_number,
    requery,
    stats,
)


def submit_scan(db, actor, payload, header_key=None):
    """Submit (or replay) one scanner query order."""
    return requery(db, actor, payload, header_key)


def scanner_stats(db, actor_name):
    return stats(db, actor_name)


__all__ = [
    "orders", "requery", "submit_scan", "stats", "scanner_stats", "list_orders",
    "mark_allocated", "order_view", "request_number", "extract_request_no",
    "extract_query",
]
