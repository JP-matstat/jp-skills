"""Thin, dependency-free client for the OpenCode V2 HTTP API.

All traffic goes through the `opencode api` CLI, which discovers the running
OpenCode service and handles authentication for us. That keeps this tool
dependency-free and means it always talks to the same service the user's TUI
uses.
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ApiError, CallTimeout, TurnError, TurnTimeout

DEFAULT_CALL_TIMEOUT = 120.0
GENERATE_TIMEOUT = 600.0


@dataclass(frozen=True)
class ModelRef:
    """A provider/model reference, optionally with a variant (provider/model#variant)."""

    provider: str
    model: str
    variant: str | None = None

    @classmethod
    def parse(cls, spec: str) -> ModelRef:
        text = spec.strip()
        if "/" not in text:
            raise ValueError(
                f"model {spec!r} must look like 'provider/model' or 'provider/model#variant'"
            )
        provider, rest = text.split("/", 1)
        variant: str | None = None
        if "#" in rest:
            rest, variant = rest.split("#", 1)
            variant = variant.strip() or None
        provider = provider.strip()
        rest = rest.strip()
        if not provider or not rest:
            raise ValueError(f"model {spec!r} must look like 'provider/model'")
        return cls(provider=provider, model=rest, variant=variant)

    @property
    def base(self) -> str:
        return f"{self.provider}/{self.model}"

    def payload(self) -> dict[str, str]:
        out = {"providerID": self.provider, "id": self.model}
        if self.variant:
            out["variant"] = self.variant
        return out

    def __str__(self) -> str:
        return f"{self.base}#{self.variant}" if self.variant else self.base


class OpencodeAPI:
    """Small wrapper around `opencode api` covering the calls a roundtable needs."""

    def __init__(self, binary: str = "opencode", retry_delay: float = 1.5) -> None:
        self.binary = binary
        self.retry_delay = retry_delay

    # -- internals ---------------------------------------------------------

    def _run(self, args: list[str], timeout: float | None) -> str:
        command = [self.binary, "api", *args]
        try:
            process = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise ApiError(
                f"`{self.binary}` is not on PATH; install OpenCode or set ROUNDTABLE_OPENCODE"
            ) from exc
        if process.returncode != 0:
            detail = (process.stderr or process.stdout or "").strip()
            if len(detail) > 1500:
                detail = detail[:1500] + "…"
            raise ApiError(f"`{' '.join(command)}` failed (exit {process.returncode}): {detail}")
        return process.stdout

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        retry: bool = False,
        timeout: float | None = DEFAULT_CALL_TIMEOUT,
    ) -> Any:
        args = [method, path]
        if body is not None:
            args += ["-d", json.dumps(body)]
        attempts = 2 if retry else 1
        last_error: ApiError | None = None
        for attempt in range(attempts):
            try:
                raw = self._run(args, timeout)
                if not raw.strip():
                    return None
                try:
                    return json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ApiError(
                        f"`opencode api {method} {path}` returned non-JSON output: {raw[:300]!r}"
                    ) from exc
            except subprocess.TimeoutExpired as exc:
                raise CallTimeout(
                    f"`opencode api {method} {path}` timed out after {timeout}s"
                ) from exc
            except ApiError as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    time.sleep(self.retry_delay)
        assert last_error is not None
        raise last_error

    @staticmethod
    def _location_query(location: Path) -> str:
        return "location[directory]=" + urllib.parse.quote(str(location), safe="")

    # -- service / catalog -------------------------------------------------

    def server_info(self) -> dict[str, Any]:
        data = self._request("get", "/api/info", retry=True)
        return data if isinstance(data, dict) else {}

    def agents(self, location: Path) -> list[dict[str, Any]]:
        path = f"/api/agent?{self._location_query(location)}"
        data = self._request("get", path, retry=True)
        return list(data.get("data") or []) if isinstance(data, dict) else []

    def models(self, location: Path) -> list[dict[str, Any]]:
        path = f"/api/model?{self._location_query(location)}"
        data = self._request("get", path, retry=True)
        return list(data.get("data") or []) if isinstance(data, dict) else []

    # -- sessions ----------------------------------------------------------

    def create_session(
        self,
        *,
        title: str,
        agent: str,
        model: ModelRef,
        location: Path,
    ) -> str:
        data = self._request(
            "post",
            "/api/session",
            {
                "title": title,
                "agent": agent,
                "model": model.payload(),
                "location": {"directory": str(location)},
            },
        )
        try:
            return str(data["data"]["id"])
        except (KeyError, TypeError) as exc:
            raise ApiError(f"unexpected create-session response: {data!r}") from exc

    def delete_session(self, session_id: str) -> None:
        self._request("delete", f"/api/session/{session_id}")

    def session_cost(self, session_id: str) -> float:
        """Return the cost OpenCode reports for one session, in USD."""
        data = self._request("get", f"/api/session/{session_id}", retry=True)
        payload = data.get("data") if isinstance(data, dict) else None
        if not isinstance(payload, dict):
            raise ApiError(f"unexpected session response: {data!r}")
        try:
            return float(payload.get("cost") or 0.0)
        except (TypeError, ValueError) as exc:
            raise ApiError(f"unexpected session cost: {payload.get('cost')!r}") from exc

    def prompt(self, session_id: str, text: str) -> float:
        """Admit one user message; returns its admission timestamp in epoch ms."""
        data = self._request("post", f"/api/session/{session_id}/prompt", {"text": text})
        try:
            return float(data["data"]["time"]["created"])
        except (KeyError, TypeError, ValueError):
            return 0.0

    def wait(self, session_id: str, timeout: float) -> None:
        """Block until the session is idle again."""
        try:
            self._request("post", f"/api/experimental/session/{session_id}/wait", timeout=timeout)
        except CallTimeout:
            self.interrupt(session_id)
            raise TurnTimeout(f"the turn exceeded {timeout:.0f}s and was interrupted") from None

    def interrupt(self, session_id: str) -> None:
        try:
            self._request("post", f"/api/session/{session_id}/interrupt?resume=false")
        except ApiError:
            pass

    def latest_reply(self, session_id: str, after_ms: float) -> str | None:
        """Return the newest assistant text created at/after ``after_ms``, if any."""
        path = f"/api/session/{session_id}/message?order=desc&limit=8"
        data = self._request("get", path, retry=True)
        messages = list(data.get("data") or []) if isinstance(data, dict) else []
        for message in messages:
            if message.get("type") != "assistant":
                continue
            created = float((message.get("time") or {}).get("created") or 0)
            if created < after_ms:
                return None
            error = message.get("error")
            if error:
                raise TurnError(f"model error: {error.get('message') or error}")
            if message.get("finish") == "error":
                raise TurnError("the model finished with an error")
            parts = [
                str(part.get("text") or "").strip()
                for part in message.get("content") or []
                if part.get("type") == "text"
            ]
            text = "\n\n".join(part for part in parts if part)
            if not text:
                raise TurnError("the agent produced no text")
            return text
        return None

    def take_turn(self, session_id: str, text: str, timeout: float) -> str:
        admitted = self.prompt(session_id, text)
        self.wait(session_id, timeout)
        reply = self.latest_reply(session_id, admitted)
        if reply is None:
            raise TurnError("the session went idle without producing a reply")
        return reply

    # -- stateless generation ---------------------------------------------

    def generate(self, prompt: str, model: ModelRef, *, timeout: float = GENERATE_TIMEOUT) -> str:
        data = self._request(
            "post",
            "/api/experimental/generate",
            {"prompt": prompt, "model": model.payload()},
            timeout=timeout,
        )
        try:
            text = str(data["data"]["text"])
        except (KeyError, TypeError) as exc:
            raise ApiError(f"unexpected generate response: {data!r}") from exc
        if not text.strip():
            raise ApiError("the model returned an empty generation")
        return text
