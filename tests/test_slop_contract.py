"""Contract tests for the claim-recording rules (used for the AI slop comparison).

Run against the real system (default):
    python -m unittest tests.test_slop_contract -v

Run against your unreviewed AI first draft kept in ai-slop/:
    1. Write ai-slop/claim_adapter.py with a record_claim() function that takes the same
       keyword arguments as tests/claim_adapter.py and raises any exception for a rule
       that is broken (it must return {"amount_centavos": int} for a valid claim).
    2. CLAIM_IMPL=ai_slop.claim_adapter python -m unittest tests.test_slop_contract -v
       (use a folder name that is a valid Python package name, for example ai_slop/)
Record which tests the first draft fails. That is your evidence for the comparison table.
"""
import importlib
import os
import unittest
from datetime import date, timedelta

impl = importlib.import_module(os.environ.get("CLAIM_IMPL", "tests.claim_adapter"))
record_claim = impl.record_claim

BENEFICIARY = {"id": 1, "barangay_id": 1, "is_eligible": True, "is_active": True}
SCHEDULE = {"id": 1, "barangay_id": 1, "status": "Ongoing", "amount_centavos": 300000}


def attempt(**overrides):
    args = {"beneficiary": dict(BENEFICIARY), "schedule": dict(SCHEDULE),
            "existing_claims": [], "claim_date": date.today(), "confirmed": True}
    args.update(overrides)
    return record_claim(**args)


class TestClaimContract(unittest.TestCase):
    def test_valid_claim_returns_the_schedule_amount(self):
        self.assertEqual(attempt()["amount_centavos"], 300000)

    def test_same_beneficiary_cannot_claim_twice(self):
        with self.assertRaises(Exception):
            attempt(existing_claims=[{"beneficiary_id": 1, "schedule_id": 1}])

    def test_a_claim_for_another_beneficiary_does_not_block(self):
        self.assertEqual(attempt(existing_claims=[{"beneficiary_id": 2, "schedule_id": 1}]
                                 )["amount_centavos"], 300000)

    def test_future_claim_date_is_rejected(self):
        with self.assertRaises(Exception):
            attempt(claim_date=date.today() + timedelta(days=1))

    def test_claim_needs_confirmation(self):
        with self.assertRaises(Exception):
            attempt(confirmed=False)

    def test_ineligible_beneficiary_is_rejected(self):
        with self.assertRaises(Exception):
            attempt(beneficiary={**BENEFICIARY, "is_eligible": False})

    def test_inactive_beneficiary_is_rejected(self):
        with self.assertRaises(Exception):
            attempt(beneficiary={**BENEFICIARY, "is_active": False})

    def test_other_barangay_is_rejected(self):
        with self.assertRaises(Exception):
            attempt(beneficiary={**BENEFICIARY, "barangay_id": 2})

    def test_cancelled_schedule_is_rejected(self):
        with self.assertRaises(Exception):
            attempt(schedule={**SCHEDULE, "status": "Cancelled"})


if __name__ == "__main__":
    unittest.main()
