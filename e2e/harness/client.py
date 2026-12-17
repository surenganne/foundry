"""Scenario runner: executes JSON-described HTTP steps and returns normalised recordings.

Step keys: id, method, path, auth (none|api_key|session), query, json, raw_body, headers,
           capture {var: "dotted.path"}, expect_status (sanity check only; the golden is the oracle).
Strings may use {{VAR}} placeholders: constants.json + ADMIN_PASSWORD + captured values.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .normalize import Normalizer

PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
MISSING_UUID = "00000000-0000-4000-8000-0000000000ff"  # used when a capture finds nothing, so later steps still run


def _sub(value: Any, variables: dict[str, str]) -> Any:
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda m: variables.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_sub(v, variables) for v in value]
    if isinstance(value, dict):
        return {k: _sub(v, variables) for k, v in value.items()}
    return value


def _dig(body: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if isinstance(body, dict) and part in body:
            body = body[part]
        else:
            return None
    return body


def _parse_body(resp: httpx.Response) -> Any:
    ctype = resp.headers.get("content-type", "")
    if "text/event-stream" in ctype:
        events = []
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                try:
                    events.append(json.loads(line[5:].strip()))
                except json.JSONDecodeError:
                    events.append(line[5:].strip())
        return {"sse": events}
    if "json" in ctype:
        try:
            return resp.json()
        except ValueError:
            return {"invalid_json": resp.text[:200]}
    return resp.text[:2000] if resp.content else None


class Runner:
    def __init__(self, base_url: str, api_key: str, admin_password: str, constants: dict[str, str]):
        self.http = httpx.Client(base_url=base_url, timeout=30.0, follow_redirects=False)
        self.api_key = api_key
        self.base_vars = {**constants, "ADMIN_PASSWORD": admin_password}
        # Cookies are managed explicitly: only `auth: session` steps send them, so "anonymous" is truly anonymous.
        self.session_cookies: dict[str, str] = {}
        self._shared: dict[str, str] = {}

    def _shared_session(self) -> dict[str, str]:
        """One login per run, reused by scenarios with `"session": "shared"` (the login route is throttled: 10/window)."""
        def cookie_header(c: dict[str, str]) -> dict[str, str]:
            return {"Cookie": "; ".join(f"{k}={v}" for k, v in c.items())}

        if self._shared:
            alive = self.http.get("/api/auth/me", headers=cookie_header(self._shared)).status_code == 200
            self.http.cookies.clear()
            if alive:
                return dict(self._shared)
        resp = self.http.post("/api/auth/local/login", json={
            "companyUuid": self.base_vars["COMPANY_A"], "identifier": "e2e-admin", "password": self.base_vars["ADMIN_PASSWORD"]})
        assert resp.status_code == 200, f"shared-session login failed with {resp.status_code}"
        self.http.cookies.clear()
        self.session_cookies.clear()
        self._store_cookies(resp)
        self._shared = dict(self.session_cookies)
        return dict(self._shared)

    def _store_cookies(self, resp: httpx.Response) -> None:
        for raw in resp.headers.get_list("set-cookie"):
            name_value, *attrs = [p.strip() for p in raw.split(";")]
            name, _, value = name_value.partition("=")
            expired = any(a.lower() == "max-age=0" for a in attrs)
            if value == "" or expired:
                self.session_cookies.pop(name, None)
            else:
                self.session_cookies[name] = value

    def run_scenario(self, scenario: dict) -> dict:
        self.http.cookies.clear()
        self.session_cookies.clear()
        if scenario.get("session") == "shared":
            self.session_cookies.update(self._shared_session())
        variables = dict(self.base_vars)
        norm = Normalizer()
        recorded = []
        for step in scenario["steps"]:
            path = _sub(step["path"], variables)
            headers = _sub(step.get("headers", {}), variables)
            auth = step.get("auth", "none")
            if auth == "api_key":
                headers.setdefault("Authorization", f"Bearer {self.api_key}")
            if auth == "session" and self.session_cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.session_cookies.items())
            kwargs: dict[str, Any] = {"params": _sub(step.get("query"), variables), "headers": headers}
            if "json" in step:
                kwargs["json"] = _sub(step["json"], variables)
            if "raw_body" in step:
                kwargs["content"] = step["raw_body"].encode()
                headers.setdefault("Content-Type", "application/json")
            resp = self.http.request(step["method"], path, **kwargs)
            self.http.cookies.clear()  # never let the client jar leak cookies into other auth modes
            self._store_cookies(resp)
            body = _parse_body(resp)
            for var, dotted in step.get("capture", {}).items():
                found = _dig(body, dotted)
                variables[var] = found if isinstance(found, str) else MISSING_UUID
            expected = step.get("expect_status")
            if expected is not None and resp.status_code != expected:
                raise AssertionError(f"[{scenario['name']}/{step['id']}] expected {expected}, got {resp.status_code}: {str(body)[:300]}")
            query = ("?" + str(resp.request.url.query, "ascii")) if resp.request.url.query else ""
            recorded.append({
                "id": step["id"],
                "request": {"method": step["method"], "path": norm.string(path + query)},
                "response": {"status": resp.status_code, "headers": norm.headers(resp.headers), "body": norm.value(body)},
            })
        return {"scenario": scenario["name"], "steps": recorded}
