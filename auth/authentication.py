"""Streamlit OIDC + MongoDB + JWT authentication coordinator."""

from __future__ import annotations

import logging
from typing import Any

import streamlit as st

from auth.email_service import send_welcome_email
from auth.jwt_handler import (
    create_access_token,
    revoke_access_token,
    revoke_session_by_jti,
    verify_access_token,
)
from auth.user_service import (
    DEFAULT_USER_TYPE,
    VALID_USER_TYPES,
    get_user_by_id,
    is_user_active,
    register_or_login_user,
    update_user_type,
)
from database.mongodb import DatabaseConnectionError

logger = logging.getLogger(__name__)

_AUTH_SESSION_KEYS = (
    "app_jwt",
    "app_jti",
    "auth_google_id",
    "auth_session_initialized",
    "current_user",
    "selected_user_type",
)


def _clear_auth_session_state() -> None:
    """Remove application JWT and user session state keys."""
    for key in _AUTH_SESSION_KEYS:
        st.session_state.pop(key, None)


def _invalidate_jwt_session_state() -> None:
    """Clear only the active JWT tokens while preserving the failed-session guard."""
    for key in ("app_jwt", "app_jti", "current_user"):
        st.session_state.pop(key, None)


def _validate_streamlit_auth_secrets() -> tuple[bool, str | None]:
    """Check whether required Streamlit OIDC secrets are present and non-placeholder."""
    try:
        if "auth" not in st.secrets:
            return False, "Missing `[auth]` configuration in `.streamlit/secrets.toml`."

        auth_cfg = st.secrets["auth"]
        redirect_uri = str(auth_cfg.get("redirect_uri", "")).strip()
        cookie_secret = str(auth_cfg.get("cookie_secret", "")).strip()
        if (
            not redirect_uri
            or not cookie_secret
            or "YOUR_RANDOM_COOKIE_SECRET" in cookie_secret
        ):
            return (
                False,
                "Configure `redirect_uri` and a real `cookie_secret` under `[auth]` in `.streamlit/secrets.toml`.",
            )

        if "google" not in auth_cfg:
            return False, "Missing `[auth.google]` configuration in `.streamlit/secrets.toml`."

        google_cfg = auth_cfg["google"]
        client_id = str(google_cfg.get("client_id", "")).strip()
        client_secret = str(google_cfg.get("client_secret", "")).strip()
        metadata_url = str(google_cfg.get("server_metadata_url", "")).strip()

        if (
            not client_id
            or not client_secret
            or not metadata_url
            or "YOUR_GOOGLE_CLIENT_ID" in client_id
            or "YOUR_GOOGLE_CLIENT_SECRET" in client_secret
        ):
            return (
                False,
                "Configure real Google OAuth credentials under `[auth.google]` in `.streamlit/secrets.toml`.",
            )
    except Exception:
        return (
            False,
            "Unable to read `.streamlit/secrets.toml`. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill in your credentials.",
        )

    return True, None


def _render_login_page() -> None:
    """Display the login/signup interface for unauthenticated users."""
    st.title("AI Legal Assistant")
    st.markdown("### Sign in to continue")
    st.write(
        "Authenticate securely with your Google account to upload legal PDFs, "
        "retrieve relevant legal provisions, and ask document-grounded legal questions."
    )

    st.markdown("#### Choose your account type:")
    user_type = st.radio(
        "I am using AI Legal Assistant as a:",
        options=list(VALID_USER_TYPES),
        index=0,
        horizontal=True,
        help="Select Student / General User or Lawyer.",
    )
    st.session_state["selected_user_type"] = user_type

    if st.button("Continue with Google", type="primary", use_container_width=False):
        st.session_state["selected_user_type"] = user_type
        st.login("google")
        st.stop()


def _sanitize_user_for_session(user: dict[str, Any]) -> dict[str, Any]:
    """Return a minimal user dictionary without any profile picture or image URL."""
    return {
        "id": str(user["_id"]),
        "google_id": user["google_id"],
        "name": user.get("name", "User"),
        "email": user.get("email", ""),
        "user_type": user.get("user_type", DEFAULT_USER_TYPE),
        "provider": user.get("provider", "google"),
        "is_active": bool(user.get("is_active", True)),
        "welcome_email_status": user.get("welcome_email_status", "pending"),
    }


def _render_sidebar_user_controls(user_summary: dict[str, Any]) -> None:
    """Render authenticated user info and logout button in the sidebar."""
    with st.sidebar:
        st.subheader("Account")
        st.write(f"**{user_summary['name']}**")
        st.caption(user_summary["email"])
        st.markdown(f"**Role:** `{user_summary.get('user_type', DEFAULT_USER_TYPE)}`")
        if st.button("Logout", use_container_width=True):
            logout_user()


