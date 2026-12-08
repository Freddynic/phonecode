"""0.11.0: avisos para o app Android (done / aprovação / erro) por long-poll."""
from __future__ import annotations

import threading
import time
import unittest

from codphone.approvals import ApprovalManager
from codphone.notifications import MAX_WAIT_SECONDS, NotificationHub


class NotificationHubTests(unittest.TestCase):
    def test_first_poll_returns_position_without_replaying_history(self):
        hub = NotificationHub()
        hub.publish("done", "a", "b")
        seq, events = hub.wait_after(-1, 5)
        self.assertEqual((seq, events), (1, []))

    def test_returns_only_newer_events_and_waits_for_the_next_one(self):
        hub = NotificationHub()
        hub.publish("done", "um", "x")
        seq, events = hub.wait_after(0, 1)
        self.assertEqual([e["title"] for e in events], ["um"])
        started = time.monotonic()
        seq, events = hub.wait_after(seq, 0.3)
        self.assertEqual(events, [])
        self.assertGreaterEqual(time.monotonic() - started, 0.25)

        result: list = []
        waiter = threading.Thread(target=lambda: result.append(hub.wait_after(seq, 5)))
        waiter.start()
        time.sleep(0.15)
        hub.publish("approval", "dois", "y")
        waiter.join(3)
        self.assertEqual(result[0][0], 2)
        self.assertEqual([e["kind"] for e in result[0][1]], ["approval"])

    def test_client_ahead_of_a_restarted_server_is_told_the_new_position(self):
        hub = NotificationHub()
        self.assertEqual(hub.wait_after(99, 5), (0, []))

    def test_wait_is_capped_and_history_is_bounded(self):
        hub = NotificationHub(max_events=3)
        for number in range(10):
            hub.publish("done", str(number), "")
        seq, events = hub.wait_after(0, 0)
        self.assertEqual(seq, 10)
        self.assertEqual([e["seq"] for e in events], [8, 9, 10])
        self.assertLessEqual(MAX_WAIT_SECONDS, 25)

    def test_events_hold_no_conversation_text_fields_beyond_short_title_and_text(self):
        hub = NotificationHub()
        hub.publish("done", "t" * 500, "x" * 500)
        event = hub.wait_after(0, 0)[1][0]
        self.assertEqual(set(event), {"seq", "kind", "title", "text", "at"})
        self.assertLessEqual(len(event["title"]), 80)
        self.assertLessEqual(len(event["text"]), 200)


class ApprovalHookTests(unittest.TestCase):
    def test_creating_an_approval_calls_the_hook_and_a_failing_hook_does_not_block(self):
        manager = ApprovalManager(timeout_seconds=5)
        seen = []
        manager.on_created = lambda item: seen.append(item.title)
        manager.create(kind="command", title="Rodar comando", command="ls")
        self.assertEqual(seen, ["Rodar comando"])

        def broken(item):
            raise RuntimeError("falhou")

        manager.on_created = broken
        self.assertTrue(manager.create(kind="command", title="Outro", command="ls"))


if __name__ == "__main__":
    unittest.main()
