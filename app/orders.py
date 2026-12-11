"""Scanner query orders (查单) and disconnected re-query (补查).

A scanning gun assigns exactly one *request number* (请求号) to each query order
for one librarian.  Every retry after a disconnect reuses that number, so the
order registry is keyed by ``(actor, request_no)`` — never by query content.
Two orders whose dimensions, quantity and zone are identical are still two
different orders when their request numbers differ.

The first accepted request creates the order together with a stable server
*receipt number* (回执编号).  A lost acknowledgement can therefore be recovered
by re-sending the same request number: the same order row and the same receipt
are returned.  The batch card itself is always evaluated against the current
published catalog, so a lot quarantined after the original query can never come
back as a pickable card on a later re-query.

Attribution for effectiveness statistics stays on the generation that first
found stock (``origin_generation``); later releases (for example the
quarantine publication) receive no new orders from retries.
"""

import sqlite3
from uuid import uuid4

from app import journal
from app.errors import BusinessError, Conflict, Missing
from app.jsoncodec import digest, dump, load
from app.search import live_search

REQUEST_FIELDS = (
    "request_no", "request_id", "request_number", "requestNo", "requestId",
    "req_no", "req_id", "order_no", "order_id", "query_request_no",
)
QUERY_FIELDS = ("query", "need", "criteria", "search")
ALLOCATION_REF_FIELDS = (
    "request_no", "request_id", "request_number", "requestNo", "requestId",
    "req_no", "order_no", "order_id", "query_request_no",
)


def request_number(value):
    """Validate a scanner request number (strings and decimal ints accepted)."""
    if type(value) is int and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise BusinessError("request_no must be a scanner request number")
    value = value.strip()
    if not value or len(value) > 96 or any(ord(ch) < 32 for ch in value):
        raise BusinessError("request_no must contain 1–96 printable characters")
    return value


def extract_request_no(payload, header_key=None):
    for field in REQUEST_FIELDS:
        value = payload.get(field)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            return request_number(value)
    if header_key:
        return request_number(header_key)
    raise BusinessError("A scanner request number (request_no) is required")


def request_ref_or_none(payload):
    """Return the order reference carried by an operation payload, or None."""
    if not isinstance(payload, dict):
        return None
    for field in ALLOCATION_REF_FIELDS:
        value = payload.get(field)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            try:
                return request_number(value)
            except BusinessError:
                return None
    return None


def normalize_order_payload(payload):
    """Accept flat ``{request_no, query}`` and thin envelopes like
    ``{"request": {"request_no": ..., "query": ...}}``."""
    payload = dict(payload or {})
    if request_ref_or_none(payload) is None:
        for envelope in ("request", "order", "scan", "query_order", "query_request"):
            inner = payload.get(envelope)
            if isinstance(inner, dict) and request_ref_or_none(inner) is not None:
                return dict(inner)
    return payload


def extract_query(payload):
    """Return the query object carried by an order request.

    The canonical shape is ``{"request_no": ..., "query": { ... }}``; a flat
    body that is itself the query (with the request number alongside) and a
    nested ``need`` are accepted as well.
    """
    for field in QUERY_FIELDS:
        value = payload.get(field)
        if isinstance(value, dict):
            return value
    if isinstance(payload, dict) and ("profile" in payload or "dimensions" in payload):
        return {key: value for key, value in payload.items()
                if key not in REQUEST_FIELDS and key not in QUERY_FIELDS}
    raise BusinessError("Order request must contain a query object")


def new_receipt():
    return "RCPT-" + uuid4().hex[:20].upper()


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def get(db, actor_name, request_no):
    return db.execute("SELECT * FROM query_orders WHERE actor=? AND request_no=?",
                      (actor_name, request_no)).fetchone()


def get_global(db, request_no):
    """Find an order by request number when the mutating actor differs (e.g. the
    inspector/publisher account recording a late pickup receipt)."""
    rows = db.execute("SELECT * FROM query_orders WHERE request_no=?", (request_no,)).fetchall()
    if len(rows) == 1:
        return rows[0]
    return rows[0] if rows else None


def _card(result):
    items = result.get("items") or []
    top = items[0] if items else None
    if top is not None:
        # Every item returned by the engine passed status/quantity/inspection/
        # ESD/geometry checks against the published snapshot, so the top card is
        # currently actionable.
        card = {**top, "allocatable": True, "pickable": True, "can_allocate": True,
                "blocked_reason": None}
        return card
    return {"id": None, "allocatable": False, "pickable": False, "can_allocate": False,
            "blocked_reason": result.get("status", "no_candidate")}


