#!/usr/bin/env python3
"""
Automated PR Code Reviewer powered by the Google Gemini API.
Loads review instructions from .github/review_prompt.md and structured output
schema from .github/review_schema.json, uses SSE streaming, LOW thinking,
10-attempt retry with backoff, and automatic fallback model handling —
using only the Python standard library.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

REVIEW_PROMPT_PATH = ".github/review_prompt.md"
REVIEW_SCHEMA_PATH = ".github/review_schema.json"

MAX_DIFF_CHARS = 60_000
MAX_COMMENTS_CHARS = 12_000
MAX_RETRIES = 10
PRIMARY_ATTEMPTS = 3
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}
BASE_RETRY_DELAY_SECONDS = 10
MAX_RETRY_DELAY_SECONDS = 45
STREAM_CHUNK_TIMEOUT_SECONDS = 90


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


def load_text_file(path: str, fallback: str = "") -> str:
    """Read a UTF-8 text file if it exists, otherwise return fallback."""
    if not os.path.exists(path):
        return fallback
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def load_review_schema(path: str = REVIEW_SCHEMA_PATH) -> dict | None:
    """Load the Gemini responseSchema JSON file if present."""
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _stream_gemini_once(
    api_key: str,
    model: str,
    prompt: str,
    response_schema: dict | None = None,
) -> str:
    """Execute a single SSE-streaming Gemini generateContent call."""
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:streamGenerateContent?alt=sse"
    )
    generation_config: dict = {
        "temperature": 0.2,
        "maxOutputTokens": 2048,
        "thinkingConfig": {"thinkingLevel": "LOW"},
    }
    if response_schema:
        generation_config["responseMimeType"] = "application/json"
        generation_config["responseSchema"] = response_schema

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    chunks: list[str] = []
    with urllib.request.urlopen(req, timeout=STREAM_CHUNK_TIMEOUT_SECONDS) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if not data_str or data_str == "[DONE]":
                continue
            event = json.loads(data_str)
            for cand in event.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    if part.get("thought"):
                        continue
                    text = part.get("text")
                    if text:
                        chunks.append(text)

    result = "".join(chunks).strip()
    if not result:
        raise RuntimeError(f"Gemini ({model}) returned an empty streamed response.")
    return result


def call_gemini_review(
    api_key: str,
    model: str,
    pr_title: str,
    diff: str,
    agents_rules: str,
    review_instructions: str = "",
    response_schema: dict | None = None,
    previous_comments: str = "",
    fallback_model: str = "gemini-3.5-flash-lite",
) -> tuple[str, str]:
    """
    Send the PR diff, prior review comments, review instructions, and project rules
    to the Gemini REST API with SSE streaming, up to MAX_RETRIES attempts, and
    automatic fallback when the primary model is overloaded.
    Returns (raw_response_text, used_model).
    """
    instructions_block = (
        review_instructions
        or "Du bist ein Senior-Python-Entwickler und Security-Reviewer. Prüfe den Diff streng nach AGENTS.md auf Deutsch."
    )
    comments_section = (
        f"\n## Bisherige PR- & Review-Kommentare\n{previous_comments}\n"
        if previous_comments.strip()
        else "\n## Bisherige PR- & Review-Kommentare\nKeine bisherigen Kommentare vorhanden.\n"
    )
    prompt = f"""{instructions_block}

## Projektregeln (AGENTS.md)
{agents_rules or "Keine AGENTS.md gefunden."}

