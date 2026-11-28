"""Database package for MongoDB Atlas connectivity and collections."""

from database.mongodb import (
    DatabaseConnectionError,
    ensure_indexes,
    get_chat_history_collection,
    get_database,
    get_mongo_client,
    get_sessions_collection,
    get_users_collection,
)
from database.chat_service import (
    clear_user_chat_history,
    get_user_chat_history,
    save_chat_message,
)

__all__ = [
    "DatabaseConnectionError",
    "clear_user_chat_history",
    "ensure_indexes",
    "get_chat_history_collection",
    "get_database",
    "get_mongo_client",
    "get_sessions_collection",
    "get_user_chat_history",
    "get_users_collection",
    "save_chat_message",
]
