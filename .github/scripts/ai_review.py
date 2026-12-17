#!/usr/bin/env python3
"""
Automated PR Code Reviewer powered by the Google Gemini API.
Uses only Python standard library modules so requirements.txt stays minimal.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

COMMENT_MARKER = "<!-- flightsearch-ai-review -->"
MAX_DIFF_CHARS = 60_000
MAX_RETRIES = 10
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
BASE_RETRY_DELAY_SECONDS = 15
MAX_RETRY_DELAY_SECONDS = 60


def get_pr_diff(base_ref: str) -> str:
    """Return the unified git diff between origin/<base_ref> and HEAD."""
    cmd = ["git", "diff", f"origin/{base_ref}...HEAD", "--", "."]
    diff = subprocess.check_output(cmd, text=True, errors="replace")
    if len(diff) > MAX_DIFF_CHARS:
        diff = (
            diff[:MAX_DIFF_CHARS]
            + f"\n\n... [Diff truncated at {MAX_DIFF_CHARS} characters] ..."
        )
    return diff


def load_agents_rules() -> str:
    """Load AGENTS.md if available to enforce project-specific guidelines."""
    if not os.path.exists("AGENTS.md"):
        return ""
    with open("AGENTS.md", "r", encoding="utf-8") as f:
        return f.read()


def call_gemini_review(
    api_key: str,
    model: str,
    pr_title: str,
    diff: str,
    agents_rules: str,
) -> str:
    """Send the PR diff and project rules to the Gemini REST API."""
    prompt = f"""Du bist ein erfahrener Senior-Python-Entwickler und Security-Reviewer für das Repository FlightSearch.
Prüfe den folgenden Pull-Request-Diff streng anhand der Projektregeln aus AGENTS.md.

## Projektregeln (AGENTS.md)
{agents_rules or "Keine AGENTS.md gefunden."}

## Pull Request Titel
{pr_title}

## Git Diff
```diff
{diff}
```

## Deine Aufgabe
Erstelle ein präzises, technisches Code-Review auf Deutsch mit exakt diesen Abschnitten:
1. **Zusammenfassung** (1–2 Sätze zu den Änderungen)
2. **Kritische Punkte (Bugs, Sicherheit, Datenschutz)** (nur echte Probleme nennen; falls keine vorliegen, kurz bestätigen)
3. **Verbesserungsvorschläge (Architektur, Tests, Code-Qualität)** (kurze, konkrete Stichpunkte mit Dateinamen)
4. **Fazit** (eine Zeile: `✅ Bereit zum Merge`, `⚠️ Kleine Anpassungen empfohlen` oder `❌ Änderungen erforderlich`)

Halte dich kurz, konkret und konstruktiv. Wiederhole keinen unveränderten Code.
"""

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    data = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                break
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_HTTP_CODES or attempt == MAX_RETRIES:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after and retry_after.isdigit():
                delay = min(int(retry_after), MAX_RETRY_DELAY_SECONDS)
            else:
                delay = min(BASE_RETRY_DELAY_SECONDS * attempt, MAX_RETRY_DELAY_SECONDS)
            print(
                f"Gemini API returned HTTP {exc.code} (attempt {attempt}/{MAX_RETRIES}). "
                f"Retrying in {delay}s...",
                flush=True,
            )
            time.sleep(delay)
        except (TimeoutError, urllib.error.URLError) as exc:
            if attempt == MAX_RETRIES:
                raise
            delay = min(BASE_RETRY_DELAY_SECONDS * attempt, MAX_RETRY_DELAY_SECONDS)
            print(
                f"Transient network/timeout error during Gemini API call ({exc}) "
                f"(attempt {attempt}/{MAX_RETRIES}). Retrying in {delay}s...",
                flush=True,
            )
            time.sleep(delay)

    candidates = (data or {}).get("candidates", [])
    if not candidates:
        raise RuntimeError(f"Gemini returned no candidates: {data}")

    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts).strip()


def github_api_request(
    url: str,
    token: str,
    method: str = "GET",
    body: Optional[dict] = None,
) -> dict | list:
    """Execute an authenticated GitHub REST API request."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FlightSearch-AI-Reviewer",
    }
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def upsert_pr_comment(repo: str, pr_number: str, token: str, review_markdown: str) -> None:
    """Create or update a single marked AI review comment on the Pull Request."""
    full_body = f"{COMMENT_MARKER}\n## 🤖 Gemini AI Code Review\n\n{review_markdown}\n"
    comments_url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments?per_page=100"
    comments = github_api_request(comments_url, token, method="GET")

    existing_id = None
    if isinstance(comments, list):
        for comment in comments:
            if COMMENT_MARKER in (comment.get("body") or ""):
                existing_id = comment.get("id")
                break

    if existing_id:
        patch_url = f"https://api.github.com/repos/{repo}/issues/comments/{existing_id}"
        github_api_request(patch_url, token, method="PATCH", body={"body": full_body})
        print(f"Updated existing AI review comment #{existing_id}.")
    else:
        post_url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
        github_api_request(post_url, token, method="POST", body={"body": full_body})
        print(f"Posted new AI review comment on PR #{pr_number}.")


def main() -> int:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print(
            "::warning::GEMINI_API_KEY secret is not configured. "
            "Skipping AI code review. Add GEMINI_API_KEY in GitHub Repository Secrets to enable it."
        )
        return 0

    github_token = os.getenv("GITHUB_TOKEN", "").strip()
    repo = os.getenv("GITHUB_REPOSITORY", "").strip()
    pr_number = os.getenv("PR_NUMBER", "").strip()
    pr_title = os.getenv("PR_TITLE", "").strip()
    base_ref = os.getenv("BASE_REF", "main").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()

    if not all([github_token, repo, pr_number]):
        print("Missing required GitHub Actions environment variables.", file=sys.stderr)
        return 1

    diff = get_pr_diff(base_ref)
    if not diff.strip():
        print("Empty PR diff; nothing to review.")
        return 0

    agents_rules = load_agents_rules()
    try:
        review_text = call_gemini_review(
            api_key=api_key,
            model=model,
            pr_title=pr_title,
            diff=diff,
            agents_rules=agents_rules,
        )
        upsert_pr_comment(repo=repo, pr_number=pr_number, token=github_token, review_markdown=review_text)
    except urllib.error.HTTPError as exc:
        error_body = exc.read().decode("utf-8", errors="replace")
        print(f"HTTP error during AI review ({exc.code}): {error_body[:500]}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Unexpected error during AI review: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
