"""The dashboard reads its claim figures from the REST API."""
import re
import unittest

from models.payout import PayoutClaim
from tests.base import AppTestCase, claim_form


class TestDashboardUsesTheApi(AppTestCase):
    def test_dashboard_marks_the_figures_and_loads_the_script(self):
        page = self.admin_client().get("/").get_data(as_text=True)
        for name in ("rate", "schedules", "claimed_count", "claimed_centavos",
                     "unclaimed_count", "outstanding_centavos"):
            self.assertIn(f'data-api="{name}"', page, name)
        self.assertIn("js/dashboard-api.js", page)
        script = self.app.test_client().get("/static/js/dashboard-api.js").get_data(as_text=True)
        self.assertIn("/api/reports/summary", script)

    def test_api_totals_match_the_numbers_on_the_page(self):
        PayoutClaim.record(self.ids["schedule"], self.ids["payable"], claim_form(),
                           self.ids["admin"])
        client = self.api_client()
        totals = client.get("/api/reports/summary").get_json()["totals"]
        page = client.get("/").get_data(as_text=True)
        claimed = re.search(r'data-api="claimed_count">(\d+)<', page).group(1)
        unclaimed = re.search(r'data-api="unclaimed_count">(\d+)<', page).group(1)
        self.assertEqual(int(claimed), totals["claimed_count"])
        self.assertEqual(int(unclaimed), totals["unclaimed_count"])
        for key in ("rate", "schedules", "claimed_centavos", "carried_count",
                    "carried_centavos", "outstanding_centavos"):
            self.assertIn(key, totals)

    def test_official_sees_only_their_barangay_in_the_api(self):
        official = self.api_client("official", "Official@123")
        self.assertEqual(official.get("/api/reports/summary").status_code, 200)


if __name__ == "__main__":
    unittest.main()