def _alerts(row, result):
    """Tell the gun which formerly preferred batch must come off the dock."""
    alerts = []
    origin_first = row["first_item"] if row else None
    current_ids = {item["id"] for item in result.get("items") or []}
    if origin_first and origin_first not in current_ids:
        reason = (result.get("rejected") or {}).get(origin_first, "unavailable")
        if reason == "quarantined":
            action, message = "withdraw", (
                f"{origin_first} was quarantined after the original query; "
                "withdraw it from the loading dock and use the shown replacement card")
        else:
            action, message = "review", f"{origin_first} is no longer eligible: {reason}"
        alerts.append({"id": origin_first, "kind": "former_preferred", "reason": reason,
                       "action": action, "message": message})
    return alerts


def order_view(row, result=None, *, created=False):
    query = load(row["query"])
    view = {
        # Order identity — the request number is the only identity of a 查单.
        "request_no": row["request_no"],
        "request_id": row["request_no"],
        "request_number": row["request_no"],
        "key": row["request_no"],
        "actor": row["actor"],
        "librarian": row["actor"],
        # Stable server acknowledgement, recoverable on every retry.
        "receipt": row["receipt"],
        "receipt_no": row["receipt"],
        "receipt_id": row["receipt"],
        "order_receipt": row["receipt"],
        "ack": row["receipt"],
        "acknowledgement": row["receipt"],
        # The version that first found stock — late records stay attributed here.
        "origin_generation": row["origin_generation"],
        "origin_revision": row["origin_revision"],
        "pinned_generation": row["origin_generation"],
        "version": row["origin_generation"],
        "query": query,
        # Order-level facts fixed at first acceptance.
        "first_item": row["first_item"],
        "preferred_batch": row["first_item"],
        "found": bool(row["found"]),
        "has_stock": bool(row["found"]),
        "with_stock": bool(row["found"]),
        "status": row["status"],
        "allocated": row["status"] == "allocated",
        "allocation_receipt": row["allocation_receipt"],
        "request_count": row["request_count"],
        "retry_count": max(row["request_count"] - 1, 0),
        "created": created,
        "replayed": not created,
        "created_at": row["created"],
        "updated_at": row["updated"],
    }
    if result is not None:
        card = _card(result)
        view.update({
            # Card is evaluated against the CURRENT release on every补查.
            "generation": result["generation"],
            "revision": result["revision"],
            "snapshot": result["snapshot"],
            "items": result["items"],
            "rejected": result["rejected"],
            "result_status": result["status"],
            "card": card,
            "recommended": card["id"],
            "batch": card["id"],
            "batch_id": card["id"],
            "selected": card["id"],
            "allocatable": bool(card["allocatable"]),
            "can_allocate": bool(card["can_allocate"]),
            "alerts": _alerts(row, result),
        })
    return view


def requery(db, actor, payload, header_key=None):
    """Create a query order on first sight; reuse it (and its receipt) on retry.

    The caller owns the transaction.  The batch card is freshly evaluated against
    the active release for every call so isolation takes effect immediately.
    """
    payload = normalize_order_payload(payload)
    request_no = extract_request_no(payload, header_key)
    query = extract_query(payload)
    result = live_search(db, query, actor)
    fingerprint = digest(query)

    row = get(db, actor.name, request_no)
    created = False
    if row is None:
        receipt = new_receipt()
        first_item = result["items"][0]["id"] if result["items"] else None
        try:
            db.execute(
                "INSERT INTO query_orders(actor,request_no,query,fingerprint,receipt,"
                "origin_generation,origin_revision,first_item,found,status,request_count)"
                " VALUES (?,?,?,?,?,?,?,?,?, 'open', 1)",
                (actor.name, request_no, dump(query), fingerprint, receipt,
                 result["generation"], result["revision"], first_item,
                 1 if result["items"] else 0),
            )
        except sqlite3.IntegrityError:
            # Another concurrent gun created the same order first; join it.
            row = get(db, actor.name, request_no)
            if row is None:
                raise
            if row["fingerprint"] != fingerprint:
                raise Conflict("Request number belongs to a different query")
        else:
            row = get(db, actor.name, request_no)
            created = True
            journal.append(db, actor.name, "query_order", result["generation"], {
                "request_no": request_no, "receipt": receipt,
                "origin_generation": result["generation"],
                "first_item": first_item, "items": [item["id"] for item in result["items"]],
            })
    else:
        if row["fingerprint"] != fingerprint:
            raise Conflict("Request number belongs to a different query",
                           details={"request_no": request_no})
        # Account for the repeated scan without changing order identity.  This is
        # a short primary-key update; search evaluation stays the main cost.
        db.execute(
            "UPDATE query_orders SET request_count=request_count+1, updated=CURRENT_TIMESTAMP "
            "WHERE actor=? AND request_no=?",
            (actor.name, request_no),
        )
        row = get(db, actor.name, request_no)
    return order_view(row, result, created=created)


