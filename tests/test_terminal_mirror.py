from __future__ import annotations

import io
import unittest
from pathlib import Path
from unittest.mock import patch

from codphone.codex import CodexAdapter


class TerminalMirrorTests(unittest.TestCase):
    def test_command_and_live_output_are_mirrored_to_existing_stdout(self):
        adapter = CodexAdapter(Path('/tmp/workspace'), Path('/tmp/thread-id'))
        output = io.StringIO()
        with patch('codphone.adapters.codex.sys.stdout', output):
            adapter._mirror_terminal_event({
                'method': 'item/started',
                'params': {'item': {
                    'id': 'cmd-1',
                    'type': 'commandExecution',
                    'command': 'clear',
                    'cwd': '/tmp/workspace',
                }},
            })
            adapter._mirror_terminal_event({
                'method': 'item/commandExecution/outputDelta',
                'params': {'itemId': 'cmd-1', 'delta': 'resultado\n'},
            })
            adapter._mirror_terminal_event({
                'method': 'item/completed',
                'params': {'item': {
                    'id': 'cmd-1',
                    'type': 'commandExecution',
                    'status': 'completed',
                    'exitCode': 0,
                    'durationMs': 1250,
                }},
            })
        text = output.getvalue()
        self.assertIn('$ clear', text)
        self.assertIn('diretório: /tmp/workspace', text)
        self.assertIn('resultado', text)
        self.assertIn('saída=0', text)
        self.assertIn('duração=1.25s', text)
        adapter.close()

    def test_terminal_control_sequences_are_printed_as_text_not_executed(self):
        adapter = CodexAdapter(Path('/tmp/workspace'), Path('/tmp/thread-id'))
        output = io.StringIO()
        with patch('codphone.adapters.codex.sys.stdout', output):
            adapter._mirror_terminal_event({
                'method': 'item/started',
                'params': {'item': {
                    'id': 'cmd-2', 'type': 'commandExecution',
                    'command': ['clear'], 'cwd': '/tmp',
                }},
            })
            adapter._mirror_terminal_event({
                'method': 'item/commandExecution/outputDelta',
                'params': {'itemId': 'cmd-2', 'delta': '\x1b[2J\x1b[H'},
            })
        text = output.getvalue()
        self.assertIn(r'\x1b[2J', text)
        self.assertNotIn('\x1b', text)
        adapter.close()

    def test_terminal_output_is_bounded_and_does_not_interrupt_codex(self):
        adapter = CodexAdapter(Path('/tmp/workspace'), Path('/tmp/thread-id'))
        output = io.StringIO()
        with patch('codphone.adapters.codex.sys.stdout', output), patch(
            'codphone.adapters.codex.MAX_TERMINAL_OUTPUT_CHARS', 32
        ):
            adapter._mirror_terminal_event({
                'method': 'item/started',
                'params': {'item': {
                    'id': 'cmd-3', 'type': 'commandExecution',
                    'command': 'python huge_output.py', 'cwd': '/tmp',
                }},
            })
            adapter._mirror_terminal_event({
                'method': 'item/commandExecution/outputDelta',
                'params': {'itemId': 'cmd-3', 'delta': 'x' * 100},
            })
        text = output.getvalue()
        self.assertIn('[saída adicional omitida no terminal', text)
        self.assertLess(len(text), 500)
        adapter.close()

    def test_app_server_stream_loop_forwards_command_events_to_terminal(self):
        adapter = CodexAdapter(Path('/tmp/workspace'), Path('/tmp/thread-id'))
        adapter._thread_id = 'thread-1'
        # This unit test bypasses process startup/profile canaries. Supply the
        # explicit profile that production sets before a turn can be sent.
        adapter._permission_profile_id = 'phonecode-test-profile'
        adapter._proc = object()
        adapter._ensure_process = lambda: (True, 0.0, 0.0, [])
        events = [
            {'method': 'item/started', 'params': {'item': {
                'id': 'cmd-stream', 'type': 'commandExecution',
                'command': 'printf hello', 'cwd': '/tmp/workspace',
            }}},
            {'method': 'item/commandExecution/outputDelta', 'params': {
                'itemId': 'cmd-stream', 'delta': 'hello\n',
            }},
            {'method': 'item/completed', 'params': {'item': {
                'id': 'cmd-stream', 'type': 'commandExecution',
                'status': 'completed', 'exitCode': 0, 'durationMs': 20,
            }}},
            {'method': 'turn/completed', 'params': {'turn': {'status': 'completed'}}},
        ]
        output = io.StringIO()
        with patch.object(CodexAdapter, '_rpc', return_value=({}, [])), \
             patch.object(CodexAdapter, '_read_json_line', side_effect=events), \
             patch.object(adapter, '_record_metrics'), \
             patch('codphone.adapters.codex.sys.stdout', output):
            adapter._stream_message_locked('execute the command', lambda _event: None)
        mirrored = output.getvalue()
        self.assertIn('$ printf hello', mirrored)
        self.assertIn('hello', mirrored)
        self.assertIn('saída=0', mirrored)
        adapter._proc = None
        adapter.close()


if __name__ == '__main__':
    unittest.main()
