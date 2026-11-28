"""Unit tests for chat history persistence and user isolation in MongoDB."""

from __future__ import annotations

import os
import unittest
import uuid

from bson import ObjectId
from dotenv import load_dotenv

from database.chat_service import (
    clear_user_chat_history,
    get_user_chat_history,
    save_chat_message,
)
from database.mongodb import get_database, get_mongo_client

load_dotenv()


class MockDocument:
    def __init__(self, page_content: str, metadata: dict) -> None:
        self.page_content = page_content
        self.metadata = metadata


class TestChatPersistenceSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mongo_uri = (os.getenv("MONGO_URI") or os.getenv("MONGODB_URI") or "").strip()
        if not cls.mongo_uri:
            raise unittest.SkipTest("MONGO_URI not configured.")

        cls.test_db_name = f"ai_legal_assistant_chat_test_{uuid.uuid4().hex[:8]}"
        cls.client = get_mongo_client(cls.mongo_uri)
        cls.db = get_database(mongodb_uri=cls.mongo_uri, database_name=cls.test_db_name)
        cls.chat_col = cls.db["chat_history"]

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "client") and hasattr(cls, "test_db_name"):
            cls.client.drop_database(cls.test_db_name)

    def setUp(self) -> None:
        self.chat_col.delete_many({})

    def test_01_save_and_retrieve_chat_message_with_citations(self) -> None:
        user_id = ObjectId()
        mock_docs = [
            MockDocument(
                page_content="Article 14 guarantees equality before law.",
                metadata={"source": "constitution.pdf", "page": 5},
            ),
            MockDocument(
                page_content="Article 21 protects personal liberty.",
                metadata={"source": "constitution.pdf", "page": 8},
            ),
        ]

        saved = save_chat_message(
            user_id=user_id,
            question="What is Article 14?",
            answer="Article 14 ensures equality before law.",
            documents=mock_docs,
            col=self.chat_col,
        )

        self.assertIsNotNone(saved["_id"])
        self.assertEqual(saved["question"], "What is Article 14?")
        self.assertEqual(len(saved["citations"]), 2)
        self.assertEqual(saved["citations"][0]["source"], "constitution.pdf")
        self.assertEqual(saved["citations"][0]["page"], "5")

        # Retrieve history
        history = get_user_chat_history(user_id, col=self.chat_col)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["question"], "What is Article 14?")
        self.assertEqual(len(history[0]["citations"]), 2)

    def test_02_user_isolation_only_shows_own_chats(self) -> None:
        user_a = ObjectId()
        user_b = ObjectId()

        save_chat_message(
            user_id=user_a,
            question="User A Question",
            answer="User A Answer",
            documents=[],
            col=self.chat_col,
        )
        save_chat_message(
            user_id=user_b,
            question="User B Question",
            answer="User B Answer",
            documents=[],
            col=self.chat_col,
        )

        history_a = get_user_chat_history(user_a, col=self.chat_col)
        history_b = get_user_chat_history(user_b, col=self.chat_col)

        self.assertEqual(len(history_a), 1)
        self.assertEqual(history_a[0]["question"], "User A Question")

        self.assertEqual(len(history_b), 1)
        self.assertEqual(history_b[0]["question"], "User B Question")

    def test_03_clear_chat_history_only_affects_targeted_user(self) -> None:
        user_a = ObjectId()
        user_b = ObjectId()

        save_chat_message(
            user_id=user_a,
            question="Question 1",
            answer="Answer 1",
            col=self.chat_col,
        )
        save_chat_message(
            user_id=user_b,
            question="Question 2",
            answer="Answer 2",
            col=self.chat_col,
        )

        deleted = clear_user_chat_history(user_a, col=self.chat_col)
        self.assertEqual(deleted, 1)

        history_a = get_user_chat_history(user_a, col=self.chat_col)
        self.assertEqual(len(history_a), 0)

        # User B remains untouched
        history_b = get_user_chat_history(user_b, col=self.chat_col)
        self.assertEqual(len(history_b), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
