from app import deltas, feedback, inventory, journal, observability, orders, policies, release_checks, releases
from app.access import Actor
from app.db import Store
from app.domain.contracts import COMMANDS, DEMOS, OTHER_POLICY, POLICY, PROFILE, RECORDS
from app.errors import BusinessError, Missing
from app.jsoncodec import integer, object_value
import platform
from app.mutations import operate
from app.search import live_search


class CatalogService:
    def __init__(self, database):
        self.store = Store(database)
        self.store.initialize()

    def seed(self):
        with self.store.transaction(write=True) as db:
            current = releases.active(db)
            if current is not None:
                return {"created": False, **current}
            inventory.ingest(db, [{"id": row["id"], "sequence": 1, "record": row} for row in RECORDS])
            revision = policies.stage(db, POLICY, "seed")["revision"]
            alternate = policies.stage(db, OTHER_POLICY, "seed")["revision"]
            release = releases.publish(db, revision, 0, "seed", "seed")
            journal.append(db, "seed", "seed", release["generation"], {"alternate_revision": alternate})
            return {"created": True, **release}

    def profile(self):
        return {**PROFILE, "operations": COMMANDS, "sample_queries": [item[0] for item in DEMOS]}

    def status(self):
        mode = self.store.check()
        with self.store.transaction() as db:
            release = releases.active(db)
        return {"status": "ok", "python": platform.python_version(), "journal_mode": mode, "generation": release["generation"] if release else 0}

    def info(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return {"current": releases.active(db), "policies": policies.inventory(db),
                    "releases": releases.all_releases(db), "input_high_water": inventory.change_number(db)}

    def search(self, actor, query, observe=False):
        actor.require("search")
        if type(observe) is not bool:
            raise BusinessError("observe must be boolean")
        with self.store.transaction(write=observe) as db:
            result = live_search(db, query, actor)
            if observe:
                result["impression_id"] = feedback.expose(db, actor.name, result["generation"], result)
            return result

    def preview(self, actor, payload):
        actor.require("preview")
        with self.store.transaction() as db:
            return release_checks.preview(db, actor, payload)

    def deltas(self, actor, after=0, ceiling=None, limit=25):
        actor.require("preview")
        with self.store.transaction() as db:
            return deltas.changes_page(db, after, ceiling, limit)

    def events(self, actor, after=0):
        actor.require("audit")
        with self.store.transaction() as db:
            return journal.recent(db, after)

    def measurements(self, actor, generation):
        actor.require("audit")
        with self.store.transaction() as db:
            return observability.measurements(db, generation)

    def add_feedback(self, actor, payload):
        actor.require("feedback")
        with self.store.transaction(write=True) as db:
            return feedback.record(db, actor.name, payload)

    def edit(self, actor, action, body, key):
        actor.require("publish" if action in {"publish", "rollback"} else
                      "workflow" if action == "operate" else "edit")
        body = object_value(body)
        with self.store.transaction(write=True) as db:
            def apply():
                if action == "ingest":
                    output = inventory.ingest(db, body.get("events"))
                elif action == "stage":
                    output = policies.stage(db, body.get("policy"), actor.name)
                elif action == "publish":
                    output = release_checks.publish(db, actor, body)
                elif action == "rollback":
                    current = releases.require_generation(db, body.get("expected_generation"))
                    if current is None:
                        raise BusinessError("No publication to roll back")
                    output = releases.publish(db, current["revision"], current["generation"], actor.name,
                                              "rollback", integer(body.get("target_generation"), "target_generation", 1))
                elif action == "operate":
                    output = operate(db, actor, body.get("command"), body.get("payload", {}),
                                     body.get("expected_generation"))
                    if body.get("command") == "allocate_foam":
                        ref = orders.request_ref_or_none(body.get("payload", {}))
                        if ref is not None:
                            orders.mark_allocated(
                                db, actor.name, ref,
                                (body.get("payload", {}) or {}).get("receipt"),
                                output.get("generation"))
                else:
                    raise BusinessError("Unknown change operation")
                current = releases.active(db)
                journal.append(db, actor.name, action, current["generation"] if current else None,
                               {"result": {name: item for name, item in output.items() if name != "response"}})
                return output
            return journal.once(db, actor.name, key, action, body, apply)

    def requery(self, actor, payload, key=None):
        """Submit a scanner query order or replay a disconnected re-query.

        The request number is the order identity; retries return the original
        receipt while the card is recomputed against the live catalog.
        """
        actor.require("search")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            return orders.requery(db, actor, body, key)

    def submit_query_order(self, actor, request_no, query):
        return self.requery(actor, {"request_no": request_no, "query": query})

    def create_query_order(self, actor, request_no, query):
        return self.submit_query_order(actor, request_no, query)

    def query_order(self, actor, request_no, query=None):
        if query is None:
            row = self.order_list(actor, request_no)
            return row[0] if row else None
        return self.requery(actor, {"request_no": request_no, "query": query})

    def rescan(self, actor, payload, key=None):
        return self.requery(actor, payload, key)

    def order_list(self, actor, request_no=None):
        actor.require("search")
        with self.store.transaction() as db:
            return {"orders": orders.list_orders(db, actor.name, request_no)}

    def get_order(self, actor, request_no):
        actor.require("search")
        with self.store.transaction() as db:
            rows = orders.list_orders(db, actor.name, request_no)
            if not rows:
                raise Missing("Query order does not exist", details={"request_no": request_no})
            return rows[0]

    def list_query_orders(self, actor, request_no=None):
        return self.order_list(actor, request_no)["orders"]

    def order_stats(self, actor, actor_name=None):
        actor.require("search")
        with self.store.transaction() as db:
            return orders.stats(db, actor_name or actor.name)

    def orders_stats(self, actor, actor_name=None):
        return self.order_stats(actor, actor_name)

    def record_order_allocation(self, actor, request_no, allocation_receipt=None):
        actor.require("workflow")
        with self.store.transaction(write=True) as db:
            view, changed = orders.mark_allocated(db, actor.name, request_no, allocation_receipt)
            return {"order": view, "recorded": changed}

    def allocate_order(self, actor, payload, key=None):
        """Fulfil one query order with an allocate_foam operation and mark it.

        The allocation receipt (or the supplied idempotency key) makes a
        redelivered 领用回执 apply exactly once; the order keeps attributing the
        pickup to the generation that originally found stock.
        """
        actor.require("workflow")
        body = object_value(payload)
        body = orders.normalize_order_payload(body)
        request_no = orders.extract_request_no(body)
        with self.store.transaction(write=True) as db:
            order_row = orders.get(db, actor.name, request_no) or orders.get_global(db, request_no)
            if order_row is None:
                raise Missing("Query order does not exist", details={"request_no": request_no})
            current = releases.active(db)
            expected = body.get("expected_generation")
            if expected is None:
                expected = current["generation"] if current else 0
            op_payload = {name: body[name] for name in ("id", "revision", "need", "receipt")
                          if name in body}
            allocation_receipt = op_payload.get("receipt")
            idem_key = key or f"order-alloc:{request_no}:{allocation_receipt or 'receipt'}"

            def apply():
                output = operate(db, actor, "allocate_foam", op_payload, expected)
                orders.mark_allocated(db, order_row["actor"], request_no,
                                      allocation_receipt, output.get("generation"))
                active = releases.active(db)
                journal.append(db, actor.name, "order_allocate",
                               active["generation"] if active else None,
                               {"request_no": request_no,
                                "allocation_receipt": allocation_receipt,
                                "result": {name: item for name, item in output.items()
                                           if name != "response"}})
                return output

            return journal.once(db, actor.name, idem_key, "order_allocate",
                                {"request_no": request_no, **op_payload}, apply)

    def demo(self):
        self.seed()
        actor = Actor("demo-viewer", "viewer")
        examples = []
        for query, expected in DEMOS:
            result = self.search(actor, query)
            actual = result["items"][0]["id"] if result["items"] else None
            examples.append({"query": query, "expected": expected, "actual": actual,
                             "pass": actual == expected, "generation": result["generation"]})
        return {"project": PROFILE["title"], "examples": examples,
                "passed": sum(example["pass"] for example in examples)}
