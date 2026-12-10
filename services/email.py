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


class EmailServiceError(Exception):
    """The email service refused or could not send a message."""


class EmailProvider:
    """Base class. Each provider overrides _deliver() (polymorphism)."""

    name = "email"
    key_variable = ""            # which environment variable holds the key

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
            self._deliver(recipients, subject, html)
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
        response = requests.post(
            self.API_URL, timeout=8,
            headers={"api-key": self._key, "accept": "application/json",
                     "content-type": "application/json"},
            json={"sender": {"name": self._sender_name, "email": self._sender},
                  "to": [{"email": address} for address in recipients],
                  "subject": subject, "htmlContent": html})
        response.raise_for_status()


class ResendEmailService(EmailProvider):
    name = "Resend"
    key_variable = "RESEND_API_KEY"
    API_URL = "https://api.resend.com/emails"

    def _default_sender(self):
        return os.environ.get("EMAIL_FROM", "onboarding@resend.dev")

    def _deliver(self, recipients, subject, html):
        response = requests.post(
            self.API_URL, timeout=8, headers={"Authorization": f"Bearer {self._key}"},
            json={"from": self._sender, "to": recipients, "subject": subject, "html": html})
        response.raise_for_status()


EmailService = ResendEmailService          # the earlier name, kept for older code


def get_email_service():
    """Pick the provider from the environment."""
    provider = os.environ.get("EMAIL_PROVIDER", "").strip().lower()
    if provider == "brevo" or (not provider and os.environ.get("BREVO_API_KEY")):
        return BrevoEmailService()
    return ResendEmailService()


def notify_schedule(schedule, recipients, service=None):
    """Tell a barangay's officials about a payout schedule."""
    service = service or get_email_service()
    subject = f"Pension payout schedule: {schedule.period_label}, {schedule.barangay_name}"
    html = (f"<p>A pension payout is scheduled for <strong>{schedule.barangay_name}</strong>."
            f"</p><p>Period: {schedule.period_label}<br>Payout date: {schedule.payout_date}"
            f"<br>Status: {schedule.status}</p>")
    return service.send(recipients, subject, html)