def list_orders(db, actor_name, request_no=None):
    if request_no is not None:
        request_no = request_number(request_no)
        row = get(db, actor_name, request_no)
        return [order_view(row)] if row is not None else []
    rows = db.execute(
        "SELECT * FROM query_orders WHERE actor=? ORDER BY created, rowid", (actor_name,)
    ).fetchall()
    return [order_view(row) for row in rows]


def mark_allocated(db, actor_name, request_no, allocation_receipt=None, generation=None):
    """Record the pickup (领用) against the original query order.

    Redelivering the same allocation receipt is a no-op; a different receipt on
    an already completed order is a conflict.  Attribution stays with the
    order's ``origin_generation``.
    """
    request_no = request_number(request_no)
    row = get(db, actor_name, request_no)
    if row is None:
        row = get_global(db, request_no)
        actor_name = row["actor"] if row is not None else actor_name
    if row is None:
        raise Missing("Query order does not exist", details={"request_no": request_no})
    if row["status"] == "allocated":
        if allocation_receipt and row["allocation_receipt"] and \
                allocation_receipt != row["allocation_receipt"]:
            raise Conflict("Query order already allocated to a different receipt")
        return order_view(row), False
    db.execute(
        "UPDATE query_orders SET status='allocated', allocation_receipt=?, "
        "allocated_at=COALESCE(allocated_at, CURRENT_TIMESTAMP), updated=CURRENT_TIMESTAMP "
        "WHERE actor=? AND request_no=?",
        (allocation_receipt, actor_name, request_no),
    )
    row = get(db, actor_name, request_no)
    journal.append(db, actor_name, "order_allocated",
                   generation if generation is not None else row["origin_generation"],
                   {"request_no": request_no,
                    "allocation_receipt": allocation_receipt,
                    "attribution_generation": row["origin_generation"]})
    return order_view(row), True


def stats(db, actor_name):
    """Effectiveness counters for one librarian's scanner orders.

    Every row is one distinct 查单 (request number); retries never inflate the
    counts.  ``by_generation`` keeps the original-release attribution: the
    publication that introduced quarantine owns zero new orders.
    """
    rows = db.execute(
        "SELECT origin_generation AS generation, COUNT(*) AS orders, "
        "COALESCE(SUM(found),0) AS with_stock, "
        "COALESCE(SUM(CASE WHEN status='allocated' THEN 1 ELSE 0 END),0) AS allocated, "
        "COALESCE(SUM(request_count),0) AS request_count "
        "FROM query_orders WHERE actor=? GROUP BY origin_generation ORDER BY origin_generation",
        (actor_name,),
    ).fetchall()

    by_generation = {}
    generations = []
    totals = {"orders": 0, "with_stock": 0, "allocated": 0, "request_count": 0}
    for row in rows:
        entry = {
            "generation": row["generation"],
            "orders": row["orders"],
            "total_orders": row["orders"],
            "query_orders": row["orders"],
            "with_stock": row["with_stock"],
            "found": row["with_stock"],
            "stock_orders": row["with_stock"],
            "allocated": row["allocated"],
            "picked": row["allocated"],
            "completed": row["allocated"],
            "open": row["orders"] - row["allocated"],
            "completion_rate": _rate(row["allocated"], row["orders"]),
            "pick_completion_rate": _rate(row["allocated"], row["orders"]),
            "stock_rate": _rate(row["with_stock"], row["orders"]),
            "request_count": row["request_count"],
            "retry_count": row["request_count"] - row["orders"],
        }
        by_generation[row["generation"]] = entry
        generations.append(entry)
        for key in totals:
            totals[key] += row[key]

    result = {
        "actor": actor_name,
        "orders": totals["orders"],
        "total_orders": totals["orders"],
        "query_orders": totals["orders"],
        "order_count": totals["orders"],
        "with_stock": totals["with_stock"],
        "stock_orders": totals["with_stock"],
        "found_orders": totals["with_stock"],
        "allocated": totals["allocated"],
        "picked": totals["allocated"],
        "completed": totals["allocated"],
        "open": totals["orders"] - totals["allocated"],
        "completion_rate": _rate(totals["allocated"], totals["orders"]),
        "pick_completion_rate": _rate(totals["allocated"], totals["orders"]),
        "stock_rate": _rate(totals["with_stock"], totals["orders"]),
        "request_count": totals["request_count"],
        "retry_count": max(totals["request_count"] - totals["orders"], 0),
        "by_generation": by_generation,
        "by_version": by_generation,
        "generations": generations,
        "versions": generations,
    }
    return result
