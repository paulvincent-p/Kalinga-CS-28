"""Adapter that lets contract tests drive the real claim rules with plain dictionaries.

The same contract can be run against another implementation (for example an unreviewed
AI first draft kept in ai-slop/) by writing a module with the same record_claim()
function and setting CLAIM_IMPL. See tests/test_slop_contract.py.
"""
import tempfile
from datetime import date
from pathlib import Path

from app import create_app
from db import get_db
from models import ValidationError
from models.payout import PayoutClaim
from models.user import User, hash_password

_HASH = hash_password("Adapter@12345")


class ClaimRejected(Exception):
    """The claim broke a rule."""


def record_claim(*, beneficiary, schedule, existing_claims, claim_date, confirmed):
    """Record one claim using the real system. Returns {'amount_centavos': int}."""
    with tempfile.TemporaryDirectory() as tmp:
        app = create_app({"TESTING": True, "DATABASE": str(Path(tmp) / "adapter.db"),
                          "DATA_DIR": tmp, "CSRF_ENABLED": False, "SECRET_KEY": "adapter"})
        with app.app_context():
            db = get_db()
            for name in ("A", "B"):                          # barangay ids 1 and 2
                db.execute("INSERT INTO barangays (name) VALUES (?)", (name,))
            admin = User.insert({"username": "admin", "full_name": "Admin", "role": "admin"},
                                password_hash=_HASH)
            db.execute(
                """INSERT INTO beneficiaries (id, beneficiary_no, first_name, last_name,
                   birth_date, address, barangay_id, is_indigent, is_frail, has_no_pension,
                   validated_on, is_eligible, is_active, removal_reason, removal_date, created_at)
                   VALUES (?, ?, 'Test', 'Person', '1950-05-05', 'Purok 1', ?, 1, 1, 1,
                           '2026-01-10', ?, ?, ?, ?, '2025-01-01 00:00:00')""",
                (beneficiary["id"], f"SC-{beneficiary['id']:04d}", beneficiary["barangay_id"],
                 int(beneficiary["is_eligible"]), int(beneficiary["is_active"]),
                 "" if beneficiary["is_active"] else "Transferred residence",
                 "" if beneficiary["is_active"] else "2026-05-01"))
            db.execute(
                """INSERT INTO payout_schedules (id, barangay_id, period_label, payout_date,
                   monthly_rate_centavos, months_covered, amount_centavos, status)
                   VALUES (?, ?, '2026 Q4', '2026-12-01', ?, 3, ?, ?)""",
                (schedule["id"], schedule["barangay_id"], schedule["amount_centavos"] // 3,
                 schedule["amount_centavos"], schedule["status"]))
            for other in {c["beneficiary_id"] for c in existing_claims} - {beneficiary["id"]}:
                db.execute(                                     # someone else who already claimed
                    """INSERT INTO beneficiaries (id, beneficiary_no, first_name, last_name,
                       birth_date, address, barangay_id, is_indigent, is_frail, has_no_pension,
                       validated_on, is_eligible, is_active, created_at)
                       VALUES (?, ?, 'Other', 'Person', '1950-05-05', 'Purok 2', 1, 1, 1, 1,
                               '2026-01-10', 1, 1, '2025-01-01 00:00:00')""",
                    (other, f"SC-{other:04d}"))
            for old in existing_claims:
                db.execute(
                    "INSERT INTO payout_claims (beneficiary_id, payout_schedule_id, claim_date,"
                    " amount_centavos, recorded_by, id_presented) VALUES (?, ?, ?, ?, ?, 'PhilSys ID')",
                    (old["beneficiary_id"], old["schedule_id"], date.today().isoformat(),
                     schedule["amount_centavos"], admin))
            db.commit()
            form = {"claim_date": claim_date.isoformat(), "claimed_by": "self",
                    "id_presented": "PhilSys ID", "confirm": "1" if confirmed else ""}
            try:
                PayoutClaim.record(schedule["id"], beneficiary["id"], form, admin)
            except ValidationError as error:
                raise ClaimRejected("; ".join(error.errors.values())) from error
            return {"amount_centavos": schedule["amount_centavos"]}
