"""End-to-end scenario for scanner 查单 (query orders) and disconnected 补查.

Covers the acceptance narrative:
* one request number per librarian order, reused across every retry;
* retries never inflate the distinct-order statistics (4 orders, not 20);
* the original server receipt is recoverable;
* identical content with a different request number is a different order;
* after FM-31 is quarantined the re-query card is the single eligible FM-32
  and FM-31 can never return as a pickable card;
* 8 guns x 16 retries = 128 concurrent calls with P95 <= 300 ms;
* late allocation redelivery is idempotent and stays attributed to the
  generation that first found stock (three of the original four orders picked,
  zero new orders on the post-quarantine generation).
"""

import http.client
import json
import math
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Thread

from app.access import Actor
from app.domain.contracts import DEMOS
from app.errors import Conflict
from app.http_api import create_server
from tests.support import CatalogCase, PUBLISHER, VIEWER

QUERY = DEMOS[0][0]  # optic-50 / 50x35x20 / qty 4 / north / ESD required / day 16
NOS = ["SCAN-ORDER-01", "SCAN-ORDER-02", "SCAN-ORDER-03", "SCAN-ORDER-04"]
NO_THIRD = NOS[2]

VIEW_TOKEN = "scenario-viewer-token-local-0001"
PUBLISH_TOKEN = "scenario-publisher-token-local-0002"


def p95_ms(latencies_seconds):
    ordered = sorted(latencies_seconds)
    index = min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index] * 1000.0


class RequeryScenarioTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.generation = self.seed()  # generation 1: FM-31 preferred, FM-32 compatible

    def open_four_orders(self):
        return [self.catalog.requery(VIEWER, {"request_no": no, "query": QUERY}) for no in NOS]

    def test_four_orders_all_found_with_stable_receipts(self):
        views = self.open_four_orders()
        self.assertEqual([view["request_no"] for view in views], NOS)
        for view in views:
            self.assertEqual([item["id"] for item in view["items"]], ["FM-31", "FM-32"])
            self.assertEqual(view["first_item"], "FM-31")
            self.assertTrue(view["receipt"].startswith("RCPT-"))
            self.assertTrue(view["card"]["allocatable"])
            self.assertEqual(view["card"]["id"], "FM-31")
        receipts = {view["receipt"] for view in views}
        self.assertEqual(len(receipts), 4)

        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual(stats["orders"], 4)
        self.assertEqual(stats["with_stock"], 4)
        self.assertEqual(stats["allocated"], 0)
        self.assertEqual(stats["completion_rate"], 0.0)
        self.assertEqual(stats["by_generation"][self.generation]["orders"], 4)

    def test_sixteen_retries_do_not_add_orders_and_recover_original_receipt(self):
        views = self.open_four_orders()
        original_receipt = views[2]["receipt"]

        for _ in range(16):
            replay = self.catalog.requery(VIEWER, {"request_no": NO_THIRD, "query": QUERY})
            self.assertEqual(replay["request_no"], NO_THIRD)
            self.assertEqual(replay["receipt"], original_receipt)
            self.assertTrue(replay["replayed"])

        stats = self.catalog.order_stats(VIEWER)
        # The buggy implementation counted the 16 retries as 16 new orders: 4 + 16 = 20.
        self.assertEqual(stats["orders"], 4)
        self.assertEqual(stats["with_stock"], 4)
        self.assertEqual(stats["request_count"], 4 + 16)
        self.assertEqual(stats["retry_count"], 16)
        rows = self.catalog.store.connect().execute(
            "SELECT COUNT(*) AS n FROM query_orders WHERE actor=?", (VIEWER.name,)).fetchone()
        self.assertEqual(rows["n"], 4)

    def test_identical_content_with_different_request_numbers_are_distinct_orders(self):
        first = self.catalog.requery(VIEWER, {"request_no": "DUP-A", "query": QUERY})
        second = self.catalog.requery(VIEWER, {"request_no": "DUP-B", "query": dict(QUERY)})
        self.assertNotEqual(first["receipt"], second["receipt"])
        # Same content, same request number -> the same order, not a second one.
        again = self.catalog.requery(VIEWER, {"request_no": "DUP-A", "query": dict(QUERY)})
        self.assertEqual(again["receipt"], first["receipt"])
        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual(stats["orders"], 2)

    def test_same_request_number_with_different_content_conflicts(self):
        self.catalog.requery(VIEWER, {"request_no": "KEY-1", "query": QUERY})
        with self.assertRaises(Conflict):
            self.catalog.requery(VIEWER, {"request_no": "KEY-1",
                                          "query": {**QUERY, "quantity": 99}})

    def test_quarantine_card_is_fm32_only_and_fm31_is_never_pickable(self):
        views = self.open_four_orders()
        receipt3 = views[2]["receipt"]

        # Re-queries before isolation is effective still show the preferred FM-31 card.
        before = self.catalog.requery(VIEWER, {"request_no": NO_THIRD, "query": QUERY})
        self.assertEqual(before["card"]["id"], "FM-31")
        self.assertTrue(before["card"]["allocatable"])

        # Inspector tears FM-31 on the loading dock and quarantines it.
        quarantined = self.catalog.edit(PUBLISHER, "operate", {
            "command": "quarantine_lot",
            "expected_generation": self.generation,
            "payload": {"id": "FM-31", "revision": 1, "reason": "Torn foam edge on dock"},
        }, "quarantine-fm31")
        new_generation = quarantined["generation"]
        self.assertEqual(new_generation, self.generation + 1)

        after = self.catalog.requery(VIEWER, {"request_no": NO_THIRD, "query": QUERY})
        self.assertEqual(after["receipt"], receipt3)  # original acknowledgement recovered
        self.assertEqual([item["id"] for item in after["items"]], ["FM-32"])
        # The scanner shows exactly one batch card: FM-32, and it can be picked now.
        self.assertEqual(after["card"]["id"], "FM-32")
        self.assertIs(after["card"]["allocatable"], True)
        self.assertIs(after["card"]["can_allocate"], True)
        self.assertEqual(after["recommended"], "FM-32")
        self.assertNotIn("FM-31", [item["id"] for item in after["items"]])
        self.assertEqual(after["rejected"]["FM-31"], "quarantined")
        # The card also names the dock batch that must be withdrawn.
        alert = next(alert for alert in after["alerts"] if alert["id"] == "FM-31")
        self.assertEqual(alert["action"], "withdraw")
        self.assertEqual(alert["reason"], "quarantined")

        # Every later re-query keeps the invariant: FM-31 never returns pickable.
        for _ in range(5):
            replay = self.catalog.requery(VIEWER, {"request_no": NO_THIRD, "query": QUERY})
            self.assertEqual([item["id"] for item in replay["items"]], ["FM-32"])
            self.assertNotIn("FM-31", [item["id"] for item in replay["items"]])

    def test_128_concurrent_requeries_p95_under_300ms_share_one_receipt(self):
        views = self.open_four_orders()
        receipt3 = views[2]["receipt"]
        self.catalog.edit(PUBLISHER, "operate", {
            "command": "quarantine_lot", "expected_generation": self.generation,
            "payload": {"id": "FM-31", "revision": 1, "reason": "Torn edge"},
        }, "quarantine-before-burst")

        latencies = []
        receipts = []
        cards = []
        gate = Barrier(8)

        def gun(_gun_index):
            gate.wait(timeout=5)  # eight guns fire together
            for _ in range(16):  # 16补查 per gun -> 128 total
                started = time.perf_counter()
                result = self.catalog.requery(VIEWER, {"request_no": NO_THIRD, "query": QUERY})
                latencies.append(time.perf_counter() - started)
                receipts.append(result["receipt"])
                cards.append(result["card"]["id"])

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(gun, range(8)))

        self.assertEqual(len(latencies), 128)
        self.assertEqual(set(receipts), {receipt3})
        self.assertEqual(set(cards), {"FM-32"})
        p95 = p95_ms(latencies)
        self.assertLessEqual(p95, 300.0, f"P95 requery latency was {p95:.1f} ms")
        # One order row only, with 1 (create) + 128 (burst) + earlier calls accounted.
        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual(stats["orders"], 4)
        third = self.catalog.order_list(VIEWER, NO_THIRD)["orders"][0]
        self.assertEqual(third["receipt"], receipt3)
        self.assertEqual(third["request_count"], 1 + 128)

    def test_late_allocation_redelivery_and_version_attribution(self):
        views = self.open_four_orders()
        # Two orders were already picked before the incident.
        self.catalog.record_order_allocation(VIEWER, NOS[0], "PICK-RECEIPT-01")
        self.catalog.record_order_allocation(VIEWER, NOS[1], "PICK-RECEIPT-02")
        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual((stats["allocated"], stats["completion_rate"]), (2, 0.5))
        # The buggy denominator (20 fake orders) would have made the rate 10%.
        self.assertAlmostEqual(2 / 20, 0.1)

        # Quarantine publishes generation 2 (the "new version").
        new_generation = self.catalog.edit(PUBLISHER, "operate", {
            "command": "quarantine_lot", "expected_generation": self.generation,
            "payload": {"id": "FM-31", "revision": 1, "reason": "Torn edge"},
        }, "quarantine-for-attribution")["generation"]
        self.assertEqual(new_generation, self.generation + 1)

        # The fourth order's pickup receipt arrives late and is re-sent once.
        allocation = {"request_no": NOS[3], "id": "FM-32", "revision": 1,
                      "need": QUERY, "receipt": "PICK-RECEIPT-04"}
        first = self.catalog.allocate_order(VIEWER, allocation, key="pick-04-delivery")
        redelivered = self.catalog.allocate_order(VIEWER, allocation, key="pick-04-delivery")
        self.assertEqual(first, redelivered)  # same stored receipt/response
        self.assertEqual(first["response"]["id"], "FM-32")
        self.assertEqual(first["response"]["quantity"], 4)  # 8 - 4, exactly once

        # Inventory was deducted only once despite the redelivery.
        live = self.catalog.search(VIEWER, QUERY)
        fm32 = next(item for item in live["items"] if item["id"] == "FM-32")
        self.assertEqual(fm32["remaining"], 4)

        order4 = self.catalog.order_list(VIEWER, NOS[3])["orders"][0]
        self.assertTrue(order4["allocated"])
        self.assertEqual(order4["allocation_receipt"], "PICK-RECEIPT-04")
        # Late pickup stays attributed to the generation that first found stock.
        self.assertEqual(order4["origin_generation"], self.generation)

        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual(stats["orders"], 4)
        self.assertEqual(stats["with_stock"], 4)
        self.assertEqual(stats["allocated"], 3)
        self.assertEqual(stats["completion_rate"], 0.75)
        old_version = stats["by_generation"][self.generation]
        self.assertEqual((old_version["orders"], old_version["with_stock"],
                          old_version["allocated"]), (4, 4, 3))
        # The post-quarantine "new version" owns zero query orders.
        new_version_rows = self.catalog.store.connect().execute(
            "SELECT COUNT(*) AS n FROM query_orders WHERE origin_generation=?",
            (new_generation,)).fetchone()
        self.assertEqual(new_version_rows["n"], 0)
        self.assertEqual([entry["generation"] for entry in stats["generations"]],
                         [self.generation])

        events = self.catalog.events(PUBLISHER, after=0)
        self.assertEqual([e["action"] for e in events].count("order_allocate"), 1)

    def test_operate_allocate_correlates_order_with_request_number(self):
        self.open_four_orders()
        body = {
            "command": "allocate_foam",
            "expected_generation": self.generation,
            "payload": {"id": "FM-31", "revision": 1, "request_no": NOS[0],
                        "need": QUERY, "receipt": "SHIP-CORR-1"},
        }
        first = self.catalog.edit(VIEWER, "operate", body, "corr-allocate-key")
        second = self.catalog.edit(VIEWER, "operate", body, "corr-allocate-key")
        self.assertEqual(first, second)
        order1 = self.catalog.order_list(VIEWER, NOS[0])["orders"][0]
        self.assertTrue(order1["allocated"])
        self.assertEqual(order1["allocation_receipt"], "SHIP-CORR-1")
        stats = self.catalog.order_stats(VIEWER)
        self.assertEqual(stats["allocated"], 1)


class RequeryHttpTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.server = create_server(("127.0.0.1", 0), self.catalog, {
            VIEW_TOKEN: VIEWER,
            PUBLISH_TOKEN: PUBLISHER,
        })
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.generation = self.seed()

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, verb, path, token=VIEW_TOKEN, body=None, headers=None):
        extra = {"Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            extra["Content-Type"] = "application/json"
        extra.update(headers or {})
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request(verb, path, json.dumps(body) if body is not None else None, extra)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_http_requery_receipt_recovery_card_switch_and_stats(self):
        status, first = self.request("POST", "/v1/query-orders",
                                     body={"request_no": "HTTP-001", "query": QUERY})
        self.assertEqual(status, 200)
        self.assertEqual(first["card"]["id"], "FM-31")
        receipt = first["receipt"]

        status, replay = self.request("POST", "/v1/requery",
                                      body={"request_no": "HTTP-001", "query": QUERY})
        self.assertEqual(status, 200)
        self.assertEqual(replay["receipt"], receipt)

        # The Idempotency-Key header can carry the request number for gun clients
        # that only send the query body.
        status, header_order = self.request("POST", "/v1/orders",
                                            body={"query": QUERY},
                                            headers={"Idempotency-Key": "HTTP-HEADER-002"})
        self.assertEqual(status, 200)
        self.assertEqual(header_order["request_no"], "HTTP-HEADER-002")
        status, header_replay = self.request("POST", "/v1/orders",
                                             body={"query": QUERY},
                                             headers={"Idempotency-Key": "HTTP-HEADER-002"})
        self.assertEqual(header_replay["receipt"], header_order["receipt"])

        status, _ = self.request("POST", "/v1/operate", token=PUBLISH_TOKEN,
                                  body={"command": "quarantine_lot",
                                        "expected_generation": self.generation,
                                        "payload": {"id": "FM-31", "revision": 1,
                                                    "reason": "Torn edge"}},
                                  headers={"Idempotency-Key": "http-quarantine"})
        self.assertEqual(status, 200)

        status, card = self.request("POST", "/v1/query-orders",
                                    body={"request_no": "HTTP-001", "query": QUERY})
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in card["items"]], ["FM-32"])
        self.assertTrue(card["card"]["allocatable"])

        status, stats = self.request("GET", "/v1/query-orders/stats")
        self.assertEqual(status, 200)
        self.assertEqual(stats["orders"], 2)
        self.assertEqual(stats["with_stock"], 2)

        status, receipt_mark = self.request("POST", "/v1/order-receipt",
                                            body={"request_no": "HTTP-HEADER-002",
                                                  "allocation_receipt": "PICK-HTTP-2"})
        self.assertEqual(status, 200)
        self.assertIs(receipt_mark["recorded"], True)
        self.assertTrue(receipt_mark["order"]["allocated"])
        status, stats = self.request("GET", "/v1/query-orders/stats")
        self.assertEqual(stats["allocated"], 1)

        status, listing = self.request("GET", "/v1/query-orders?request_no=HTTP-001")
        self.assertEqual(status, 200)
        self.assertEqual(listing["orders"][0]["receipt"], receipt)

    def test_http_requery_requires_authentication(self):
        status, _ = self.request("POST", "/v1/query-orders", token=None,
                                 body={"request_no": "X", "query": QUERY})
        self.assertEqual(status, 401)


class RequeryCliTests(CatalogCase):
    def run_cli(self, *args, input_json=None):
        return subprocess.run([sys.executable, "-m", "app", "--db", str(self.database),
                               "--role", "viewer", "--actor", VIEWER.name, *args],
                              input=json.dumps(input_json) if input_json is not None else None,
                              capture_output=True, text=True, timeout=15)

    def test_cli_requery_and_order_stats(self):
        self.seed()
        payload = {"request_no": "CLI-001", "query": QUERY}
        first = self.run_cli("requery", "-", input_json=payload)
        self.assertEqual(first.returncode, 0, first.stderr)
        first_view = json.loads(first.stdout)
        self.assertEqual(first_view["card"]["id"], "FM-31")
        replay = self.run_cli("requery", "-", input_json=payload)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        replay_view = json.loads(replay.stdout)
        self.assertEqual(replay_view["receipt"], first_view["receipt"])

        stats = self.run_cli("order-stats")
        self.assertEqual(stats.returncode, 0, stats.stderr)
        body = json.loads(stats.stdout)
        self.assertEqual(body["orders"], 1)
        self.assertEqual(body["with_stock"], 1)