def logout_user() -> None:
    """Revoke the application JWT session in MongoDB, clear state, and log out of OIDC."""
    token = st.session_state.get("app_jwt")
    jti = st.session_state.get("app_jti")

    try:
        revoked = False
        if token:
            revoked = revoke_access_token(token)
        if not revoked and jti:
            revoke_session_by_jti(jti)
    except Exception as exc:
        logger.warning("Failed to revoke session in MongoDB during logout: %s", exc)

    _clear_auth_session_state()
    st.logout()
    st.stop()


def require_authentication() -> dict[str, Any]:
    """Enforce Google OIDC + MongoDB user + JWT session verification before app access."""
    secrets_ok, secrets_error = _validate_streamlit_auth_secrets()
    if not secrets_ok:
        st.title("AI Legal Assistant")
        st.error(secrets_error or "Authentication is not configured.")
        st.stop()

    is_oidc_logged_in = bool(st.user.get("is_logged_in", False))
    if not is_oidc_logged_in:
        _clear_auth_session_state()
        _render_login_page()
        st.stop()

    # Extract only verified identity fields (never read or store profile pictures)
    google_id = str(st.user.get("sub") or "").strip()
    name = str(st.user.get("name") or "").strip()
    email = str(st.user.get("email") or "").strip()

    if not google_id or not email:
        st.error("Google identity token is missing required user information (sub/email).")
        if st.button("Sign out and retry"):
            _clear_auth_session_state()
            st.logout()
        st.stop()

    # Initialize MongoDB user & application JWT once per authenticated browser session
    needs_init = (
        not st.session_state.get("auth_session_initialized")
        or st.session_state.get("auth_google_id") != google_id
    )

    try:
        if needs_init:
            login_user_type = st.session_state.get("selected_user_type")
            user, is_new_user = register_or_login_user(
                google_id=google_id,
                name=name,
                email=email,
                user_type=login_user_type,
            )
            if not is_user_active(user):
                st.error("Your account is currently inactive. Please contact support.")
                st.stop()

            # If user has no user_type set yet (e.g. existing user before role feature)
            if not user.get("user_type"):
                st.title("AI Legal Assistant")
                st.subheader("Complete Your Profile")
                st.write(f"Welcome, **{name or email}**! Please select your profile type to continue:")
                selected_role = st.radio(
                    "I am using AI Legal Assistant as a:",
                    options=list(VALID_USER_TYPES),
                    index=0,
                    horizontal=True,
                )
                if st.button("Save & Continue", type="primary"):
                    updated_user = update_user_type(user["_id"], selected_role)
                    if updated_user:
                        user = updated_user
                        st.session_state["selected_user_type"] = selected_role
                        st.rerun()
                st.stop()

            if is_new_user:
                send_welcome_email(user, is_new_user=True)

            token, session_doc = create_access_token(user["_id"])
            st.session_state["app_jwt"] = token
            st.session_state["app_jti"] = session_doc["jti"]
            st.session_state["auth_google_id"] = google_id
            st.session_state["auth_session_initialized"] = True

        # Verify application JWT and associated MongoDB session before granting access
        valid, payload, reason = verify_access_token(st.session_state.get("app_jwt", ""))
        if not valid or payload is None:
            _invalidate_jwt_session_state()
            st.title("AI Legal Assistant")
            st.warning(f"{reason or 'Your session is no longer valid.'} Please sign in again.")
            if st.button("Sign in again", type="primary"):
                _clear_auth_session_state()
                st.logout()
            st.stop()

        user = get_user_by_id(payload["sub"])
        if not is_user_active(user):
            _invalidate_jwt_session_state()
            st.error("User account is missing or inactive.")
            if st.button("Sign in again", type="primary"):
                _clear_auth_session_state()
                st.logout()
            st.stop()

        # If user record exists but lacks user_type, prompt to complete
        if not user.get("user_type"):
            st.title("AI Legal Assistant")
            st.subheader("Complete Your Profile")
            st.write(f"Welcome, **{name or email}**! Please select your profile type to continue:")
            selected_role = st.radio(
                "I am using AI Legal Assistant as a:",
                options=list(VALID_USER_TYPES),
                index=0,
                horizontal=True,
            )
            if st.button("Save & Continue", type="primary"):
                updated_user = update_user_type(user["_id"], selected_role)
                if updated_user:
                    st.session_state["selected_user_type"] = selected_role
                    st.rerun()
            st.stop()
    except DatabaseConnectionError as exc:
        logger.error("Database connection error during authentication: %s", exc)
        st.title("AI Legal Assistant")
        st.error(
            "Authentication service is temporarily unavailable due to a database connection issue. "
            "Please check your MongoDB configuration and try again."
        )
        st.stop()
    except ValueError as exc:
        logger.error("Authentication configuration error: %s", exc)
        st.title("AI Legal Assistant")
        st.error(str(exc))
        st.stop()

    assert user is not None
    user_summary = _sanitize_user_for_session(user)
    st.session_state["current_user"] = user_summary
    _render_sidebar_user_controls(user_summary)
    return user_summary
