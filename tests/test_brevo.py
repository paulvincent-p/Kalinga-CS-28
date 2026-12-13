"""Brevo and provider selection for the email service (all HTTP calls are mocked)."""
import unittest
from unittest import mock

import requests

from models.payout import PayoutSchedule
from services.email import (BrevoEmailService, EmailProvider, EmailService, EmailServiceError,
                            ResendEmailService, get_email_service, notify_payout_start,
                            notify_schedule)
from tests.base import AppTestCase


def fake_response(payload, status=200):
    response = mock.Mock()
    response.json.return_value = payload
    response.status_code = status
    if status >= 400:
        response.raise_for_status.side_effect = requests.HTTPError("bad", response=response)
    return response


class TestBrevoAndProviderChoice(AppTestCase):
    @mock.patch("services.email.requests.post")
    def test_brevo_request_shape(self, post):
        post.return_value = fake_response({"messageId": "<1@brevo>"})
        service = BrevoEmailService(api_key="xkeysib-1", sender="me@example.test")
        result = service.send(["a@example.test", "b@example.test"], "Hi", "<p>x</p>")
        self.assertEqual(result, {"status": "sent", "count": 2})
        call = post.call_args
        self.assertEqual(call.args[0], "https://api.brevo.com/v3/smtp/email")
        self.assertEqual(call.kwargs["headers"]["api-key"], "xkeysib-1")
        body = call.kwargs["json"]
        self.assertEqual(body["sender"]["email"], "me@example.test")
        self.assertEqual(body["to"], [{"email": "a@example.test"}])
        self.assertEqual(body["bcc"], [{"email": "b@example.test"}])
        self.assertEqual((body["subject"], body["htmlContent"]), ("Hi", "<p>x</p>"))

    @mock.patch("services.email.requests.post")
    def test_large_recipient_list_is_sent_in_provider_sized_batches(self, post):
        post.return_value = fake_response({})
        recipients = [f"person{index}@example.test" for index in range(51)]
        result = BrevoEmailService(api_key="k", sender="me@example.test").send(
            recipients, "Hi", "<p>x</p>")
        self.assertEqual(result["count"], 51)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(len(post.call_args_list[0].kwargs["json"]["bcc"]), 49)
        self.assertNotIn("bcc", post.call_args_list[1].kwargs["json"])

    @mock.patch("services.email.requests.post")
    def test_brevo_needs_both_key_and_sender(self, post):
        for key, sender in (("", "me@example.test"), ("k", "")):
            service = BrevoEmailService(api_key=key, sender=sender)
            self.assertFalse(service.enabled)
            self.assertEqual(service.send(["a@example.test"], "Hi", "x")["status"], "skipped")
        post.assert_not_called()
        self.assertIn("EMAIL_FROM", BrevoEmailService(api_key="k", sender="").describe()["hint"])
        self.assertIn("BREVO_API_KEY", BrevoEmailService(api_key="", sender="").describe()["hint"])

    @mock.patch("services.email.requests.post")
    def test_error_text_comes_from_the_provider(self, post):
        post.return_value = fake_response({"message": "Sender not valid"}, status=400)
        with self.assertRaises(EmailServiceError) as info:
            BrevoEmailService(api_key="k", sender="me@example.test").send(["a@example.test"], "H", "x")
        self.assertIn("HTTP 400", str(info.exception))
        self.assertIn("Sender not valid", str(info.exception))
        self.assertNotIn("xkeysib", str(info.exception))

    def test_provider_choice_from_environment(self):
        with mock.patch.dict("os.environ", {"BREVO_API_KEY": "k"}, clear=True):
            self.assertIsInstance(get_email_service(), BrevoEmailService)
        with mock.patch.dict("os.environ", {"EMAIL_PROVIDER": "resend", "BREVO_API_KEY": "k"}, clear=True):
            self.assertIsInstance(get_email_service(), ResendEmailService)
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertIsInstance(get_email_service(), ResendEmailService)
            self.assertFalse(get_email_service().enabled)

    def test_providers_share_a_base_class_and_override_deliver(self):
        for provider in (BrevoEmailService, ResendEmailService):
            self.assertTrue(issubclass(provider, EmailProvider))
            self.assertIsNot(provider._deliver, EmailProvider._deliver)
        with self.assertRaises(NotImplementedError):
            EmailProvider(api_key="k", sender="s")._deliver([], "s", "h")
        self.assertIs(EmailService, ResendEmailService)

    def test_key_is_not_exposed(self):
        service = BrevoEmailService(api_key="secret-key", sender="me@example.test")
        self.assertNotIn("secret-key", repr(service.describe()))


class TestScheduleNoticeUsesBrevo(AppTestCase):
    def test_schedule_notices_use_branded_email_layout_and_public_logo(self):
        schedule = PayoutSchedule.get(self.ids["schedule"])
        for notice, title in ((notify_schedule, "Pension payout scheduled"),
                              (notify_payout_start, "Payout is starting")):
            service = mock.Mock()
            with self.app.test_request_context(base_url="https://kalinga.example.test"):
                notice(schedule, ["person@example.test"], service)
            html = service.send.call_args.args[2]
            self.assertIn(
                'src="https://kalinga.example.test/static/images/kalinga-logo.png"', html)
            self.assertIn('alt="Kalinga logo"', html)
            self.assertIn("<table role=\"presentation\"", html)
            self.assertIn(f">{title}</h1>", html)
            self.assertIn("Payout date", html)

    @mock.patch("routes.payouts.check_payout_date", return_value={"ok": True})
    @mock.patch("services.email.requests.post")
    def test_creating_a_schedule_emails_the_barangay_officials(self, post, _check):
        post.return_value = mock.Mock()
        env = {"BREVO_API_KEY": "k", "EMAIL_FROM": "me@example.test"}
        with mock.patch.dict("os.environ", env, clear=True):
            response = self.admin_client().post("/payouts/new", data={
                "barangay_id": self.ids["a"], "period_label": "2027 Q2", "payout_date": "2027-06-01",
                "monthly_rate": "1000.00", "months_covered": "3", "status": "Scheduled"},
                follow_redirects=True)
        self.assertIn(b"Email sent successfully to 1 contact(s)", response.data)
        self.assertEqual(post.call_args.kwargs["json"]["to"], [{"email": "official@example.test"}])


if __name__ == "__main__":
    unittest.main()
