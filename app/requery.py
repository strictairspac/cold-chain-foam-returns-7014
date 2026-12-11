"""Compatibility entry point for the disconnected re-query (补查) workflow.

The implementation lives in :mod:`app.orders`; this module exposes the same
building blocks under the task vocabulary used by scanner integrations.
"""

from app.orders import (
    ALLOCATION_REF_FIELDS,
    QUERY_FIELDS,
    REQUEST_FIELDS,
    extract_query,
    extract_request_no,
    get,
    get_global,
    list_orders,
    mark_allocated,
    new_receipt,
    order_view,
    request_number,
    requery,
    stats,
)

__all__ = [
    "requery", "stats", "list_orders", "mark_allocated", "order_view",
    "request_number", "extract_request_no", "extract_query", "new_receipt",
    "get", "get_global", "REQUEST_FIELDS", "QUERY_FIELDS", "ALLOCATION_REF_FIELDS",
]
