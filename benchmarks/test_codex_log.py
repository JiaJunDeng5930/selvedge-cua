"""Cases observed when a Codex desktop chat is created from a controller."""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from codex_log import SessionWatcher, read_trial


MARKER = "1234"
PROMPT = f"Benchmark run ID: {MARKER}\n\nAttach the specified file."


def record(kind, offset, **payload):
    return {
        "type": kind,
        "timestamp": f"2026-12-04T06:12:{offset:02}.000Z",
        "payload": payload,
    }


def write_records(path, records):
    with path.open("w", encoding="utf-8") as handle:
        for row in records:
            handle.write(json.dumps(row) + "\n")


class DesktopRolloutTests(unittest.TestCase):
    def test_controller_submission_uses_only_the_primary_chat_and_nested_mcp_item(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            day = root / datetime.now().astimezone().strftime("%Y/%m/%d")
            day.mkdir(parents=True)
            guardian = day / "rollout-z-approval.jsonl"
            main = day / "rollout-a-desktop.jsonl"
            write_records(guardian, [
                record("session_meta", 0, id="review", thread_source="guardian_review",
                       parent_thread_id="controller", source={"subagent": {"other": "guardian"}}),
                record("event_msg", 1, type="task_started", turn_id="review-turn"),
                record("response_item", 2, type="message", role="user", content=PROMPT),
            ])
            write_records(main, [
                record("session_meta", 1, id="desktop", cli_version="0.171", source="vscode",
                       thread_source="agent_created_thread"),
                record("event_msg", 2, type="task_started", turn_id="attachment"),
                record("turn_context", 2, turn_id="attachment", model="gpt-6.2-sol", effort="medium"),
                record("response_item", 3, type="function_call_output", name="create_thread",
                       namespace="codex_app", output=f"<codex_delegation>\n<input>{PROMPT}</input>"),
                record("response_item", 4, type="custom_tool_call", name="exec",
                       input="text(ALL_TOOLS.filter(t => t.name.includes('selvedge')))"),
                record("response_item", 5, type="custom_tool_call", name="exec",
                       input="text(await tools.mcp__selvedge_cua_mcp__run({code: 'return help()'}))"),
                record("event_msg", 7, type="item_completed", turn_id="attachment",
                       started_at_ms=1796364725123,
                       item={"type": "McpToolCall", "server": "selvedge-cua-mcp", "tool": "run"}),
                record("response_item", 7, type="function_call", name="wait", namespace="functions"),
                record("event_msg", 8, type="token_count", info={"total_token_usage": {
                    "input_tokens": 230, "cached_input_tokens": 110, "output_tokens": 25}}),
                record("event_msg", 9, type="task_complete", turn_id="attachment",
                       last_agent_message="Attached."),
            ])
            watcher = SessionWatcher(root, MARKER, 0)
            self.assertEqual(watcher.find(), main)
            self.assertIsNone(read_trial(guardian, MARKER, "selvedge_cua_mcp"))
            trial = read_trial(main, MARKER, "selvedge_cua_mcp")
            self.assertEqual(trial["session"], "desktop")
            self.assertEqual(trial["context"]["effort"], "medium")
            self.assertEqual(trial["previous_turns"], 0)
            self.assertEqual(trial["first_action"], 1796364725.123)
            self.assertEqual(trial["outside_tools"], [])
            self.assertEqual(trial["usage"]["total_tokens"], 255)
            self.assertTrue(trial["usage"]["complete"])

    def test_wrapper_with_a_shell_execution_is_outside_the_trial(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "rollout.jsonl"
            write_records(path, [
                record("session_meta", 0, id="desktop"),
                record("event_msg", 1, type="task_started", turn_id="manual"),
                record("response_item", 2, type="message", role="user", content=PROMPT),
                record("response_item", 3, type="custom_tool_call", name="exec",
                       input="await tools['exec_command']({cmd: 'ls'})"),
                record("event_msg", 4, type="item_completed", turn_id="manual",
                       item={"type": "CommandExecution"}),
                record("event_msg", 5, type="turn_aborted", turn_id="manual"),
            ])
            trial = read_trial(path, MARKER, "selvedge_cua_mcp")
            self.assertIn("exec_command", trial["outside_tools"])
            self.assertIn("CommandExecution", trial["outside_tools"])
            self.assertEqual(trial["status"], "interrupted")


if __name__ == "__main__":
    unittest.main()