## Pull Request Titel
{pr_title}
{comments_section}
## Git Diff
```diff
{diff}
```
"""

    for attempt in range(1, MAX_RETRIES + 1):
        use_fallback = (
            bool(fallback_model)
            and fallback_model != model
            and attempt > PRIMARY_ATTEMPTS
        )
        active_model = fallback_model if use_fallback else model
        if use_fallback and attempt == PRIMARY_ATTEMPTS + 1:
            print(
                f"Primary model '{model}' unavailable after {PRIMARY_ATTEMPTS} attempts; "
                f"switching to fallback model '{fallback_model}'.",
                flush=True,
            )

        started = time.monotonic()
        try:
            print(
                f"Calling Gemini API ({active_model}, attempt {attempt}/{MAX_RETRIES})...",
                flush=True,
            )
            text = _stream_gemini_once(
                api_key=api_key,
                model=active_model,
                prompt=prompt,
                response_schema=response_schema,
            )
            elapsed = time.monotonic() - started
            print(
                f"Gemini review generated by '{active_model}' in {elapsed:.1f}s.",
                flush=True,
            )
            return text, active_model
        except urllib.error.HTTPError as exc:
            elapsed = time.monotonic() - started
            if exc.code not in RETRYABLE_HTTP_CODES or attempt == MAX_RETRIES:
                raise
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after and retry_after.isdigit():
                delay = min(int(retry_after), MAX_RETRY_DELAY_SECONDS)
            else:
                delay = min(BASE_RETRY_DELAY_SECONDS * attempt, MAX_RETRY_DELAY_SECONDS)
            print(
                f"Gemini API ({active_model}) returned HTTP {exc.code} after {elapsed:.1f}s "
                f"(attempt {attempt}/{MAX_RETRIES}). Retrying in {delay}s...",
                flush=True,
            )
            time.sleep(delay)
        except (TimeoutError, urllib.error.URLError) as exc:
            elapsed = time.monotonic() - started
            if attempt == MAX_RETRIES:
                raise
            delay = min(BASE_RETRY_DELAY_SECONDS * attempt, MAX_RETRY_DELAY_SECONDS)
            print(
                f"Transient network/timeout error on '{active_model}' after {elapsed:.1f}s ({exc}) "
                f"(attempt {attempt}/{MAX_RETRIES}). Retrying in {delay}s...",
                flush=True,
            )
            time.sleep(delay)

    raise RuntimeError("Exhausted all Gemini API retry attempts.")


def render_structured_review(raw_response: str) -> tuple[str, str, str]:
    """
    Parse a schema-conforming JSON review into (verdict, status_banner, markdown_body).
    Falls back gracefully to raw text if the response is not JSON.
    """
    try:
        parsed = json.loads(raw_response)
        if not isinstance(parsed, dict) or "verdict" not in parsed:
            raise ValueError("Missing verdict field")
    except (json.JSONDecodeError, ValueError):
        return "WARN", "", raw_response

    verdict = parsed.get("verdict", "WARN")
    summary = parsed.get("summary", "").strip()
    criteria = parsed.get("criteria") or {}
    critical = parsed.get("critical_issues") or []
    suggestions = parsed.get("suggestions") or []

    banner_map = {
        "APPROVE": "> [!TIP]\n> **Alles sieht gut aus – Bereit zum Merge!**\n\n",
        "WARN": "> [!NOTE]\n> **Kleine Anpassungen empfohlen**\n\n",
        "CHANGES_REQUESTED": "> [!CAUTION]\n> **Merge blockiert – Änderungen vor dem Merge erforderlich**\n\n",
    }
    verdict_text_map = {
        "APPROVE": "✅ Bereit zum Merge",
        "WARN": "⚠️ Kleine Anpassungen empfohlen",
        "CHANGES_REQUESTED": "❌ Änderungen erforderlich (Merge blockiert)",
    }
    criterion_status_map = {
        "PASS": "✅ OK",
        "WARN": "⚠️ Hinweis",
        "FAIL": "❌ Fehler",
    }
    criterion_labels = [
        ("security_and_privacy", "1. Sicherheit & Datenschutz"),
        ("architecture_and_maintainability", "2. Architektur & Wartbarkeit"),
        ("bugs_and_robustness", "3. Bugs, Robustheit & Datenbank"),
        ("tests_and_documentation", "4. Tests & Dokumentation"),
        ("previous_comments", "5. Bisherige PR- & Review-Kommentare"),
    ]

    lines: list[str] = [
        "### Zusammenfassung",
        summary or "Keine Zusammenfassung angegeben.",
        "",
        "### Prüfung der Kriterien",
        "| Prüfkriterium | Status | Rückmeldung |",
        "| :--- | :---: | :--- |",
    ]
    for key, label in criterion_labels:
        entry = criteria.get(key) or {}
        st = criterion_status_map.get(entry.get("status", "WARN"), "⚠️ Hinweis")
        fb = (entry.get("feedback") or "Keine Angabe.").strip().replace("\n", " ").replace("|", "\\|")
        lines.append(f"| {label} | {st} | {fb} |")

    lines.extend(["", "### Kritische Punkte (Bugs, Sicherheit, Datenschutz)"])
    if critical:
        for item in critical:
            fname = item.get("file", "general")
            lines.append(f"- **`{fname}`:** {item.get('description', '').strip()}")
    else:
        lines.append("- ✅ Keine kritischen Probleme gefunden.")

    lines.extend(["", "### Verbesserungsvorschläge"])
    if suggestions:
        for item in suggestions:
            fname = item.get("file", "general")
            lines.append(f"- **`{fname}`:** {item.get('description', '').strip()}")
    else:
        lines.append("- ✅ Alles sauber umgesetzt – keine weiteren Änderungen nötig.")

    lines.extend([
        "",
        "### Fazit",
        verdict_text_map.get(verdict, "⚠️ Kleine Anpassungen empfohlen"),
    ])

    return verdict, banner_map.get(verdict, ""), "\n".join(lines)


def github_api_request(
    url: str,
    token: str,
    method: str = "GET",
    body: dict | None = None,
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
        raw = resp.read().decode("utf-8").strip()
        if not raw:
            return {}
        return json.loads(raw)


def fetch_pr_comments(repo: str, pr_number: str, token: str) -> str:
    """Fetch existing PR timeline and inline code-review comments for review context."""
    entries: list[tuple[str, str]] = []

    try:
        issue_url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments?per_page=100"
        issue_comments = github_api_request(issue_url, token, method="GET")
        if isinstance(issue_comments, list):
            for c in issue_comments:
                body = (c.get("body") or "").strip()
                if not body:
                    continue
                author = (c.get("user") or {}).get("login", "unknown")
                created = c.get("created_at", "")
                entries.append((created, f"### Timeline-Kommentar von @{author} ({created})\n{body}"))
    except Exception as exc:
        print(f"Warning: could not fetch PR timeline comments: {exc}", flush=True)

    try:
        review_url = f"https://api.github.com/repos/{repo}/pulls/{pr_number}/comments?per_page=100"
        review_comments = github_api_request(review_url, token, method="GET")
        if isinstance(review_comments, list):
            for c in review_comments:
                body = (c.get("body") or "").strip()
                if not body:
                    continue
                author = (c.get("user") or {}).get("login", "unknown")
                created = c.get("created_at", "")
                path = c.get("path", "")
                line = c.get("line") or c.get("original_line") or ""
                loc = f"{path}:{line}" if line else path
                entries.append(
                    (created, f"### Inline-Review-Kommentar von @{author} ({loc}, {created})\n{body}")
                )
    except Exception as exc:
        print(f"Warning: could not fetch PR inline review comments: {exc}", flush=True)

    if not entries:
        return ""

    entries.sort(key=lambda item: item[0])
    combined = "\n\n---\n\n".join(text for _, text in entries)
    if len(combined) > MAX_COMMENTS_CHARS:
        combined = (
            "... [Ältere Kommentare gekürzt] ...\n\n"
            + combined[-MAX_COMMENTS_CHARS:]
        )
    return combined


def get_head_short_sha() -> str:
    """Return the short commit hash of HEAD."""
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
    except subprocess.SubprocessError:
        return ""


def post_pr_comment(
    repo: str,
    pr_number: str,
    token: str,
    raw_review_response: str,
    used_model: str,
    primary_model: str,
    commit_sha: str = "",
) -> str:
    """Post a new AI review comment to the Pull Request timeline and return the verdict."""
    model_note = (
        f"`{used_model}`"
        if used_model == primary_model
        else f"`{used_model}` *(Fallback wegen Überlastung von `{primary_model}`)*"
    )
    commit_note = f" · Commit `{commit_sha}`" if commit_sha else ""
    verdict, banner, review_markdown = render_structured_review(raw_review_response)
    full_body = (
        f"## 🤖 Gemini AI Code Review\n"
        f"_Modell: {model_note}{commit_note}_\n\n"
        f"{banner}"
        f"{review_markdown}\n"
    )
    post_url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    github_api_request(post_url, token, method="POST", body={"body": full_body})
    print(f"Posted new AI review comment on PR #{pr_number} (verdict: {verdict}).")
    return verdict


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
    fallback_model = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()

    if not all([github_token, repo, pr_number]):
        print("Missing required GitHub Actions environment variables.", file=sys.stderr)
        return 1

    diff = get_pr_diff(base_ref)
    if not diff.strip():
        print("Empty PR diff; nothing to review.")
        return 0

    agents_rules = load_text_file("AGENTS.md")
    review_instructions = load_text_file(REVIEW_PROMPT_PATH)
    response_schema = load_review_schema(REVIEW_SCHEMA_PATH)
    previous_comments = fetch_pr_comments(repo=repo, pr_number=pr_number, token=github_token)
    if previous_comments:
        print(f"Loaded {len(previous_comments)} chars of previous PR/review comments.", flush=True)

    try:
        raw_response, used_model = call_gemini_review(
            api_key=api_key,
            model=model,
            pr_title=pr_title,
            diff=diff,
            agents_rules=agents_rules,
            review_instructions=review_instructions,
            response_schema=response_schema,
            previous_comments=previous_comments,
            fallback_model=fallback_model,
        )
        verdict = post_pr_comment(
            repo=repo,
            pr_number=pr_number,
            token=github_token,
            raw_review_response=raw_response,
            used_model=used_model,
            primary_model=model,
            commit_sha=get_head_short_sha(),
        )
        if verdict == "CHANGES_REQUESTED":
            print(
                "::error::Gemini AI Code Review verdict is CHANGES_REQUESTED. "
                "Resolve the critical issues before merging."
            )
            return 1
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
