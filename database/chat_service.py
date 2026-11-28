"""Persistent user chat history storage and retrieval in MongoDB."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ASCENDING
from pymongo.collection import Collection

from database.mongodb import get_chat_history_collection


def _to_object_id(user_id: str | ObjectId) -> ObjectId | str:
    """Safely convert a string or ObjectId into an ObjectId if valid, else str."""
    if isinstance(user_id, ObjectId):
        return user_id
    try:
        return ObjectId(str(user_id))
    except (InvalidId, TypeError):
        return str(user_id)


def save_chat_message(
    user_id: str | ObjectId,
    question: str,
    answer: str,
    documents: list[Any] | None = None,
    col: Collection[Any] | None = None,
) -> dict[str, Any]:
    """Save a user question, AI answer, and referenced source citations to MongoDB."""
    if not user_id:
        raise ValueError("user_id is required to save a chat message.")

    citations: list[dict[str, Any]] = []
    for doc in documents or []:
        metadata = (
            getattr(doc, "metadata", {})
            if hasattr(doc, "metadata")
            else (doc.get("metadata", {}) if isinstance(doc, dict) else {})
        )
        page_content = (
            getattr(doc, "page_content", "")
            if hasattr(doc, "page_content")
            else (doc.get("page_content", "") if isinstance(doc, dict) else str(doc))
        )

        citations.append(
            {
                "source": str(metadata.get("source", "Unknown Source")),
                "page": str(metadata.get("page", "N/A")),
                "content": str(page_content),
            }
        )

    record: dict[str, Any] = {
        "user_id": _to_object_id(user_id),
        "question": str(question or "").strip(),
        "answer": str(answer or "").strip(),
        "citations": citations,
        "created_at": datetime.now(timezone.utc),
    }

    collection = col if col is not None else get_chat_history_collection()
    res = collection.insert_one(record)
    record["_id"] = res.inserted_id
    return record


def get_user_chat_history(
    user_id: str | ObjectId,
    limit: int = 200,
    col: Collection[Any] | None = None,
) -> list[dict[str, Any]]:
    """Fetch persistent chat history for a specific user, sorted from oldest to newest."""
    if not user_id:
        return []

    collection = col if col is not None else get_chat_history_collection()
    uid = _to_object_id(user_id)
    query = {"$or": [{"user_id": uid}, {"user_id": str(user_id)}]}
    cursor = collection.find(query).sort("created_at", ASCENDING).limit(limit)
    return list(cursor)


def clear_user_chat_history(
    user_id: str | ObjectId,
    col: Collection[Any] | None = None,
) -> int:
    """Clear chat messages for a specific user only."""
    if not user_id:
        return 0

    collection = col if col is not None else get_chat_history_collection()
    uid = _to_object_id(user_id)
    query = {"$or": [{"user_id": uid}, {"user_id": str(user_id)}]}
    result = collection.delete_many(query)
    return result.deleted_count
