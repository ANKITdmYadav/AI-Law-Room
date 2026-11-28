"""User lookup, registration, and login tracking in MongoDB."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.collection import Collection
from pymongo.errors import DuplicateKeyError

from database.mongodb import get_users_collection


DEFAULT_USER_TYPE = "Student / General User"
VALID_USER_TYPES = ("Student / General User", "Lawyer")


def _resolve_users_collection(users_col: Collection[Any] | None) -> Collection[Any]:
    """Return the supplied users collection or obtain the default one."""
    return users_col if users_col is not None else get_users_collection()


def _to_object_id(user_id: str | ObjectId) -> ObjectId | None:
    """Safely convert a string or ObjectId into an ObjectId."""
    if isinstance(user_id, ObjectId):
        return user_id
    try:
        return ObjectId(str(user_id))
    except (InvalidId, TypeError):
        return None


def get_user_by_google_id(
    google_id: str,
    users_col: Collection[Any] | None = None,
) -> dict[str, Any] | None:
    """Fetch a user document by Google `sub` identifier."""
    if not google_id:
        return None
    col = _resolve_users_collection(users_col)
    return col.find_one({"google_id": str(google_id)})


def get_user_by_id(
    user_id: str | ObjectId,
    users_col: Collection[Any] | None = None,
) -> dict[str, Any] | None:
    """Fetch a user document by MongoDB `_id`."""
    oid = _to_object_id(user_id)
    if oid is None:
        return None
    col = _resolve_users_collection(users_col)
    return col.find_one({"_id": oid})


def update_user_type(
    user_id: str | ObjectId,
    user_type: str,
    users_col: Collection[Any] | None = None,
) -> dict[str, Any] | None:
    """Update the user_type (role) for a user in MongoDB."""
    oid = _to_object_id(user_id)
    if oid is None:
        return None
    clean_type = str(user_type or "").strip()
    if clean_type not in VALID_USER_TYPES:
        clean_type = DEFAULT_USER_TYPE
    col = _resolve_users_collection(users_col)
    return col.find_one_and_update(
        {"_id": oid},
        {"$set": {"user_type": clean_type}},
        return_document=ReturnDocument.AFTER,
    )


def register_or_login_user(
    google_id: str,
    name: str,
    email: str,
    user_type: str | None = None,
    users_col: Collection[Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Register a first-time Google user or update last_login for an existing user.

    Never stores profile pictures or image URLs.
    Stores user_type ('Student / General User' or 'Lawyer').
    Returns `(user_document, is_new_user)`.
    """
    clean_google_id = str(google_id or "").strip()
    clean_email = str(email or "").strip()
    clean_name = str(name or "").strip() or (
        clean_email.split("@")[0] if "@" in clean_email else "User"
    )
    clean_user_type = str(user_type or "").strip()
    if clean_user_type not in VALID_USER_TYPES:
        clean_user_type = DEFAULT_USER_TYPE

    if not clean_google_id or not clean_email:
        raise ValueError("Verified Google user ID (sub) and email are required.")

    col = _resolve_users_collection(users_col)
    now = datetime.now(timezone.utc)

    existing = col.find_one({"google_id": clean_google_id})
    if existing is not None:
        update_fields: dict[str, Any] = {
            "last_login": now,
            "name": clean_name,
            "email": clean_email,
        }
        # If existing record does not have user_type, set it
        if user_type and (not existing.get("user_type") or user_type in VALID_USER_TYPES):
            update_fields["user_type"] = clean_user_type

        updated = col.find_one_and_update(
            {"_id": existing["_id"]},
            {"$set": update_fields},
            return_document=ReturnDocument.AFTER,
        )
        return updated or existing, False

    new_user_doc: dict[str, Any] = {
        "google_id": clean_google_id,
        "name": clean_name,
        "email": clean_email,
        "user_type": clean_user_type,
        "provider": "google",
        "is_active": True,
        "created_at": now,
        "last_login": now,
        "welcome_email_status": "pending",
    }

    try:
        insert_result = col.insert_one(new_user_doc)
        new_user_doc["_id"] = insert_result.inserted_id
        return new_user_doc, True
    except DuplicateKeyError:
        # Handle concurrent first-login race cleanly without creating duplicates
        update_fields = {
            "last_login": now,
            "name": clean_name,
            "email": clean_email,
        }
        if user_type and clean_user_type in VALID_USER_TYPES:
            update_fields["user_type"] = clean_user_type

        updated = col.find_one_and_update(
            {"google_id": clean_google_id},
            {"$set": update_fields},
            return_document=ReturnDocument.AFTER,
        )
        if updated is None:
            raise
        return updated, False


def update_welcome_email_status(
    user_id: str | ObjectId,
    status: str,
    users_col: Collection[Any] | None = None,
) -> None:
    """Update the `welcome_email_status` field for a user in MongoDB."""
    oid = _to_object_id(user_id)
    if oid is None:
        return
    col = _resolve_users_collection(users_col)
    col.update_one(
        {"_id": oid},
        {"$set": {"welcome_email_status": status}},
    )


def is_user_active(user: dict[str, Any] | None) -> bool:
    """Return True if the user record exists and is marked active."""
    return bool(user and user.get("is_active", False))
