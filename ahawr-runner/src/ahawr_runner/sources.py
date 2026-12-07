"""Where the dashboard reads runs from.

* :class:`RunnerSource` — ahawr-runner's read-only ``/v1/runs`` API (Claude Code runs of every
  role and provider).
* :class:`HermesSource` — a Hermes Agent API server (``/api/sessions``): AHAWR's Hermes
  sessions, with the model's reasoning, tool calls and tool results as Hermes persisted them.

Both return the same run summaries and activity entries, so the page renders them alike.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from .events import MAX_TEXT, _clip, _content_text, _tool_input
from .export import rag_blocks
from .titles import role_of, title_of

HERMES_PREFIX = "hermes:"
ACTIVE_SECONDS = 90  # a Hermes session touched this recently counts as running
#: names Hermes records an ahawr-retrieval search under: the MCP tool, and the CLI its
#: terminal toolset runs
SEARCH_TOOL_NAMES = frozenset({"ahawr_search", "ahawr-search"})
#: first word of a terminal command that means the run searched the retrieval service
SEARCH_COMMAND_WORD = "ahawr-search"
#: seconds one GET /v1/providers request waits before it is a timeout
PROVIDERS_REQUEST_TIMEOUT_SECONDS = 10.0
#: tries for a transient providers failure; the loop cannot run past this bound
PROVIDERS_MAX_ATTEMPTS = 3
#: seconds between tries, multiplied by the attempt number (1 s, 2 s), never past the bound
PROVIDERS_RETRY_DELAY_SECONDS = 1.0
#: seconds POST /v1/runs/{run_id}/stop waits for the gateway to answer the stop
HERMES_STOP_TIMEOUT_SECONDS = 30.0


def _iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, int | float):
        return datetime.fromtimestamp(float(value), UTC).isoformat(timespec="seconds")
    return str(value)


def _epoch(value: Any) -> float:
    if isinstance(value, int | float):
        return float(value)
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def _duration_ms(session: dict[str, Any]) -> int | None:
    """Wall time of a Hermes session: start to end, or start to the last activity while open."""
    start = session.get("started_at")
    end = session.get("ended_at") or session.get("last_active")
    if start is None or end is None:
        return None
    return max(0, round((_epoch(end) - _epoch(start)) * 1000))


def _context_tokens(session: dict[str, Any]) -> int | None:
    """Tokens of the last model request, from the usage counters the session carries.

    shortcut: Hermes reports only session-wide totals, never the usage of one request, so the
    prompt side of those totals split over the API calls stands in for the last request, the
    way claude_cli.final_context_tokens does for a gateway without per-request usage; upgrade
    when the gateway reports per-request usage."""
    prompt = sum(
        int(session.get(key) or 0)
        for key in ("input_tokens", "cache_read_tokens", "cache_write_tokens")
    )
    if not prompt:
        return None
    return prompt // max(int(session.get("api_call_count") or 1), 1)


class SourceError(Exception):
    pass


class RunnerAuthError(SourceError):
    """401 or 403 from the runner: the API key is missing or rejected."""


class RunnerNotFoundError(SourceError):
    """404 from the runner: the endpoint is not there (an older runner build)."""


class RunnerServerError(SourceError):
    """4xx/5xx from the runner: it answered with an error page."""


class RunnerTimeoutError(SourceError):
    """the request outlived PROVIDERS_REQUEST_TIMEOUT_SECONDS."""


class RunnerNetworkError(SourceError):
    """the request never reached the runner (connection or transport failure)."""


class RunnerResponseError(SourceError):
    """the runner answered, but the body was not JSON or carried no providers list."""


def _check(response: httpx.Response, what: str) -> Any:
    if response.status_code == 404:
        return None
    if response.status_code in (401, 403):
        raise SourceError(f"{what}: {response.status_code} (check the API key)")
    if response.status_code >= 400:
        raise SourceError(f"{what}: HTTP {response.status_code} {response.text[:200]}")
    return response.json()


def _rows(body: Any, key: str) -> list[dict[str, Any]]:
    """List rows of a Hermes response: ``data`` (API server) or ``sessions``/``messages``."""
    if not isinstance(body, dict):
        return []
    rows = body.get("data")
    if rows is None:
        rows = body.get(key)
    return [r for r in rows or [] if isinstance(r, dict)]


class RunnerSource:
    """ahawr-runner's own run list and activity logs."""

    name = "ahawr-runner"

    def __init__(self, client: httpx.AsyncClient, url: str, api_key: str = "") -> None:
        self.client = client
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    async def list_runs(
        self, limit: int, session_id: str, role: str, status: str
    ) -> list[dict[str, Any]]:
        params = {"limit": str(limit), "session_id": session_id, "role": role, "status": status}
        response = await self.client.get(
            f"{self.url}/v1/runs",
            params={k: v for k, v in params.items() if v},
            headers=self.headers,
        )
        body = _check(response, "ahawr-runner") or {"runs": []}
        runs: list[dict[str, Any]] = body["runs"]
        for run in runs:
            run["source"] = run.get("source") or "claude-code"
            run["updated_at"] = run.get("started_at") or run.get("created_at")
        return runs

    async def list_providers(self) -> list[dict[str, Any]]:
        """Provider rows of the runner's ``GET /v1/providers``, typed errors, bounded retries.

        The API key rides only in this backend request's header. A failure never comes back
        as an empty list: 401/403, 404, an other 4xx/5xx, a timeout, a network failure and a
        body that is not a providers list each raise their own SourceError subclass. Only a
        transient failure (timeout, network, 5xx) is retried, at most PROVIDERS_MAX_ATTEMPTS
        times, with PROVIDERS_RETRY_DELAY_SECONDS * attempt between tries."""
        error: SourceError | None = None
        for attempt in range(1, PROVIDERS_MAX_ATTEMPTS + 1):
            try:
                response = await self.client.get(
                    f"{self.url}/v1/providers",
                    headers=self.headers,
                    timeout=PROVIDERS_REQUEST_TIMEOUT_SECONDS,
                )
            except httpx.TimeoutException as exc:
                error = RunnerTimeoutError(
                    f"ahawr-runner: /v1 providers timed out after "
                    f"{PROVIDERS_REQUEST_TIMEOUT_SECONDS} s (attempt {attempt}): {exc}"
                )
            except httpx.HTTPError as exc:
                error = RunnerNetworkError(f"ahawr-runner: /v1 providers request failed: {exc}")
            else:
                if response.status_code in (401, 403):
                    raise RunnerAuthError(
                        f"ahawr-runner: /v1 providers: {response.status_code} (check the API key)"
                    )
                if response.status_code == 404:
                    raise RunnerNotFoundError("ahawr-runner: /v1 providers is not there (404)")
                elif response.status_code >= 500:
                    error = RunnerServerError(
                        f"ahawr-runner: /v1 providers: HTTP {response.status_code} "
                        f"{response.text[:200]}"
                    )
                elif response.status_code >= 400:
                    raise RunnerServerError(
                        f"ahawr-runner: /v1 providers: HTTP {response.status_code} "
                        f"{response.text[:200]}"
                    )
                else:
                    try:
                        body = response.json()
                    except ValueError as exc:
                        raise RunnerResponseError(
                            f"ahawr-runner: /v1 providers answered invalid JSON: {exc}"
                        ) from exc
                    providers = body.get("providers") if isinstance(body, dict) else None
                    if not isinstance(providers, list):
                        raise RunnerResponseError(
                            "ahawr-runner: /v1 providers answered no providers list"
                        )
                    return [row for row in providers if isinstance(row, dict)]
            if attempt < PROVIDERS_MAX_ATTEMPTS:
                await asyncio.sleep(PROVIDERS_RETRY_DELAY_SECONDS * attempt)
        # the bounded loop ran at least once, so error is set; the `or` keeps the type exact
        raise error or SourceError("ahawr-runner: /v1 providers: no attempt ran")

    async def events(self, run_id: str, after: int) -> dict[str, Any] | None:
        response = await self.client.get(
            f"{self.url}/v1/runs/{run_id}/events", params={"after": after}, headers=self.headers
        )
        body = _check(response, "ahawr-runner")
        if body:
            body["run"]["source"] = body["run"].get("source") or "claude-code"
        return body  # type: ignore[no-any-return]

    async def cancel(self, run_id: str) -> dict[str, Any] | None:
        """Stop a queued or running run (the Claude Code process and its tools)."""
        response = await self.client.post(
            f"{self.url}/v1/runs/{run_id}/cancel", headers=self.headers, timeout=60
        )
        body = _check(response, "ahawr-runner")
        if body:
            body["source"] = "claude-code"
        return body  # type: ignore[no-any-return]

    async def search(
        self,
        query: str,
        limit: int,
        role: list[str],
        model: list[str],
        provider: list[str],
        cwd: list[str],
        status: list[str],
        session_id: list[str],
    ) -> dict[str, Any]:
        """Search ahawr-runner's per-run event logs via its /v1/search endpoint."""
        filters = {
            "role": role,
            "model": model,
            "provider": provider,
            "cwd": cwd,
            "status": status,
            "session_id": session_id,
        }
        params: dict[str, str | list[str]] = {"q": query, "limit": str(limit)}
        for field, values in filters.items():
            active = [v for v in values if v]
            if active:
                params[field] = active
        response = await self.client.get(
            f"{self.url}/v1/search", params=params, headers=self.headers
        )
        body = _check(response, "ahawr-runner") or {"runs": [], "incomplete": False}
        for run in body.get("runs", []):
            run["source"] = run.get("source") or "claude-code"
        return body


