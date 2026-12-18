"""GitHub pull-request linking: the read-only API client, URL parsing, signature check and payload summarising.

This is NOT a tracker `Provider` (those mirror one task to one issue). It reuses the connector building blocks: the
token lives in an `IntegrationConnection` (provider "github") as an AES-GCM envelope and every call goes through
`SafeHttp` with the single allowed host api.github.com. Nothing here touches the database; nothing logs the token.
Webhook payload URLs are never fetched: only `owner/repo` + number from the payload are used.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.integrations.base import AccountInfo, Credentials
from app.integrations.errors import ProviderError
from app.integrations.http import SafeHttp, raise_for_status

ALLOWED_HOSTS = ("api.github.com",)
API = "https://api.github.com"
# Tests inject an httpx.MockTransport here (same idea as the `transport` argument of the tracker adapters).
transport: httpx.AsyncBaseTransport | None = None

CHECK_ORDER = ("none", "passing", "pending", "failing")  # increasing severity
REVIEW_ORDER = ("none", "approved", "changes_requested")  # increasing severity
_FAILING = {"failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"}
_PASSING = {"success", "neutral", "skipped"}
_NAME = r"[A-Za-z0-9_.-]{1,100}"
_PATH = re.compile(rf"^/({_NAME})/({_NAME})/pull/([0-9]{{1,9}})/?$")
_REPO = re.compile(rf"^{_NAME}/{_NAME}$")
UUID_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?![0-9a-f])")


@dataclass(frozen=True)
class PullRequestInfo:
    repo: str
    number: int
    title: str
    state: str  # open | closed
    merged: bool
    draft: bool
    head_branch: str
    head_sha: str
    author: str
    body: str = ""
    checks: str | None = None  # None = unknown (webhook payloads carry no check data)
    reviews: str | None = None  # none | approved | changes_requested; None = unknown (same reason)

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/pull/{self.number}"


def parse_pr_url(url: str) -> tuple[str, int] | None:
    """`https://github.com/owner/repo/pull/N` -> ("owner/repo", N). Anything else (http, other hosts, userinfo, ports,
    extra path segments) is None. Query and fragment are ignored: the API URL is rebuilt from the parsed parts."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or (parts.hostname or "").lower() != "github.com" or parts.username or parts.password:
        return None
    if port is not None:
        return None
    m = _PATH.match(parts.path)
    if m is None or m.group(1) in (".", "..") or m.group(2) in (".", ".."):
        return None
    return f"{m.group(1)}/{m.group(2)}", int(m.group(3))


def valid_repo(full_name: Any) -> bool:
    return (
        isinstance(full_name, str)
        and _REPO.match(full_name) is not None
        and not any(p in (".", "..") for p in full_name.split("/"))
    )


def verify_signature(secrets_: Iterable[str], headers: Mapping[str, str], body: bytes) -> bool:
    """`X-Hub-Signature-256: sha256=<hex hmac of the RAW body>`, constant-time, every secret evaluated."""
    got = {k.lower(): v for k, v in headers.items()}.get("x-hub-signature-256", "")
    ok = False
    for secret in secrets_:
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        ok = hmac.compare_digest(expected.encode(), got.encode()) or ok
    return ok


def find_task_uuids(*texts: str | None, limit: int = 20) -> list[str]:
    """Lower-case canonical UUIDs mentioned in a PR title, body or head branch (deduplicated, in order)."""
    found: dict[str, None] = {}
    for text in texts:
        for m in UUID_RE.finditer(text or ""):
            found[m.group(0)] = None
    return list(found)[:limit]


def worst_check(values: Iterable[str]) -> str:
    return max(values, key=CHECK_ORDER.index, default="none")


def summarize_reviews(reviews: Iterable[Mapping[str, Any]]) -> str:
    """Each reviewer's latest decisive review counts (comments do not change a verdict; a dismissal clears it).
    Any outstanding change request beats approvals; no decision at all is `none`."""
    latest: dict[str, str] = {}
    for r in reviews:  # GitHub returns them oldest first
        state = str(r.get("state") or "").upper()
        who = str((r.get("user") or {}).get("login") or "")
        if who and state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[who] = state
    decisions = {"approved" if s == "APPROVED" else "changes_requested" for s in latest.values() if s != "DISMISSED"}
    return max(decisions, key=REVIEW_ORDER.index, default="none")


