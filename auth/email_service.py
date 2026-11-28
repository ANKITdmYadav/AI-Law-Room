"""Welcome email delivery via Resend for first-time user registrations."""

from __future__ import annotations

import html
import logging
import os
from typing import Any

from pymongo.collection import Collection
import resend
import streamlit as st

from auth.user_service import update_welcome_email_status

logger = logging.getLogger(__name__)

WELCOME_SUBJECT = "Welcome to AI Legal Assistant!"


def _read_resend_config() -> tuple[str, str]:
    """Read Resend API key and sender address from Streamlit secrets or environment."""
    api_key = ""
    from_email = ""

    try:
        if "resend" in st.secrets:
            resend_secrets = st.secrets["resend"]
            api_key = str(resend_secrets.get("api_key", "")).strip()
            from_email = str(resend_secrets.get("from_email", "")).strip()
    except Exception:
        pass

    if not api_key:
        api_key = (os.getenv("RESEND_API_KEY") or "").strip()
    if not from_email:
        from_email = (os.getenv("RESEND_FROM_EMAIL") or "").strip()

    return api_key, from_email


def _build_welcome_text(name: str) -> str:
    """Build the plain-text welcome email body."""
    first_name = (name or "User").strip().split()[0]
    return (
        f"Hello {first_name},\n\n"
        "Welcome to AI Legal Assistant!\n\n"
        "Your account has been successfully created.\n\n"
        "You can now:\n"
        "- Upload legal PDF documents.\n"
        "- Ask questions about legal documents.\n"
        "- Retrieve relevant legal provisions.\n"
        "- Get AI-assisted answers with supporting legal references.\n\n"
        "Thank you for joining us!\n\n"
        "Best regards,\n"
        "AI Legal Assistant Team"
    )


def _build_welcome_html(name: str) -> str:
    """Build the HTML welcome email body with escaped user name."""
    first_name = html.escape((name or "User").strip().split()[0])
    return (
        f"<p>Hello {first_name},</p>"
        "<p><strong>Welcome to AI Legal Assistant!</strong></p>"
        "<p>Your account has been successfully created.</p>"
        "<p>You can now:</p>"
        "<ul>"
        "<li>Upload legal PDF documents.</li>"
        "<li>Ask questions about legal documents.</li>"
        "<li>Retrieve relevant legal provisions.</li>"
        "<li>Get AI-assisted answers with supporting legal references.</li>"
        "</ul>"
        "<p>Thank you for joining us!</p>"
        "<p>Best regards,<br>AI Legal Assistant Team</p>"
    )


def send_welcome_email(
    user: dict[str, Any],
    is_new_user: bool,
    users_col: Collection[Any] | None = None,
    api_key: str | None = None,
    from_email: str | None = None,
) -> str:
    """Send a welcome email only on first-time registration.

    Email failures are recorded in MongoDB and never block registration.
    Returns one of: `"sent"`, `"failed"`, `"skipped"`, `"already_sent"`.
    """
    if not is_new_user:
        return "skipped"

    if user.get("welcome_email_status") == "sent":
        return "already_sent"

    recipient_email = str(user.get("email", "")).strip()
    user_id = user.get("_id")
    user_name = str(user.get("name", "User")).strip()

    cfg_api_key, cfg_from_email = _read_resend_config()
    resolved_api_key = (api_key if api_key is not None else cfg_api_key).strip()
    resolved_from_email = (
        from_email if from_email is not None else cfg_from_email
    ).strip()

    if (
        not recipient_email
        or not resolved_api_key
        or not resolved_from_email
        or "YOUR_RESEND_API_KEY" in resolved_api_key
        or "yourdomain.com" in resolved_from_email
    ):
        logger.warning("Resend configuration is missing or placeholder; skipping welcome email.")
        if user_id is not None:
            try:
                update_welcome_email_status(user_id, "failed", users_col=users_col)
            except Exception as db_exc:
                logger.warning("Failed to record email failure status: %s", db_exc)
        return "failed"

    try:
        resend.api_key = resolved_api_key
        resend.Emails.send(
            {
                "from": resolved_from_email,
                "to": [recipient_email],
                "subject": WELCOME_SUBJECT,
                "text": _build_welcome_text(user_name),
                "html": _build_welcome_html(user_name),
            }
        )
        if user_id is not None:
            update_welcome_email_status(user_id, "sent", users_col=users_col)
        return "sent"
    except Exception as exc:
        logger.warning("Failed to send welcome email via Resend: %s", exc)
        if user_id is not None:
            try:
                update_welcome_email_status(user_id, "failed", users_col=users_col)
            except Exception as db_exc:
                logger.warning("Failed to record email failure status: %s", db_exc)
        return "failed"
