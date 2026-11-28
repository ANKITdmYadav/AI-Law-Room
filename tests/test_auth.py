"""Comprehensive test suite for MongoDB, JWT, Resend, and Streamlit authentication."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import unittest
from unittest.mock import MagicMock, patch
import uuid

from bson import ObjectId
from dotenv import load_dotenv
import jwt

from auth.email_service import send_welcome_email
from auth.jwt_handler import (
    create_access_token,
    revoke_access_token,
    revoke_session_by_jti,
    verify_access_token,
)
from auth.user_service import (
    get_user_by_google_id,
    get_user_by_id,
    is_user_active,
    register_or_login_user,
)
from database.mongodb import (
    DatabaseConnectionError,
    get_database,
    get_mongo_client,
)

load_dotenv()

TEST_JWT_SECRET = "test-super-secret-signing-key-for-unit-tests-only-123456"


class StopCalled(Exception):
    """Sentinel exception raised when mocked st.stop() is called."""


class TestAuthenticationSuite(unittest.TestCase):
    """Tests covering MongoDB Atlas integration, JWT lifecycle, Resend emails, and UI guards."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.mongo_uri = (os.getenv("MONGO_URI") or os.getenv("MONGODB_URI") or "").strip()
        if not cls.mongo_uri:
            raise unittest.SkipTest("MONGO_URI not found in .env for MongoDB integration tests.")

        cls.test_db_name = f"ai_legal_assistant_test_{uuid.uuid4().hex[:8]}"
        cls.client = get_mongo_client(cls.mongo_uri)
        cls.db = get_database(mongodb_uri=cls.mongo_uri, database_name=cls.test_db_name)
        cls.users_col = cls.db["users"]
        cls.sessions_col = cls.db["user_sessions"]

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "client") and hasattr(cls, "test_db_name"):
            cls.client.drop_database(cls.test_db_name)

    def setUp(self) -> None:
        self.users_col.delete_many({})
        self.sessions_col.delete_many({})

    def test_01_mongodb_indexes_created(self) -> None:
        user_indexes = self.users_col.index_information()
        session_indexes = self.sessions_col.index_information()

        self.assertIn("idx_users_google_id_unique", user_indexes)
        self.assertTrue(user_indexes["idx_users_google_id_unique"]["unique"])

        self.assertIn("idx_sessions_jti_unique", session_indexes)
        self.assertTrue(session_indexes["idx_sessions_jti_unique"]["unique"])

        self.assertIn("idx_sessions_user_id", session_indexes)
        self.assertIn("idx_sessions_expires_at_ttl", session_indexes)
        self.assertEqual(session_indexes["idx_sessions_expires_at_ttl"]["expireAfterSeconds"], 0)

    def test_02_new_user_signup_and_no_image_fields(self) -> None:
        user, is_new = register_or_login_user(
            google_id="google-sub-101",
            name="Ankit Yadav",
            email="ankit@example.com",
            users_col=self.users_col,
        )
        self.assertTrue(is_new)
        self.assertEqual(user["google_id"], "google-sub-101")
        self.assertEqual(user["provider"], "google")
        self.assertTrue(is_user_active(user))
        self.assertEqual(user["welcome_email_status"], "pending")

        # Verify no profile picture or image URL fields exist
        forbidden_keys = {"picture", "image", "image_url", "avatar", "avatar_url", "photo"}
        self.assertTrue(forbidden_keys.isdisjoint(user.keys()))
        self.assertEqual(user["user_type"], "Student / General User")

        # Signup with Lawyer role
        lawyer_user, _ = register_or_login_user(
            google_id="google-sub-102",
            name="Advocate Sharma",
            email="sharma@example.com",
            user_type="Lawyer",
            users_col=self.users_col,
        )
        self.assertEqual(lawyer_user["user_type"], "Lawyer")

        fetched = get_user_by_google_id("google-sub-101", users_col=self.users_col)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["_id"], user["_id"])

    def test_03_existing_user_login_and_duplicate_prevention(self) -> None:
        first_user, is_new_1 = register_or_login_user(
            google_id="google-sub-202",
            name="Ankit Yadav",
            email="ankit@example.com",
            users_col=self.users_col,
        )
        self.assertTrue(is_new_1)

        second_user, is_new_2 = register_or_login_user(
            google_id="google-sub-202",
            name="Ankit Yadav",
            email="ankit@example.com",
            users_col=self.users_col,
        )
        self.assertFalse(is_new_2)
        self.assertEqual(first_user["_id"], second_user["_id"])
        self.assertGreaterEqual(second_user["last_login"], first_user["last_login"])
        self.assertEqual(self.users_col.count_documents({"google_id": "google-sub-202"}), 1)

    def test_04_jwt_generation_verification_and_no_raw_token_stored(self) -> None:
        user, _ = register_or_login_user(
            google_id="google-sub-303",
            name="Jane Doe",
            email="jane@example.com",
            users_col=self.users_col,
        )
        token, session_doc = create_access_token(
            user["_id"],
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
            algorithm="HS256",
            expire_minutes=30,
        )

        # Raw JWT must NEVER be stored in MongoDB
        stored = self.sessions_col.find_one({"jti": session_doc["jti"]})
        self.assertIsNotNone(stored)
        self.assertNotIn(token, stored.values())
        self.assertFalse(stored["is_revoked"])

        valid, payload, reason = verify_access_token(
            token,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
            algorithm="HS256",
        )
        self.assertTrue(valid)
        self.assertIsNone(reason)
        self.assertEqual(payload["sub"], str(user["_id"]))
        self.assertEqual(payload["jti"], session_doc["jti"])

    def test_05_expired_jwt_and_expired_session_rejected(self) -> None:
        user_id = ObjectId()
        past = datetime.now(timezone.utc) - timedelta(minutes=10)
        jti = str(uuid.uuid4())
        expired_payload = {
            "sub": str(user_id),
            "jti": jti,
            "iat": int((past - timedelta(minutes=30)).timestamp()),
            "exp": int(past.timestamp()),
        }
        expired_token = jwt.encode(expired_payload, TEST_JWT_SECRET, algorithm="HS256")
        self.sessions_col.insert_one(
            {
                "jti": jti,
                "user_id": user_id,
                "is_revoked": False,
                "created_at": past - timedelta(minutes=30),
                "expires_at": past,
            }
        )

        valid, payload, reason = verify_access_token(
            expired_token,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
        )
        self.assertFalse(valid)
        self.assertIsNone(payload)
        self.assertIn("expired", reason.lower())

        # Also test valid JWT signature whose MongoDB expires_at is already in the past
        token2, sess2 = create_access_token(
            user_id,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
            expire_minutes=30,
        )
        self.sessions_col.update_one(
            {"jti": sess2["jti"]},
            {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=5)}},
        )
        valid2, _, reason2 = verify_access_token(
            token2,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
        )
        self.assertFalse(valid2)
        self.assertIn("expired", reason2.lower())

    def test_06_revoked_jwt_rejected(self) -> None:
        user_id = ObjectId()
        token, session_doc = create_access_token(
            user_id,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
        )

        self.assertTrue(
            revoke_access_token(
                token,
                sessions_col=self.sessions_col,
                secret_key=TEST_JWT_SECRET,
            )
        )

        valid, payload, reason = verify_access_token(
            token,
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
        )
        self.assertFalse(valid)
        self.assertIsNone(payload)
        self.assertIn("revoked", reason.lower())

        # Invalid signature rejection
        self.assertFalse(
            verify_access_token(
                token + "tamper",
                sessions_col=self.sessions_col,
                secret_key=TEST_JWT_SECRET,
            )[0]
        )
        self.assertFalse(revoke_session_by_jti("non-existent-jti", sessions_col=self.sessions_col))

    @patch("auth.email_service.resend.Emails.send")
    def test_07_welcome_email_sent_once_and_failures_handled(self, mock_send: MagicMock) -> None:
        user, is_new = register_or_login_user(
            google_id="google-sub-404",
            name="Ankit Yadav",
            email="ankit@example.com",
            users_col=self.users_col,
        )

        # First-time signup sends email
        status_1 = send_welcome_email(
            user,
            is_new_user=is_new,
            users_col=self.users_col,
            api_key="re_test_valid_key",
            from_email="AI Legal Assistant <welcome@legalai.test>",
        )
        self.assertEqual(status_1, "sent")
        mock_send.assert_called_once()

        refreshed = get_user_by_id(user["_id"], users_col=self.users_col)
        self.assertEqual(refreshed["welcome_email_status"], "sent")

        # Existing user login does NOT send duplicate email
        existing_user, is_new_again = register_or_login_user(
            google_id="google-sub-404",
            name="Ankit Yadav",
            email="ankit@example.com",
            users_col=self.users_col,
        )
        self.assertFalse(is_new_again)
        status_2 = send_welcome_email(
            existing_user,
            is_new_user=is_new_again,
            users_col=self.users_col,
            api_key="re_test_valid_key",
            from_email="AI Legal Assistant <welcome@legalai.test>",
        )
        self.assertEqual(status_2, "skipped")
        self.assertEqual(mock_send.call_count, 1)

        # Even if called with is_new_user=True on already-sent user, guard prevents duplicate
        status_dup = send_welcome_email(
            refreshed,
            is_new_user=True,
            users_col=self.users_col,
            api_key="re_test_valid_key",
            from_email="AI Legal Assistant <welcome@legalai.test>",
        )
        self.assertEqual(status_dup, "already_sent")
        self.assertEqual(mock_send.call_count, 1)

        # Resend delivery failure does NOT fail registration and records "failed"
        mock_send.side_effect = RuntimeError("Resend API error")
        fail_user, is_new_fail = register_or_login_user(
            google_id="google-sub-505",
            name="Fail User",
            email="fail@example.com",
            users_col=self.users_col,
        )
        status_fail = send_welcome_email(
            fail_user,
            is_new_user=is_new_fail,
            users_col=self.users_col,
            api_key="re_test_valid_key",
            from_email="AI Legal Assistant <welcome@legalai.test>",
        )
        self.assertEqual(status_fail, "failed")
        refreshed_fail = get_user_by_id(fail_user["_id"], users_col=self.users_col)
        self.assertEqual(refreshed_fail["welcome_email_status"], "failed")

    def test_08_unauthenticated_access_blocked_and_logout_revokes_session(self) -> None:
        from auth import authentication

        fake_secrets = {
            "auth": {
                "redirect_uri": "http://localhost:8501/oauth2callback",
                "cookie_secret": "real-cookie-secret-value-123456",
                "google": {
                    "client_id": "real-client-id.apps.googleusercontent.com",
                    "client_secret": "real-client-secret",
                    "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
                },
            }
        }

        # 1) Unauthenticated user accessing app directly -> blocked with st.stop()
        mock_st = MagicMock()
        mock_st.secrets = fake_secrets
        mock_st.session_state = {}
        mock_st.user = {"is_logged_in": False}
        mock_st.button.return_value = False
        mock_st.stop.side_effect = StopCalled

        with patch.object(authentication, "st", mock_st):
            with self.assertRaises(StopCalled):
                authentication.require_authentication()
            mock_st.button.assert_called_with(
                "Continue with Google", type="primary", use_container_width=False
            )

        # 2) Logout revokes active JWT session in MongoDB and calls st.logout()
        user, _ = register_or_login_user(
            google_id="google-sub-606",
            name="Logout Tester",
            email="logout@example.com",
            users_col=self.users_col,
        )
        token, sess_doc = create_access_token(
            user["_id"],
            sessions_col=self.sessions_col,
            secret_key=TEST_JWT_SECRET,
        )

        mock_st_logout = MagicMock()
        mock_st_logout.session_state = {
            "app_jwt": token,
            "app_jti": sess_doc["jti"],
            "auth_google_id": "google-sub-606",
            "auth_session_initialized": True,
            "current_user": {"id": str(user["_id"])},
        }
        mock_st_logout.stop.side_effect = StopCalled

        with (
            patch.object(authentication, "st", mock_st_logout),
            patch(
                "auth.authentication.revoke_access_token",
                side_effect=lambda t: revoke_access_token(
                    t, sessions_col=self.sessions_col, secret_key=TEST_JWT_SECRET
                ),
            ),
        ):
            with self.assertRaises(StopCalled):
                authentication.logout_user()

        self.assertEqual(mock_st_logout.session_state, {})
        mock_st_logout.logout.assert_called_once()
        db_sess = self.sessions_col.find_one({"jti": sess_doc["jti"]})
        self.assertTrue(db_sess["is_revoked"])

    def test_09_mongodb_connection_failure_handled_gracefully(self) -> None:
        from auth import authentication

        mock_st = MagicMock()
        mock_st.secrets = {
            "auth": {
                "redirect_uri": "http://localhost:8501/oauth2callback",
                "cookie_secret": "real-cookie-secret-value-123456",
                "google": {
                    "client_id": "real-client-id.apps.googleusercontent.com",
                    "client_secret": "real-client-secret",
                    "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
                },
            }
        }
        mock_st.session_state = {}
        mock_st.user = {
            "is_logged_in": True,
            "sub": "google-sub-999",
            "name": "DB Fail Test",
            "email": "dbfail@example.com",
        }
        mock_st.stop.side_effect = StopCalled

        with (
            patch.object(authentication, "st", mock_st),
            patch(
                "auth.authentication.register_or_login_user",
                side_effect=DatabaseConnectionError("Connection refused"),
            ),
        ):
            with self.assertRaises(StopCalled):
                authentication.require_authentication()
            mock_st.error.assert_called_once()

    @patch("auth.email_service.resend.Emails.send")
    def test_10_full_authenticated_flow_and_session_revocation_block(
        self, mock_send: MagicMock
    ) -> None:
        from auth import authentication

        mock_st = MagicMock()
        mock_st.secrets = {
            "auth": {
                "redirect_uri": "http://localhost:8501/oauth2callback",
                "cookie_secret": "real-cookie-secret-value-123456",
                "google": {
                    "client_id": "real-client-id.apps.googleusercontent.com",
                    "client_secret": "real-client-secret",
                    "server_metadata_url": "https://accounts.google.com/.well-known/openid-configuration",
                },
            }
        }
        mock_st.session_state = {}
        mock_st.user = {
            "is_logged_in": True,
            "sub": "google-sub-707",
            "name": "Ankit Yadav",
            "email": "ankit@example.com",
            "picture": "https://example.com/should-never-be-stored.png",
        }
        mock_st.button.return_value = False
        mock_st.stop.side_effect = StopCalled

        with (
            patch.object(authentication, "st", mock_st),
            patch(
                "auth.authentication.register_or_login_user",
                side_effect=lambda google_id, name, email, **kwargs: register_or_login_user(
                    google_id, name, email, users_col=self.users_col, **kwargs
                ),
            ),
            patch(
                "auth.authentication.send_welcome_email",
                side_effect=lambda u, is_new_user: send_welcome_email(
                    u,
                    is_new_user=is_new_user,
                    users_col=self.users_col,
                    api_key="re_test_valid_key",
                    from_email="AI Legal Assistant <welcome@legalai.test>",
                ),
            ),
            patch(
                "auth.authentication.create_access_token",
                side_effect=lambda uid: create_access_token(
                    uid, sessions_col=self.sessions_col, secret_key=TEST_JWT_SECRET
                ),
            ),
            patch(
                "auth.authentication.verify_access_token",
                side_effect=lambda tok: verify_access_token(
                    tok, sessions_col=self.sessions_col, secret_key=TEST_JWT_SECRET
                ),
            ),
            patch(
                "auth.authentication.get_user_by_id",
                side_effect=lambda uid: get_user_by_id(uid, users_col=self.users_col),
            ),
        ):
            # First run: registers user, sends welcome email, mints JWT, grants access
            user_summary = authentication.require_authentication()
            self.assertEqual(user_summary["email"], "ankit@example.com")
            self.assertNotIn("picture", user_summary)
            mock_send.assert_called_once()
            jti = mock_st.session_state["app_jti"]

            # Second run: reuses valid JWT without re-sending welcome email
            user_summary_2 = authentication.require_authentication()
            self.assertEqual(user_summary_2["id"], user_summary["id"])
            self.assertEqual(mock_send.call_count, 1)

            # Revoke session in MongoDB; third run must block access even though OIDC is still logged in
            revoke_session_by_jti(jti, sessions_col=self.sessions_col)
            with self.assertRaises(StopCalled):
                authentication.require_authentication()
            mock_st.warning.assert_called_once()

            # Fourth run (page refresh without clicking Sign in again) must STILL block access
            with self.assertRaises(StopCalled):
                authentication.require_authentication()


if __name__ == "__main__":
    unittest.main(verbosity=2)
