from __future__ import annotations

import io
import json
import threading
import time
import unittest

from codphone.approvals import ApprovalManager
from codphone.codex import CodexAdapter


class FakeProcess:
    def __init__(self):
        self.stdin = io.BytesIO()


class ApprovalTests(unittest.TestCase):
    def test_pending_approval_waits_for_explicit_allow(self):
        manager = ApprovalManager(timeout_seconds=2)
        approval_id = manager.create(
            kind="command", title="Autorizar execução", command="pwd"
        )
        outcome = {}
        worker = threading.Thread(target=lambda: outcome.setdefault("decision", manager.wait(approval_id)))
        worker.start()
        time.sleep(0.05)
        self.assertEqual(manager.list_pending()[0]["command"], "pwd")
        self.assertTrue(manager.resolve(approval_id, "allow"))
        worker.join(timeout=1)
        self.assertEqual(outcome["decision"], "allow")
        self.assertEqual(manager.list_pending(), [])

    def test_timeout_denies_by_default(self):
        manager = ApprovalManager(timeout_seconds=0.01)
        approval_id = manager.create(kind="file", title="Alterar arquivos")
        self.assertEqual(manager.wait(approval_id), "deny")

    def test_allow_is_rejected_when_request_has_no_reviewable_details(self):
        manager = ApprovalManager()
        approval_id = manager.create(
            kind="file", title="Alterar arquivos", can_allow=False
        )
        self.assertFalse(manager.resolve(approval_id, "allow"))
        self.assertTrue(manager.resolve(approval_id, "deny"))
        self.assertEqual(manager.wait(approval_id), "deny")

    def test_invalid_decision_is_rejected(self):
        manager = ApprovalManager()
        approval_id = manager.create(kind="command", title="Executar")
        self.assertFalse(manager.resolve(approval_id, "acceptForSession"))
        self.assertTrue(manager.resolve(approval_id, "deny"))
        self.assertEqual(manager.wait(approval_id), "deny")

    def test_codex_command_request_is_answered_after_mobile_decision(self):
        manager = ApprovalManager(timeout_seconds=2)
        adapter = CodexAdapter.__new__(CodexAdapter)
        adapter.approvals = manager
        process = FakeProcess()
        event = {
            "id": 77,
            "method": "item/commandExecution/requestApproval",
            "params": {
                "itemId": "item-1", "threadId": "thread-1", "turnId": "turn-1",
                "command": ["pwd"], "cwd": "/home/test", "reason": "Verificar diretório"
            },
        }
        worker = threading.Thread(target=adapter._handle_server_request, args=(process, event, {}))
        worker.start()
        deadline = time.time() + 1
        while not manager.list_pending() and time.time() < deadline:
            time.sleep(0.01)
        pending = manager.list_pending()
        self.assertEqual(pending[0]["command"], "pwd")
        manager.resolve(pending[0]["id"], "allow")
        worker.join(timeout=1)
        response = json.loads(process.stdin.getvalue().decode().strip())
        self.assertEqual(response["id"], 77)
        self.assertEqual(response["result"]["decision"], "accept")


    def test_cancel_all_denies_and_wakes_pending_approvals(self):
        manager = ApprovalManager(timeout_seconds=10)
        approval_id = manager.create(kind="command", title="Aprovação pendente", command="pwd")
        outcome = {}
        worker = threading.Thread(target=lambda: outcome.setdefault("decision", manager.wait(approval_id)))
        worker.start()
        time.sleep(0.03)
        self.assertEqual(manager.cancel_all(), 1)
        worker.join(timeout=1)
        self.assertEqual(outcome.get("decision"), "deny")
        self.assertEqual(manager.list_pending(), [])

    def test_permission_escalation_is_denied_without_broadening_sandbox(self):
        adapter = CodexAdapter.__new__(CodexAdapter)
        adapter.approvals = ApprovalManager()
        process = FakeProcess()
        adapter._handle_server_request(process, {
            "id": 9,
            "method": "item/permissions/requestApproval",
            "params": {"permissions": {"network": {"enabled": True}}},
        }, {})
        response = json.loads(process.stdin.getvalue().decode().strip())
        self.assertEqual(response["result"], {"permissions": {}, "scope": "turn"})


if __name__ == "__main__":
    unittest.main()
