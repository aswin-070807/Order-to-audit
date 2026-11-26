import os
import tempfile
import unittest
from fastapi.testclient import TestClient

# Use a dedicated temporary database for isolated end-to-end benchmark testing
_tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db.close()
os.environ["ORDER_TO_AUDIT_DB"] = _tmp_db.name

from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402


class TestSection5Benchmark(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed_database(db_path=_tmp_db.name, reset=True)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(_tmp_db.name):
            os.remove(_tmp_db.name)

    def _login(self, username: str) -> dict:
        res = self.client.post("/api/auth/login", json={"username": username, "password": "pass123"})
        self.assertEqual(res.status_code, 200, res.text)
        token = res.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def test_full_section5_benchmark_end_to_end(self):
        prod_hdr = self._login("production")
        sales_a_hdr = self._login("salesman_a")
        sales_b_hdr = self._login("salesman_b")
        admin_hdr = self._login("admin")
        auditor_hdr = self._login("auditor")
        owner_hdr = self._login("owner")

        # Lookup master IDs
        items = {i["sku"]: i for i in self.client.get("/api/masters/items", headers=admin_hdr).json()["items"]}
        customers = {c["code"]: c for c in self.client.get("/api/masters/customers", headers=admin_hdr).json()["customers"]}
        suppliers = {s["code"]: s for s in self.client.get("/api/masters/suppliers", headers=admin_hdr).json()["suppliers"]}
        boms = self.client.get("/api/masters/boms", headers=prod_hdr).json()["boms"]
        murukku_bom = next(b for b in boms if "Murukku" in b["name"])

        # Step 1: Record purchase of 60 kg flour at Rs 45/kg
        r1 = self.client.post(
            "/api/production/purchases",
            headers=prod_hdr,
            json={
                "supplier_id": suppliers["SUP-01"]["id"],
                "lines": [{"item_id": items["RM-FLOUR"]["id"], "qty": 60, "unit": "kg", "rate_rupees": 45}],
            },
        )
        self.assertEqual(r1.status_code, 201, r1.text)
        self.assertEqual(r1.json()["total_amount_rupees"], 2700.0)

        # Step 2 & 3: Production run of Murukku 200g (40 kg flour, 10.5 L oil, 1.2 kg spice)
        # Actual output: 188 good packets, 6 pouches damaged, 9 cartons used
        # Testing unit conversion: 40000 g for flour -> 40 kg
        r2 = self.client.post(
            "/api/production/runs",
            headers=prod_hdr,
            json={
                "bom_id": murukku_bom["id"],
                "batches": 1,
                "raw_consumptions": [
                    {"item_id": items["RM-FLOUR"]["id"], "actual_qty": 40000, "unit": "g"},
                    {"item_id": items["RM-OIL"]["id"], "actual_qty": 10.5, "unit": "litre"},
                    {"item_id": items["RM-SPICE"]["id"], "actual_qty": 1.2, "unit": "kg"},
                ],
                "actual_good_packets": 188,
                "damaged_pouches": 6,
                "cartons_used": 9,
            },
        )
        self.assertEqual(r2.status_code, 201, r2.text)
        run_data = r2.json()
        self.assertEqual(run_data["expected_output_packets"], 200)
        self.assertEqual(run_data["actual_good_packets"], 188)
        self.assertEqual(run_data["yield_variance_pct"], -6.0)
        self.assertTrue(run_data["yield_flagged"])

        # Check stock after run
        items_after_run = {i["sku"]: i for i in self.client.get("/api/masters/items", headers=admin_hdr).json()["items"]}
        self.assertEqual(items_after_run["RM-FLOUR"]["current_stock"], 120.0)
        self.assertEqual(items_after_run["RM-OIL"]["current_stock"], 19.5)
        self.assertEqual(items_after_run["PKG-POUCH-200"]["current_stock"], 306.0)
        self.assertEqual(items_after_run["FG-MURUKKU-200"]["current_stock"], 238.0)

        # Verify oil consumption variance (+5%, flagged)
        runs = self.client.get("/api/production/runs", headers=prod_hdr).json()["runs"]
        oil_cons = next(c for c in runs[0]["consumptions"] if c["sku"] == "RM-OIL")
        self.assertEqual(oil_cons["variance_pct"], 5.0)
        self.assertEqual(oil_cons["is_flagged"], 1)

        # Step 4: Salesman A places order for Retailer A (TN): 150 packets
        r4 = self.client.post(
            "/api/sales/orders",
            headers=sales_a_hdr,
            json={
                "customer_id": customers["CUST-01"]["id"],
                "client_offline_id": "offline-test-001",
                "lines": [{"item_id": items["FG-MURUKKU-200"]["id"], "qty_packets": 150}],
            },
        )
        self.assertEqual(r4.status_code, 201, r4.text)
        order_a_id = r4.json()["id"]

        # Verify offline idempotency (re-sending same client_offline_id deduplicates)
        r4_dup = self.client.post(
            "/api/sales/orders",
            headers=sales_a_hdr,
            json={
                "customer_id": customers["CUST-01"]["id"],
                "client_offline_id": "offline-test-001",
                "lines": [{"item_id": items["FG-MURUKKU-200"]["id"], "qty_packets": 150}],
            },
        )
        self.assertTrue(r4_dup.json()["deduplicated"])

        # Step 5: Admin approves, raises GST invoice (CGST + SGST), records dispatch
        self.assertEqual(
            self.client.post(f"/api/sales/orders/{order_a_id}/approve", headers=admin_hdr, json={"action": "approve"}).status_code,
            200,
        )
        inv_res = self.client.post(f"/api/sales/orders/{order_a_id}/invoice", headers=admin_hdr)
        self.assertEqual(inv_res.status_code, 201, inv_res.text)
        inv_data = inv_res.json()
        self.assertEqual(inv_data["taxable_rupees"], 7500.0)
        self.assertEqual(inv_data["cgst_rupees"], 187.5)
        self.assertEqual(inv_data["sgst_rupees"], 187.5)
        self.assertEqual(inv_data["igst_rupees"], 0.0)
        self.assertEqual(inv_data["total_amount_rupees"], 7875.0)

        # Dispatch
        disp = self.client.post(f"/api/sales/invoices/{inv_data['id']}/dispatch", headers=admin_hdr)
        self.assertEqual(disp.status_code, 200)

        # Finished goods after dispatch: 238 - 150 = 88 packets
        items_after_disp = {i["sku"]: i for i in self.client.get("/api/masters/items", headers=admin_hdr).json()["items"]}
        self.assertEqual(items_after_disp["FG-MURUKKU-200"]["current_stock"], 88.0)

        # Step 6: Salesman B places order for Distributor B (Karnataka): 120 packets -> shortage of 32 packets flagged
        r6 = self.client.post(
            "/api/sales/orders",
            headers=sales_b_hdr,
            json={
                "customer_id": customers["CUST-02"]["id"],
                "lines": [{"item_id": items["FG-MURUKKU-200"]["id"], "qty_packets": 120}],
            },
        )
        self.assertEqual(r6.status_code, 201)
        self.assertEqual(r6.json()["shortages"][0]["shortage"], 32)
        order_b_id = r6.json()["id"]

        # Admin cannot approve Order B due to insufficient stock
        r6_app = self.client.post(f"/api/sales/orders/{order_b_id}/approve", headers=admin_hdr, json={"action": "approve"})
        self.assertEqual(r6_app.status_code, 400)
        self.assertIn("shortage 32", r6_app.json()["detail"].lower())

        # Step 7: Record payment of Rs 4,000 from Retailer A -> Outstanding Rs 3,875
        pay_res = self.client.post(
            f"/api/sales/invoices/{inv_data['id']}/payments",
            headers=admin_hdr,
            json={"amount_rupees": 4000, "payment_mode": "upi"},
        )
        self.assertEqual(pay_res.status_code, 201)
        self.assertEqual(pay_res.json()["outstanding_rupees"], 3875.0)

        # Step 8: Add labour Rs 1,200 and gas/power Rs 600 -> Cost per packet
        oh_res = self.client.patch(
            f"/api/production/runs/{run_data['id']}/overheads",
            headers=prod_hdr,
            json={"labour_cost_rupees": 1200, "overhead_cost_rupees": 600},
        )
        self.assertEqual(oh_res.status_code, 200)
        # Integer-paisa WAC: Flour (420000+270000)/160 = 4313 paisa (Rs 43.13/kg) -> 40*43.13 = Rs 1725.20
        # Total = 1725.20 + 1470 + 240 + 485 + 135 + 1800 = Rs 5855.20 -> / 188 = Rs 31.14/packet
        self.assertEqual(oh_res.json()["total_cost_rupees"], 5855.2)
        self.assertEqual(oh_res.json()["cost_per_packet_rupees"], 31.14)

        # Step 9: Auditor pulls monthly reports & exports (and verify RBAC blocks auditor mutations)
        rb_block = self.client.post(
            "/api/sales/orders",
            headers=auditor_hdr,
            json={"customer_id": customers["CUST-01"]["id"], "lines": [{"item_id": items["FG-MURUKKU-200"]["id"], "qty_packets": 1}]},
        )
        self.assertEqual(rb_block.status_code, 403)

        audit = self.client.get("/api/reports/audit-bundle", headers=auditor_hdr)
        self.assertEqual(audit.status_code, 200)
        bundle = audit.json()
        self.assertEqual(len(bundle["sales_register"]), 1)
        self.assertEqual(len(bundle["purchase_register"]), 1)
        self.assertEqual(len(bundle["production_report"]), 1)
        self.assertEqual(bundle["outstanding_ageing"][0]["total_outstanding_rupees"], 3875.0)

        # Verify PDF, Excel, CSV, and Tally XML exports
        self.assertEqual(self.client.get(f"/api/sales/invoices/{inv_data['id']}/pdf", headers=admin_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/reports/export/xlsx", headers=auditor_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/reports/export/pdf", headers=auditor_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/reports/export/csv?report=stock_ledger", headers=auditor_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/reports/export/tally-xml", headers=auditor_hdr).status_code, 200)
        self.assertEqual(self.client.get("/api/reports/owner-dashboard", headers=owner_hdr).status_code, 200)


if __name__ == "__main__":
    unittest.main()
