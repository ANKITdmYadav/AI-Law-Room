"""Authentication package for Google OIDC, MongoDB users, JWT sessions, and Resend emails."""

from auth.authentication import logout_user, require_authentication

__all__ = [
    "logout_user",
    "require_authentication",
]