def _parse_arguments(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {"arguments": raw}
    return raw


def _tool_outcome(text: str) -> dict[str, Any]:
    """Hermes tool results are JSON objects (``{"output", "exit_code", "error"}``,
    ``{"content", "total_lines"}``…): the readable part, and whether the call failed."""
    try:
        result = json.loads(text)
    except ValueError:
        return {"is_error": False}
    if not isinstance(result, dict):
        return {"is_error": False}
    exit_code = result.get("exit_code")
    failed = bool(result.get("error")) or (isinstance(exit_code, int) and exit_code != 0)
    for key in ("output", "content", "result", "error"):
        value = result.get(key)
        if isinstance(value, str) and value.strip():
            return {"is_error": failed, "preview": _clip(value, 2000)}
    return {"is_error": failed}


def _usage_counts(message: dict[str, Any]) -> dict[str, int]:
    """Per-request token counts of one assistant message: its usage block when the gateway kept
    one (OpenAI names ``prompt_tokens``/``completion_tokens``, the gateway's own
    ``input_tokens``/``output_tokens``), otherwise the ``token_count`` Hermes stores."""
    usage = message.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    input_tokens = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    return {"input_tokens": input_tokens, "output_tokens": output_tokens}


def hermes_entries(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Hermes session messages (OpenAI chat format) → dashboard activity entries.

    Each assistant message is one model request (a ``step``). Hermes stores when a message was
    written, so a step's duration is measured from the previous message (the request's input)
    to the answer, and a tool's from its call to its result."""
    out: list[dict[str, Any]] = []
    step = 0
    previous: float | None = None
    for message in messages:
        raw = message.get("timestamp")
        stamp = float(raw) if isinstance(raw, int | float) else None
        at = {"t": stamp} if stamp is not None else {}
        role = message.get("role")
        if message.get("display_kind") == "hidden" or role == "system":
            previous = stamp or previous
            continue
        text = _content_text(message.get("content"))
        if role == "user":
            out.append({"kind": "prompt", "text": _clip(text), **at})
        elif role == "assistant":
            step += 1
            reasoning = message.get("reasoning_content") or message.get("reasoning")
            if reasoning:
                out.append({"kind": "thinking", "text": _clip(str(reasoning)), "step": step, **at})
            if text.strip():
                out.append({"kind": "text", "text": _clip(text), "step": step, **at})
            calls = message.get("tool_calls")
            if isinstance(calls, str):
                calls = _parse_arguments(calls)
            for call in calls if isinstance(calls, list) else []:
                function = call.get("function") or {}
                out.append(
                    {
                        "kind": "tool_use",
                        "id": call.get("id", ""),
                        "name": function.get("name") or call.get("name", ""),
                        "input": _tool_input(_parse_arguments(function.get("arguments"))),
                        "step": step,
                        **at,
                    }
                )
            usage = _usage_counts(message)
            output_tokens = usage["output_tokens"] or int(message.get("token_count") or 0)
            # approximate: the span comes from write timestamps, not from request timing
            entry: dict[str, Any] = {
                "kind": "step",
                "step": step,
                "input_tokens": usage["input_tokens"],
                "output_tokens": output_tokens,
                "finish_reason": message.get("finish_reason") or "",
                "approximate": True,
            }
            if previous is not None and stamp is not None:
                entry["started"] = previous
                entry["duration_ms"] = max(0, round((stamp - previous) * 1000))
                seconds = stamp - previous
                if seconds > 0 and output_tokens:
                    entry["tokens_per_s"] = round(output_tokens / seconds, 1)
            elif stamp is not None:
                entry["started"] = stamp
            out.append(entry)
        elif role == "tool":
            out.append(
                {
                    "kind": "tool_result",
                    "id": message.get("tool_call_id", ""),
                    "name": message.get("tool_name") or "",
                    **_tool_outcome(text),
                    "text": _clip(text, MAX_TEXT),
                    **at,
                }
            )
        previous = stamp or previous
    return out


def _rag_counts(messages: list[dict[str, Any]]) -> tuple[int, int]:
    """Retrieved-context blocks and their chunks in a session's user messages.

    Counted on the stored text rather than on the activity entry: a prompt entry is clipped at
    MAX_TEXT, so a block past that point stays invisible to the page."""
    blocks = 0
    chunks = 0
    for message in messages:
        if message.get("role") != "user" or message.get("display_kind") == "hidden":
            continue
        for block in rag_blocks(_content_text(message.get("content"))):
            blocks += 1
            chunks += len(block["chunks"])
    return blocks, chunks


def _search_calls(entries: list[dict[str, Any]]) -> int:
    """Retrieval searches a Hermes session made through tools: the MCP tool ``ahawr_search`` or a
    terminal command starting with the ``ahawr-search`` CLI. shortcut: the command is read from
    whichever string argument the call carries; upgrade when the gateway fixes the argument name."""
    calls = 0
    for entry in entries:
        if entry.get("kind") != "tool_use":
            continue
        if entry.get("name") in SEARCH_TOOL_NAMES:
            calls += 1
            continue
        arguments = entry.get("input")
        values = list(arguments.values()) if isinstance(arguments, dict) else [arguments]
        for value in values:
            if not isinstance(value, str):
                continue
            if value.strip().split(maxsplit=1)[:1] == [SEARCH_COMMAND_WORD]:
                calls += 1
                break
    return calls


class HermesSource:
    """Sessions of a Hermes Agent API server (``API_SERVER_KEY``)."""

    name = "hermes"
    PAGE = 500
    MAX_MESSAGES = 5000

    def __init__(
        self, client: httpx.AsyncClient, url: str, api_key: str = "", session_source: str = ""
    ) -> None:
        self.client = client
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.session_source = session_source
        self._described: dict[str, tuple[str, str]] = {}  # session id → (role, title)
        self._gate = asyncio.Semaphore(6)

    async def _get(self, path: str, **params: Any) -> Any:
        response = await self.client.get(f"{self.url}{path}", params=params, headers=self.headers)
        return _check(response, "Hermes")

    async def _describe(self, session_id: str) -> None:
        """Role and task title from the session's first user message (it never changes)."""
        async with self._gate:
            body = await self._get(
                f"/api/sessions/{session_id}/messages", limit=5, offset=0, order="oldest"
            )
        first = next((m for m in _rows(body, "messages") if m.get("role") == "user"), None)
        if first is not None:
            text = _content_text(first.get("content"))
            self._described[session_id] = (role_of(text), title_of(text))

    def _summary(self, session: dict[str, Any]) -> dict[str, Any]:
        sid = str(session.get("id"))
        role, title = self._described.get(sid, (role_of(session.get("preview") or ""), ""))
        last = session.get("last_active") or session.get("started_at")
        active = not session.get("ended_at") and time.time() - _epoch(last) < ACTIVE_SECONDS
        actual_cost = session.get("actual_cost_usd")
        cost = actual_cost or session.get("estimated_cost_usd")
        context = _context_tokens(session)
        # context and an estimated cost are derived from the counters, not reported directly:
        # name them so the page can show "≈" like hermes_entries does for step timing
        approximate: list[str] = []
        if context is not None:
            approximate.append("context_tokens")
        if cost is not None and actual_cost is None:
            approximate.append("cost_usd")
        return {
            "run_id": HERMES_PREFIX + sid,
            "kind": "hermes",
            "source": "hermes",
            "title": title or session.get("title") or session.get("preview") or sid,
            "status": "running" if active else ("completed" if session.get("ended_at") else "idle"),
            "role": role,
            "model": session.get("model") or "",
            "requested_model": session.get("model") or "",
            "provider": "hermes",
            "session_id": sid,
            "claude_session_id": "",
            "cwd": "",
            "created_at": _iso(session.get("started_at")),
            "started_at": _iso(session.get("started_at")),
            "finished_at": _iso(session.get("ended_at")),
            "updated_at": _iso(last),
            "num_turns": session.get("api_call_count"),
            "duration_ms": _duration_ms(session),
            "cost_usd": cost,
            "context_tokens": context,
            "approximate_fields": approximate,
            "tokens": {
                "input": session.get("input_tokens"),
                "output": session.get("output_tokens"),
                "cache_read": session.get("cache_read_tokens"),
                "cache_write": session.get("cache_write_tokens"),
                "reasoning": session.get("reasoning_tokens"),
            },
            "message_count": session.get("message_count"),
            "tool_call_count": session.get("tool_call_count"),
            "error": None,
            "live": False,
        }

    async def list_runs(
        self, limit: int, session_id: str, role: str, status: str
    ) -> list[dict[str, Any]]:
        if session_id:
            one = await self._get(f"/api/sessions/{session_id}")
            session = (one or {}).get("session") or one
            sessions = [session] if session and session.get("id") else []
        else:
            params: dict[str, Any] = {"limit": min(limit, 200)}
            if self.session_source:
                params["source"] = self.session_source
            body = await self._get("/api/sessions", **params)
            if body is None:
                raise SourceError("Hermes: this version has no /api/sessions (update Hermes)")
            sessions = _rows(body, "sessions")
        missing = [str(s["id"]) for s in sessions if str(s.get("id")) not in self._described]
        await asyncio.gather(*(self._describe(sid) for sid in missing), return_exceptions=True)
        runs = [self._summary(s) for s in sessions]
        return [
            r
            for r in runs
            if (not role or r["role"] == role) and (not status or r["status"] == status)
        ]

    async def _messages(self, sid: str) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = []
        while len(messages) < self.MAX_MESSAGES:
            body = await self._get(
                f"/api/sessions/{sid}/messages",
                limit=self.PAGE,
                offset=len(messages),
                order="oldest",
            )
            page = _rows(body, "messages")
            messages += page
            if len(page) < self.PAGE:
                break
        return messages

    async def events(self, run_id: str, after: int) -> dict[str, Any] | None:
        sid = run_id.removeprefix(HERMES_PREFIX)
        meta = await self._get(f"/api/sessions/{sid}")
        session = (meta or {}).get("session") or meta
        if not session or not session.get("id"):
            return None
        # Steps are numbered over the whole session, so every poll maps all messages.
        messages = await self._messages(sid)
        entries = hermes_entries(messages)
        for index, entry in enumerate(entries):
            entry["seq"] = index + 1
        if sid not in self._described:
            await self._describe(sid)
        summary = self._summary(session)
        blocks, chunks = _rag_counts(messages)
        summary["rag_blocks"] = blocks
        summary["rag_chunks"] = chunks
        summary["search_calls"] = _search_calls(entries)
        # the message list is read only up to MAX_MESSAGES, so past that bound a zero count says
        # "not seen in what the dashboard read", not "no retrieval was attached"
        summary["messages_truncated"] = len(messages) >= self.MAX_MESSAGES
        return {
            "run": summary,
            "events": entries[after:],
            "next": len(entries),
            "live": None,
        }

    async def cancel(self, run_id: str) -> dict[str, Any] | None:
        """POST /v1/runs/{run_id}/stop on the Hermes gateway: {"run_id", "status": "stopping"}.

        shortcut: the dashboard 'hermes:' id carries the session id, the gateway stops only
        run ids it tracks, so a session id goes through _check and lands on 404; upgrade when
        the gateway gains a session stop route.
        """
        response = await self.client.post(
            f"{self.url}/v1/runs/{run_id.removeprefix(HERMES_PREFIX)}/stop",
            headers=self.headers,
            timeout=HERMES_STOP_TIMEOUT_SECONDS,
        )
        body = _check(response, "Hermes")
        if body:
            body["source"] = "hermes"
        return body  # type: ignore[no-any-return]

    async def search(
        self,
        query: str,
        limit: int,
        role: list[str],
        model: list[str],
        provider: list[str],
        cwd: list[str],
        status: list[str],
        session_id: list[str],
    ) -> dict[str, Any]:
        """Hermes text is not cheap to get (it lives in session messages, not in
        per-run event logs), so search covers Claude Code runs only."""
        return {
            "runs": [],
            "incomplete": False,
            "note": "search covers Claude Code runs only",
        }
