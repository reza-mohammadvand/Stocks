import os
import unittest
from unittest.mock import Mock, patch

import requests

from bourseview_auth import BourseViewAuth, BourseViewAuthError, read_bourseview_credentials
from monthly_reports import BourseViewMonthlyClient


class BourseViewAuthTests(unittest.TestCase):
    def session(self, action="https://login.emofid.com/Login"):
        session = Mock()
        session.cookies = requests.cookies.RequestsCookieJar()
        session.get.return_value = Mock(
            url="https://login.emofid.com/Login", text=f'<form action="{action}"><input type="password" name="Password"><input name="__RequestVerificationToken" value="test-token"></form>'
        )
        session.post.side_effect = [
            Mock(url="https://login.emofid.com/connect/authorize/callback", text='<form action="https://bv.emofid.com/gateway/auth/mofid/callback"><input name="code" value="test-code"><input name="state" value="test-state"></form>'),
            Mock(url="https://bv.emofid.com/", text=""),
        ]
        return session

    def test_normal_login_posts_credentials_only_to_expected_host(self):
        session = self.session()
        auth = BourseViewAuth(credentials=lambda: ("sample-account", "sample-password"))
        auth.ensure(session)
        calls = session.post.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args[0], "https://login.emofid.com/Login")
        self.assertEqual(calls[0].kwargs["data"]["__RequestVerificationToken"], "test-token")
        self.assertEqual(calls[1].args[0], "https://bv.emofid.com/gateway/auth/mofid/callback")
        self.assertNotIn("Password", calls[1].kwargs["data"])
        auth.ensure(session)
        self.assertEqual(session.post.call_count, 2)

    def test_changed_login_host_is_rejected_before_credentials_are_sent(self):
        session = self.session(action="https://example.com/Login")
        with self.assertRaises(BourseViewAuthError):
            BourseViewAuth(credentials=lambda: ("sample", "sample")).ensure(session)
        session.post.assert_not_called()

    def test_manual_verification_is_not_retried_or_automated(self):
        session = self.session()
        session.post.side_effect = [Mock(url="https://login.emofid.com/Login", text='<form><input type="password" name="Password"></form>')]
        with self.assertRaises(BourseViewAuthError):
            BourseViewAuth(credentials=lambda: ("sample", "sample")).ensure(session)
        self.assertEqual(session.post.call_count, 1)

    def test_credentials_can_be_supplied_by_environment(self):
        with patch.dict(os.environ, {"BOURSEVIEW_USERNAME": "sample", "BOURSEVIEW_PASSWORD": "sample-secret"}):
            self.assertEqual(read_bourseview_credentials(), ("sample", "sample-secret"))

    def test_protected_report_client_uses_authenticated_session(self):
        response = Mock(status_code=200)
        response.json.return_value = {"items": []}
        session = Mock()
        session.get.return_value = response
        with patch("monthly_reports.requests.Session", return_value=session):
            client = BourseViewMonthlyClient()
            client.auth = Mock()
            self.assertEqual(client.get("/productions/report", {"as_reported": "true"}), {"items": []})
            client.auth.ensure.assert_called_once_with(session)

    def test_expired_session_is_refreshed_once(self):
        expired = Mock(status_code=401)
        valid = Mock(status_code=200)
        valid.json.return_value = {"items": []}
        session = Mock()
        session.get.side_effect = [expired, valid]
        with patch("monthly_reports.requests.Session", return_value=session):
            client = BourseViewMonthlyClient()
            client.auth = Mock()
            client.get("/productions/report")
            self.assertEqual(session.get.call_count, 2)
            client.auth.ensure.assert_any_call(session, force=True)


if __name__ == "__main__":
    unittest.main()
