"""MongoDB Atlas connection management, collections, and index initialization."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import PyMongoError
import streamlit as st

load_dotenv()

DEFAULT_DATABASE_NAME = "ai_legal_assistant"
USERS_COLLECTION = "users"
USER_SESSIONS_COLLECTION = "user_sessions"
CHAT_HISTORY_COLLECTION = "chat_history"

_indexes_initialized_for: set[str] = set()


class DatabaseConnectionError(Exception):
    """Raised when MongoDB Atlas configuration is missing or unreachable."""


def _read_database_config() -> tuple[str, str]:
    """Read MongoDB URI and database name from Streamlit secrets or environment."""
    mongodb_uri = ""
    database_name = DEFAULT_DATABASE_NAME

    try:
        if "database" in st.secrets:
            db_secrets = st.secrets["database"]
            mongodb_uri = str(db_secrets.get("mongodb_uri", "")).strip()
            database_name = str(
                db_secrets.get("database_name", DEFAULT_DATABASE_NAME)
            ).strip() or DEFAULT_DATABASE_NAME
    except Exception:
        # Running outside Streamlit or without secrets.toml
        pass

    if not mongodb_uri:
        mongodb_uri = (
            os.getenv("MONGODB_URI") or os.getenv("MONGO_URI") or ""
        ).strip()

    if not mongodb_uri or "YOUR_MONGODB_ATLAS_CONNECTION_STRING" in mongodb_uri:
        raise DatabaseConnectionError(
            "MongoDB URI is not configured. Set [database].mongodb_uri in .streamlit/secrets.toml."
        )

    return mongodb_uri, database_name


@st.cache_resource(show_spinner=False)
def _create_cached_client(mongodb_uri: str) -> MongoClient[Any]:
    """Create and validate a cached MongoClient instance."""
    client: MongoClient[Any] = MongoClient(
        mongodb_uri,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        tz_aware=True,
    )
    client.admin.command("ping")
    return client


def get_mongo_client(mongodb_uri: str | None = None) -> MongoClient[Any]:
    """Return a connected MongoClient instance, raising DatabaseConnectionError on failure."""
    uri = mongodb_uri
    if not uri:
        uri, _ = _read_database_config()

    try:
        if mongodb_uri:
            client: MongoClient[Any] = MongoClient(
                uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                tz_aware=True,
            )
            client.admin.command("ping")
            return client
        return _create_cached_client(uri)
    except PyMongoError as exc:
        raise DatabaseConnectionError(
            f"Unable to connect to MongoDB Atlas: {exc}"
        ) from exc


def ensure_indexes(db: Database[Any]) -> None:
    """Create required unique, lookup, and TTL indexes on users and user_sessions."""
    users = db[USERS_COLLECTION]
    sessions = db[USER_SESSIONS_COLLECTION]

    users.create_index(
        [("google_id", ASCENDING)],
        unique=True,
        name="idx_users_google_id_unique",
    )

    sessions.create_index(
        [("jti", ASCENDING)],
        unique=True,
        name="idx_sessions_jti_unique",
    )
    sessions.create_index(
        [("user_id", ASCENDING)],
        name="idx_sessions_user_id",
    )
    sessions.create_index(
        [("expires_at", ASCENDING)],
        expireAfterSeconds=0,
        name="idx_sessions_expires_at_ttl",
    )

    chat_history = db[CHAT_HISTORY_COLLECTION]
    chat_history.create_index(
        [("user_id", ASCENDING), ("created_at", ASCENDING)],
        name="idx_chat_history_user_created",
    )


def get_database(
    mongodb_uri: str | None = None,
    database_name: str | None = None,
) -> Database[Any]:
    """Return the configured MongoDB database with required indexes ensured."""
    if mongodb_uri is None:
        uri, default_db_name = _read_database_config()
    else:
        uri = mongodb_uri
        default_db_name = DEFAULT_DATABASE_NAME

    db_name = database_name or default_db_name
    client = get_mongo_client(uri if mongodb_uri else None)
    db = client[db_name]

    cache_key = f"{uri}::{db_name}"
    if cache_key not in _indexes_initialized_for:
        try:
            ensure_indexes(db)
            _indexes_initialized_for.add(cache_key)
        except PyMongoError as exc:
            raise DatabaseConnectionError(
                f"Failed to initialize MongoDB indexes: {exc}"
            ) from exc

    return db


def get_users_collection(
    mongodb_uri: str | None = None,
    database_name: str | None = None,
) -> Collection[Any]:
    """Return the MongoDB `users` collection."""
    return get_database(mongodb_uri=mongodb_uri, database_name=database_name)[
        USERS_COLLECTION
    ]


def get_sessions_collection(
    mongodb_uri: str | None = None,
    database_name: str | None = None,
) -> Collection[Any]:
    """Return the MongoDB `user_sessions` collection."""
    return get_database(mongodb_uri=mongodb_uri, database_name=database_name)[
        USER_SESSIONS_COLLECTION
    ]


def get_chat_history_collection(
    mongodb_uri: str | None = None,
    database_name: str | None = None,
) -> Collection[Any]:
    """Return the MongoDB `chat_history` collection."""
    return get_database(mongodb_uri=mongodb_uri, database_name=database_name)[
        CHAT_HISTORY_COLLECTION
    ]
