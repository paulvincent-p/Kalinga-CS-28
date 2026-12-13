"""Email notices through an email provider's HTTPS API (Brevo or Resend).

Only HTTPS is used, so it also works on Render's free plan, which blocks SMTP ports.
Choose the provider with EMAIL_PROVIDER ("brevo" or "resend"). When it is not set,
Brevo is used if BREVO_API_KEY exists, otherwise Resend. With no key the service is
Inactive: nothing is sent and nothing breaks.

Brevo   https://developers.brevo.com/docs/send-a-transactional-email  (free: 300 a day)
Resend  https://resend.com/docs  (free: 100 a day, needs a verified domain for outsiders)
"""
import os

import requests

from models.beneficiary import Beneficiary
from models.user import User


class EmailServiceError(Exception):
    """The email service refused or could not send a message."""


class EmailProvider:
    """Base class. Each provider overrides _deliver() (polymorphism)."""

    name = "email"
    key_variable = ""            # which environment variable holds the key
    MAX_RECIPIENTS = 50

    def __init__(self, api_key=None, sender=None, sender_name=None):
        self.__api_key = api_key if api_key is not None else os.environ.get(self.key_variable, "")
        self._sender = sender if sender is not None else self._default_sender()
        self._sender_name = sender_name or os.environ.get("EMAIL_FROM_NAME", "Pension Payout Tracker")

    def _default_sender(self):
        return os.environ.get("EMAIL_FROM", "")

    @property
    def _key(self):
        """Protected read access for subclasses. The key itself stays private."""
        return self.__api_key

    @property
    def enabled(self):
        return bool(self.__api_key and self._sender)

    def describe(self):
        """Facts for the admin test page. Never includes the key."""
        if not self.__api_key:
            hint = f"Set {self.key_variable} to switch email on."
        elif not self._sender:
            hint = "Set EMAIL_FROM to the sender address you verified with the provider."
        else:
            hint = "Ready."
        return {"provider": self.name, "enabled": self.enabled, "sender": self._sender,
                "hint": hint}

    def send(self, to, subject, html):
        """Send one message. Returns {'status': 'sent' | 'skipped', 'count': n}."""
        recipients = [address for address in to if address]
        if not recipients or not self.enabled:
            return {"status": "skipped", "count": 0}
        try:
            for start in range(0, len(recipients), self.MAX_RECIPIENTS):
                self._deliver(recipients[start:start + self.MAX_RECIPIENTS], subject, html)
        except requests.RequestException as exc:
            raise EmailServiceError(
                f"The email service could not send the notice ({self._explain(exc)}).") from exc
        return {"status": "sent", "count": len(recipients)}

    def _deliver(self, recipients, subject, html):
        raise NotImplementedError("Each provider must override _deliver().")

    @staticmethod
    def _explain(exc):
        """Short reason for an admin, taken from the provider's answer when there is one."""
        response = getattr(exc, "response", None)
        if response is not None:
            try:
                body = response.json()
                detail = body.get("message") or body.get("error") or body.get("name")
            except (ValueError, AttributeError):
                detail = None
            if detail:
                return f"HTTP {response.status_code}: {str(detail)[:140]}"
            return f"HTTP {response.status_code}"
        return "could not reach the service"


class BrevoEmailService(EmailProvider):
    name = "Brevo"
    key_variable = "BREVO_API_KEY"
    API_URL = "https://api.brevo.com/v3/smtp/email"

    def _deliver(self, recipients, subject, html):
        body = {"sender": {"name": self._sender_name, "email": self._sender},
                "to": [{"email": recipients[0]}],
                "subject": subject, "htmlContent": html}
        if len(recipients) > 1:
            body["bcc"] = [{"email": address} for address in recipients[1:]]
        response = requests.post(
            self.API_URL, timeout=8,
            headers={"api-key": self._key, "accept": "application/json",
                     "content-type": "application/json"},
            json=body)
        response.raise_for_status()


class ResendEmailService(EmailProvider):
    name = "Resend"
    key_variable = "RESEND_API_KEY"
    API_URL = "https://api.resend.com/emails"

    def _default_sender(self):
        return os.environ.get("EMAIL_FROM", "onboarding@resend.dev")

    def _deliver(self, recipients, subject, html):
        body = {"from": self._sender, "to": recipients[0],
                "subject": subject, "html": html}
        if len(recipients) > 1:
            body["bcc"] = recipients[1:]
        response = requests.post(
            self.API_URL, timeout=8, headers={"Authorization": f"Bearer {self._key}"},
            json=body)
        response.raise_for_status()


EmailService = ResendEmailService          # the earlier name, kept for older code


def get_email_service():
    """Pick the provider from the environment."""
    provider = os.environ.get("EMAIL_PROVIDER", "").strip().lower()
    if provider == "brevo" or (not provider and os.environ.get("BREVO_API_KEY")):
        return BrevoEmailService()
    return ResendEmailService()


def notify_schedule(schedule, recipients, service=None):
    """Notify contacts in a barangay when its payout schedule is created."""
    service = service or get_email_service()
    subject = f"Pension payout schedule: {schedule.period_label}, {schedule.barangay_name}"
    html = (f"<p>A pension payout is scheduled for <strong>{schedule.barangay_name}</strong>."
            f"</p><p>Period: {schedule.period_label}<br>Payout date: {schedule.payout_date}"
            f"<br>Status: {schedule.status}</p>")
    return service.send(recipients, subject, html)


def notify_payout_start(schedule, recipients, service=None):
    """Notify contacts in a barangay when its payout moves to Ongoing."""
    service = service or get_email_service()
    subject = f"Payout starting: {schedule.period_label}, {schedule.barangay_name}"
    html = (f"<p>The payout for <strong>{schedule.barangay_name}</strong> is starting.</p>"
            f"<p>Period: {schedule.period_label}<br>Payout date: {schedule.payout_date}"
            f"<br>Status: {schedule.status}</p>")
    return service.send(recipients, subject, html)


def notify_payout_contacts(schedule, starting=False, service=None):
    """Notify officials and beneficiary contacts for a schedule event."""
    recipients = (User.emails_for_barangay(schedule.barangay_id)
                  + Beneficiary.emails_for_barangay(schedule.barangay_id))
    recipients = list(dict.fromkeys(address.lower() for address in recipients if address))
    notice = notify_payout_start if starting else notify_schedule
    return notice(schedule, recipients, service)