def summarize_check_runs(runs: Iterable[Mapping[str, Any]]) -> str:
    """failing beats pending beats passing; no runs at all is `none`."""
    states: list[str] = []
    for run in runs:
        if run.get("status") != "completed":
            states.append("pending")
        elif run.get("conclusion") in _FAILING:
            states.append("failing")
        elif run.get("conclusion") in _PASSING:
            states.append("passing")
        else:
            states.append("pending")  # completed without a conclusion we know: do not claim success
    return worst_check(states)


def summarize_check_suite(suite: Mapping[str, Any]) -> str:
    return summarize_check_runs([suite])


def pr_from_payload(pr: Mapping[str, Any], repo: str) -> PullRequestInfo | None:
    """Parse the pull-request object shared by the REST API and the `pull_request` webhook. None when malformed."""
    try:
        head = pr.get("head") or {}
        user = pr.get("user") or {}
        number = pr["number"]
        if not isinstance(number, int) or isinstance(number, bool) or not valid_repo(repo):
            return None
        return PullRequestInfo(
            repo=repo,
            number=number,
            title=str(pr.get("title") or "")[:500],
            state="open" if pr.get("state") == "open" else "closed",
            merged=bool(pr.get("merged")),
            draft=bool(pr.get("draft")),
            head_branch=str(head.get("ref") or "")[:250],
            head_sha=str(head.get("sha") or "")[:64],
            author=str(user.get("login") or "")[:100],
            body=str(pr.get("body") or "")[:20000],
        )
    except (KeyError, TypeError, AttributeError):
        return None


def _headers(creds: Credentials) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {creds.access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "foundry-pr-links",
    }


def _status_error(response: httpx.Response) -> None:
    code = response.status_code
    if code == 404:
        raise ProviderError("not_found", "Pull request not found, or the token cannot access that repository")
    if code in (401, 403):
        raise ProviderError("auth", f"GitHub rejected the token or it lacks access (HTTP {code})")
    raise_for_status(response)


async def _get(http: SafeHttp, creds: Credentials, path: str, params: Mapping[str, str] | None = None) -> Any:
    response = await http.request("GET", f"{API}{path}", headers=_headers(creds), params=params)
    _status_error(response)
    try:
        return response.json()
    except ValueError:
        raise ProviderError("permanent", "GitHub returned an unreadable response") from None


class GitHubVerifier:
    """Just enough of the Provider surface for `services.integrations.create_connection` (verify + key/name)."""

    key = "github"
    display_name = "GitHub"

    async def verify(self, creds: Credentials) -> AccountInfo:
        async with SafeHttp(ALLOWED_HOSTS, transport=transport) as http:
            data = await _get(http, creds, "/user")
        login = str(data.get("login") or "") if isinstance(data, dict) else ""
        if not login:
            raise ProviderError("permanent", "GitHub did not return an account for this token")
        return AccountInfo(account_id=login, display_name=f"GitHub ({login})"[:120], config={"login": login})


GITHUB = GitHubVerifier()


async def fetch_pull_request(creds: Credentials, repo: str, number: int) -> PullRequestInfo:
    """PR state plus a check summary (check-runs of the head commit) and a review verdict. Raises ProviderError."""
    if not valid_repo(repo):
        raise ProviderError("config", "Invalid repository name")
    async with SafeHttp(ALLOWED_HOSTS, transport=transport) as http:
        data = await _get(http, creds, f"/repos/{repo}/pulls/{number}")
        info = pr_from_payload(data, repo) if isinstance(data, dict) else None
        if info is None or info.number != number:
            raise ProviderError("permanent", "GitHub returned an unexpected pull request payload")
        checks = "none"
        if re.fullmatch(r"[0-9a-fA-F]{7,64}", info.head_sha):
            runs = await _get(http, creds, f"/repos/{repo}/commits/{info.head_sha}/check-runs", {"per_page": "100"})
            if isinstance(runs, dict) and isinstance(runs.get("check_runs"), list):
                checks = summarize_check_runs(r for r in runs["check_runs"] if isinstance(r, dict))
        reviews = "none"
        found = await _get(http, creds, f"/repos/{repo}/pulls/{number}/reviews", {"per_page": "100"})
        if isinstance(found, list):  # first 100 reviews only, like check runs
            reviews = summarize_reviews(r for r in found if isinstance(r, dict))
    return PullRequestInfo(**{**info.__dict__, "checks": checks, "reviews": reviews})
