"""Email notices through an email provider's HTTPS API (Brevo or Resend).

Only HTTPS is used, so it also works on Render's free plan, which blocks SMTP ports.
Choose the provider with EMAIL_PROVIDER ("brevo" or "resend"). When it is not set,
Brevo is used if BREVO_API_KEY exists, otherwise Resend. With no key the service is
Inactive: nothing is sent and nothing breaks.

Brevo   https://developers.brevo.com/docs/send-a-transactional-email  (free: 300 a day)
Resend  https://resend.com/docs  (free: 100 a day, needs a verified domain for outsiders)
"""
import os
from html import escape

import requests
from flask import has_request_context, url_for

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
        self._sender_name = sender_name or os.environ.get(
            "EMAIL_FROM_NAME", "Kalinga | Pension Payout Tracker")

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


def _payout_notice_html(schedule, starting):
    barangay = escape(str(schedule.barangay_name))
    period = escape(str(schedule.period_label))
    payout_date = escape(str(schedule.payout_date))
    status = escape(str(schedule.status))
    title = "Payout is starting" if starting else "Pension payout scheduled"
    intro = ("The payout for this barangay is now starting."
             if starting else "A pension payout has been scheduled for this barangay.")
    logo = ""
    if has_request_context():
        logo_url = escape(url_for(
            "static", filename="images/kalinga-logo.png", _external=True), quote=True)
        logo = (f'<img src="{logo_url}" width="64" height="64" alt="Kalinga logo" '
                'style="display:block;width:64px;height:64px;border:0;">')
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)}</title>
</head>
<body style="margin:0;padding:24px 12px;background-color:#f2f5f9;font-family:Arial,Helvetica,sans-serif;color:#172b4d;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">
    {escape(title)} for {barangay} - {period}
  </div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellspacing="0" cellpadding="0" border="0" style="width:100%;max-width:600px;border-collapse:separate;border-spacing:0;background:#ffffff;border:1px solid #e3e9f0;border-radius:12px;overflow:hidden;">
          <tr>
            <td style="padding:24px 32px;border-bottom:4px solid #f4b51b;">
              <table role="presentation" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse;">
                <tr>
                  <td style="padding-right:14px;vertical-align:middle;">{logo}</td>
                  <td style="vertical-align:middle;">
                    <div style="font-size:20px;line-height:26px;font-weight:700;letter-spacing:1px;color:#123b70;">KALINGA</div>
                    <div style="font-size:12px;line-height:18px;color:#66758a;">PENSION PAYOUT TRACKER</div>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:32px;">
              <div style="margin-bottom:10px;font-size:12px;line-height:18px;font-weight:700;letter-spacing:1px;text-transform:uppercase;color:#54708f;">Payout notification</div>
              <h1 style="margin:0 0 12px;font-size:25px;line-height:32px;color:#123b70;">{escape(title)}</h1>
              <p style="margin:0 0 24px;font-size:16px;line-height:25px;color:#43536a;">{escape(intro)} The barangay is <strong>{barangay}</strong>.</p>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse;background:#f7f9fc;border:1px solid #e4eaf1;border-radius:8px;">
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;color:#66758a;">Barangay</td>
                  <td align="right" style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;font-weight:700;color:#172b4d;">{barangay}</td>
                </tr>
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;color:#66758a;">Period</td>
                  <td align="right" style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;font-weight:700;color:#172b4d;">{period}</td>
                </tr>
                <tr>
                  <td style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;color:#66758a;">Payout date</td>
                  <td align="right" style="padding:14px 16px;border-bottom:1px solid #e4eaf1;font-size:14px;font-weight:700;color:#172b4d;">{payout_date}</td>
                </tr>
                <tr>
                  <td style="padding:14px 16px;font-size:14px;color:#66758a;">Status</td>
                  <td align="right" style="padding:14px 16px;font-size:14px;font-weight:700;color:#123b70;">{status}</td>
                </tr>
              </table>
              <p style="margin:24px 0 0;font-size:13px;line-height:20px;color:#66758a;">This is an automated Kalinga notification. Please contact your barangay office if you have questions about this payout.</p>
            </td>
          </tr>
        </table>
        <p style="margin:18px 0 0;font-size:12px;line-height:18px;color:#8290a2;">Kalinga Pension Payout Tracker</p>
      </td>
    </tr>
  </table>
</body>
</html>"""


def notify_schedule(schedule, recipients, service=None):
    """Notify contacts in a barangay when its payout schedule is created."""
    service = service or get_email_service()
    subject = f"Pension payout schedule: {schedule.period_label}, {schedule.barangay_name}"
    html = _payout_notice_html(schedule, starting=False)
    return service.send(recipients, subject, html)


def notify_payout_start(schedule, recipients, service=None):
    """Notify contacts in a barangay when its payout moves to Ongoing."""
    service = service or get_email_service()
    subject = f"Payout starting: {schedule.period_label}, {schedule.barangay_name}"
    html = _payout_notice_html(schedule, starting=True)
    return service.send(recipients, subject, html)


def notify_payout_contacts(schedule, starting=False, service=None):
    """Notify officials and beneficiary contacts for a schedule event."""
    recipients = (User.emails_for_barangay(schedule.barangay_id)
                  + Beneficiary.emails_for_barangay(schedule.barangay_id))
    recipients = list(dict.fromkeys(address.lower() for address in recipients if address))
    notice = notify_payout_start if starting else notify_schedule
    return notice(schedule, recipients, service)
