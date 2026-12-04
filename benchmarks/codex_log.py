"""Read native Codex session records. This module never starts a Codex process."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import json
import re


COUNTS = ("input_tokens", "cached_input_tokens", "output_tokens")
WRAPPED_CALL = re.compile(r"""\btools\s*(?:\.\s*(\w+)|\[\s*['"](\w+)['"]\s*\])\s*\(""")
OTHER_EXECUTED_ITEMS = {
    "CommandExecution", "FileChange", "WebSearch", "DynamicToolCall",
    "CollabAgentToolCall", "ImageGeneration",
}


def timestamp(row):
    value = row.get("timestamp")
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def json_lines(file):
    for line in file:
        try:
            row = json.loads(line)
        except (UnicodeError, ValueError):
            continue
        if isinstance(row, dict) and isinstance(row.get("payload"), dict):
            yield row


def text_content(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
    return ""


def task_prompt(row):
    payload = row["payload"]
    if row["type"] == "response_item" and payload.get("type") == "message" and payload.get("role") == "user":
        return text_content(payload.get("content"))
    if row["type"] == "event_msg" and payload.get("type") == "user_message":
        return text_content(payload.get("message"))
    if (row["type"] == "response_item" and payload.get("type") == "function_call_output"
            and payload.get("namespace") == "codex_app" and payload.get("name") == "create_thread"):
        body = text_content(payload.get("output"))
        if body.startswith("<codex_delegation>"):
            return body
    return ""


def primary_chat(metadata):
    source = metadata.get("source")
    thread_source = metadata.get("thread_source")
    return (not metadata.get("parent_thread_id")
            and not (isinstance(source, dict) and "subagent" in source)
            and thread_source != "guardian_review")


def usage_fields(value):
    if not isinstance(value, dict) or any(type(value.get(key)) is not int or value[key] < 0 for key in COUNTS):
        return None
    if value["cached_input_tokens"] > value["input_tokens"]:
        return None
    return {key: value[key] for key in COUNTS}


def tool_name(payload):
    name = payload.get("name", "")
    namespace = payload.get("namespace") or ""
    return f"{namespace.rstrip('.')}.{name}" if namespace else name


def host_bookkeeping(name):
    return name.casefold() in ("tool_search", "tool_search.tool_search", "wait", "functions.wait")


def allowed_tool(name, server):
    normalized = name.casefold().replace("-", "_")
    server = server.casefold().replace("-", "_")
    if host_bookkeeping(normalized):
        return True
    parts = normalized.replace("__", ".").split(".")
    server_parts = server.replace("__", ".").split(".")
    return (parts[-1] == "run"
            and any(parts[index:index + len(server_parts)] == server_parts
                    for index in range(len(parts) - len(server_parts)))
            ) or (parts[-1] == "run" and len(parts) > 1 and parts[-2] == server)


@dataclass
class Turn:
    id: str | None = None
    started_at: float | None = None
    prompt_at: float | None = None
    ended_at: float | None = None
    status: str | None = None
    answer: str = ""
    context: dict = field(default_factory=dict)
    calls: list = field(default_factory=list)
    responses: dict = field(default_factory=dict)
    baseline: dict | None = None
    cumulative: dict | None = None

    def tokens(self):
        source = None
        if self.cumulative:
            baseline = self.baseline or dict.fromkeys(COUNTS, 0)
            result = {key: self.cumulative[key] - baseline[key] for key in COUNTS}
            source = "codex_cumulative"
            if usage_fields(result) is None or not (result["input_tokens"] or result["output_tokens"]):
                return None
        elif self.responses:
            result = {key: sum(response[key] for response in self.responses.values()) for key in COUNTS}
            source = "codex_per_response"
        else:
            return None
        return result | {
            "total_tokens": result["input_tokens"] + result["output_tokens"],
            "uncached_input_tokens": result["input_tokens"] - result["cached_input_tokens"],
            "source": source,
            "complete": self.status == "completed",
        }


def read_trial(path, marker, server):
    current = Turn()
    selected = None
    previous = None
    prior_turns = 0
    prior_at_selection = 0
    contexts = {}
    session_id = None
    host_version = None
    with path.open("rb") as handle:
        for row in json_lines(handle):
            outer = row["type"]
            data = row["payload"]
            kind = data.get("type")
            at = timestamp(row)
            if outer == "session_meta":
                if not primary_chat(data):
                    return None
                session_id = data.get("id")
                host_version = data.get("cli_version")
            if outer == "turn_context":
                contexts[data.get("turn_id")] = {k: data.get(k) for k in ("model", "effort")}
                if data.get("turn_id") == current.id:
                    current.context = contexts[current.id]
            if outer == "event_msg" and kind == "task_started":
                if selected is current:
                    break
                current = Turn(id=data.get("turn_id"), started_at=at, baseline=previous,
                               context=contexts.get(data.get("turn_id"), {}))
            if f"Benchmark run ID: {marker}" in task_prompt(row) and selected is None:
                selected = current
                prior_at_selection = prior_turns
                current.prompt_at = at
            if outer == "event_msg" and kind == "token_count":
                info = data.get("info") or {}
                if totals := usage_fields(info.get("total_token_usage")):
                    previous = totals
                    current.cumulative = totals
            if outer == "event_msg" and kind == "token_usage_record":
                if data.get("response_id") and (counts := usage_fields(data.get("usage"))):
                    current.responses[data["response_id"]] = counts
            if outer == "response_item" and kind in ("function_call", "custom_tool_call"):
                if selected is current:
                    if kind == "custom_tool_call" and data.get("name") == "exec":
                        # Codex Desktop emits actual executions as item events. Also retain
                        # explicit disallowed calls if the wrapper ends before an item is logged.
                        for dot, bracket in WRAPPED_CALL.findall(data.get("input", "")):
                            name = dot or bracket
                            if not allowed_tool(name, server):
                                current.calls.append({"tool": name, "at": at})
                    else:
                        current.calls.append({"tool": tool_name(data), "at": at})
            if (outer == "event_msg" and kind == "item_completed" and selected is current
                    and (not current.id or data.get("turn_id") == current.id)):
                item = data.get("item") or {}
                item_type = item.get("type")
                started = data.get("started_at_ms")
                if item_type == "McpToolCall":
                    name = f"{item.get('server')}.{item.get('tool')}"
                    current.calls.append({"tool": name, "at": started / 1000 if started else at})
                elif item_type in OTHER_EXECUTED_ITEMS:
                    current.calls.append({"tool": item_type, "at": started / 1000 if started else at})
            if outer == "response_item" and kind == "message" and data.get("role") == "assistant":
                if data.get("phase") != "commentary":
                    current.answer = text_content(data.get("content"))
            if outer == "event_msg" and kind in ("task_complete", "turn_aborted"):
                matching = not current.id or not data.get("turn_id") or current.id == data["turn_id"]
                if matching and current.status is None:
                    current.ended_at = at
                    current.status = "completed" if kind == "task_complete" else "interrupted"
                    if kind == "task_complete" and isinstance(data.get("last_agent_message"), str):
                        current.answer = data["last_agent_message"]
                    prior_turns += 1
    if selected is None:
        return None
    return {
        "session": session_id, "turn": selected.id, "previous_turns": prior_at_selection,
        "prompt_at": selected.prompt_at, "ended_at": selected.ended_at, "status": selected.status,
        "context": selected.context | {"codex_version": host_version},
        "answer": selected.answer, "usage": selected.tokens(),
        "first_action": min((c["at"] for c in selected.calls if c["at"] is not None
                             and allowed_tool(c["tool"], server)
                             and not host_bookkeeping(c["tool"])), default=None),
        "tools": selected.calls,
        "outside_tools": [c["tool"] for c in selected.calls if not allowed_tool(c["tool"], server)],
    }


class SessionWatcher:
    """Find a run marker delivered to a primary Codex chat."""

    def __init__(self, sessions, marker, since):
        self.sessions = sessions
        self.marker = marker
        self.since = since
        self.offsets = {}
        self.ignored = set()

    def find(self):
        now = datetime.now().astimezone()
        candidates = set()
        for delta in (-1, 0, 1):
            date = now + timedelta(days=delta)
            day = self.sessions / date.strftime("%Y/%m/%d")
            candidates.update(day.glob("rollout-*.jsonl"))
        for path in sorted(candidates, reverse=True):
            if path in self.ignored:
                continue
            try:
                info = path.stat()
                if info.st_mtime < self.since:
                    continue
                with path.open("rb") as handle:
                    handle.seek(self.offsets.get(path, 0))
                    while line := handle.readline():
                        if not line.endswith(b"\n"):
                            break
                        self.offsets[path] = handle.tell()
                        if b'"session_meta"' in line:
                            row = next(json_lines([line]), None)
                            if row and row["type"] == "session_meta" and not primary_chat(row["payload"]):
                                self.ignored.add(path)
                                break
                        if self.marker.encode() not in line:
                            continue
                        row = next(json_lines([line]), None)
                        if row and f"Benchmark run ID: {self.marker}" in task_prompt(row):
                            return path
            except FileNotFoundError:
                continue
        return None
