from __future__ import annotations

import unittest

from codphone.adapters import AgentRegistry, CodexAdapter


class FakeAdapter:
    def __init__(self, agent_id: str, name: str):
        self.agent_id = agent_id
        self.display_name = name
        self.closed = False

    def status(self):
        return {"available": True}

    def stream_message(self, message, emit):
        emit({"type": "delta", "text": message})
        return message

    def send_message(self, message):
        return message

    def get_conversation_history(self):
        return []

    def delete_conversation(self):
        return True

    def close(self):
        self.closed = True


class AgentRegistryTests(unittest.TestCase):
    def test_register_describe_and_select(self):
        first = FakeAdapter("first", "Primeiro")
        second = FakeAdapter("second", "Segundo")
        registry = AgentRegistry([first])
        registry.register(second)
        self.assertEqual(registry.active, first)
        self.assertTrue(registry.select("second"))
        self.assertEqual(registry.active, second)
        self.assertEqual([row["id"] for row in registry.describe()], ["first", "second"])
        self.assertTrue(registry.describe()[1]["active"])
        registry.close()
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)

    def test_duplicate_ids_are_rejected(self):
        registry = AgentRegistry([FakeAdapter("same", "Um")])
        with self.assertRaises(ValueError):
            registry.register(FakeAdapter("same", "Dois"))

    def test_current_codex_adapter_implements_contract(self):
        adapter = CodexAdapter("/tmp/codphone-workspace", "/tmp/codphone-thread")
        registry = AgentRegistry([adapter])
        self.assertEqual(registry.active.agent_id, "codex")
        registry.close()


if __name__ == "__main__":
    unittest.main()
