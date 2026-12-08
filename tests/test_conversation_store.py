from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from codphone.conversation import ConversationStore, ConversationStoreError


class ConversationStoreTests(unittest.TestCase):
    def test_transcript_survives_store_recreation_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state" / "conversation_history.json"
            store = ConversationStore(path)
            store.append("user", "pergunta")
            store.append("assistant", "resposta")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            restored = ConversationStore(path)
            self.assertEqual([m["text"] for m in restored.snapshot()["messages"]], ["pergunta", "resposta"])

    def test_replace_imports_provider_history_oldest_first(self):
        with tempfile.TemporaryDirectory() as temp:
            store = ConversationStore(Path(temp) / "history.json")
            snapshot = store.replace([
                {"role": "user", "text": "primeiro"},
                {"role": "assistant", "text": "segundo"},
            ])
            self.assertEqual([m["text"] for m in snapshot["messages"]], ["primeiro", "segundo"])

    def test_clear_removes_transcript_file_and_content(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.json"
            store = ConversationStore(path)
            store.append("user", "conteúdo privado")
            store.clear()
            self.assertFalse(path.exists())
            self.assertEqual(store.snapshot()["messages"], [])

    def test_rejects_corrupt_history_instead_of_silently_replacing_it(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.json"
            path.write_text("not json", encoding="utf-8")
            with self.assertRaises(ConversationStoreError):
                ConversationStore(path)

    def test_history_file_permissions_are_restricted_on_load(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "history.json"
            store = ConversationStore(path)
            store.append("user", "privado")
            path.chmod(0o644)
            restored = ConversationStore(path)
            self.assertEqual(restored.snapshot()["messages"][0]["text"], "privado")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_refuses_symlink_history_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "outside.json"
            target.write_text('{"messages": []}', encoding="utf-8")
            path = root / "history.json"
            path.symlink_to(target)
            with self.assertRaisesRegex(ConversationStoreError, "arquivo regular seguro"):
                ConversationStore(path)


if __name__ == "__main__":
    unittest.main()
