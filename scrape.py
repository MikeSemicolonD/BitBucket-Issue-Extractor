"""Scrape all issues from a Bitbucket Cloud repository to local JSON + attachments.

Easiest setup: fill in `credentials.txt` next to this script, then run:
    python scrape.py

Or pass everything on the CLI / via environment variables.

Auth precedence: CLI args > env vars > credentials.txt.

Creating an API token (preferred):
    1. https://id.atlassian.com/manage-profile/security/api-tokens
    2. "Create API token with scopes" -> select your Bitbucket site
    3. Scopes: read:issue:bitbucket, read:repository:bitbucket
    4. Authenticate with your Atlassian *email* + the token.

Creating an app password (legacy, being phased out by Atlassian):
    1. https://bitbucket.org/account/settings/app-passwords/
    2. Permissions: Issues (read) + Repositories (read)
    3. Authenticate with your Bitbucket *username* + the app password.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Iterator, List, Optional

import requests
from requests.auth import HTTPBasicAuth


API_BASE = "https://api.bitbucket.org/2.0"
PAGE_SIZE = 50
CREDENTIALS_FILE = Path(__file__).resolve().parent / "credentials.txt"


def load_credentials_file(path: Path) -> None:
    """Load KEY=value lines from `path` into os.environ.

    Existing env vars are not overwritten so CLI args / real env still win.
    Lines that are blank or start with '#' are ignored. Surrounding quotes
    on the value are stripped.
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def request_with_retry(
    session: requests.Session, method: str, url: str, **kwargs
) -> requests.Response:
    """Issue an HTTP request, backing off on 429s and transient 5xxs."""
    last_resp: Optional[requests.Response] = None
    for attempt in range(6):
        resp = session.request(method, url, timeout=60, **kwargs)
        last_resp = resp
        if resp.status_code == 429:
            wait = int(resp.headers.get("Retry-After", 60))
            print(f"    rate-limited, sleeping {wait}s", file=sys.stderr)
            time.sleep(wait)
            continue
        if 500 <= resp.status_code < 600:
            wait = 2 ** attempt
            print(f"    {resp.status_code}, retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp
    assert last_resp is not None
    last_resp.raise_for_status()
    return last_resp


def paginate(
    session: requests.Session, url: str, params: Optional[dict] = None
) -> Iterator[dict]:
    """Yield every `values` entry across all pages of a Bitbucket endpoint."""
    next_url: Optional[str] = url
    next_params = params
    while next_url:
        resp = request_with_retry(session, "GET", next_url, params=next_params)
        data = resp.json()
        for value in data.get("values", []):
            yield value
        next_url = data.get("next")
        next_params = None  # `next` already embeds query params


def download_attachment(
    session: requests.Session, url: str, dest: Path
) -> None:
    """Stream an attachment to disk. Follows the redirect to backing storage."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with request_with_retry(session, "GET", url, allow_redirects=True, stream=True) as r:
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(8192):
                if chunk:
                    f.write(chunk)
    tmp.replace(dest)


def scrape_issue(
    session: requests.Session,
    workspace: str,
    repo: str,
    issue: dict,
    output_dir: Path,
) -> None:
    issue_id = issue["id"]
    issues_dir = output_dir / "issues"
    issues_dir.mkdir(parents=True, exist_ok=True)
    issue_file = issues_dir / f"{issue_id}.json"

    if issue_file.exists():
        print(f"  #{issue_id}: already scraped, skipping")
        return

    base = f"{API_BASE}/repositories/{workspace}/{repo}/issues/{issue_id}"
    comments = list(paginate(session, f"{base}/comments"))
    changes = list(paginate(session, f"{base}/changes"))
    attachments = list(paginate(session, f"{base}/attachments"))

    for att in attachments:
        name = att.get("name") or "unnamed"
        link = att.get("links", {}).get("self", {}).get("href")
        if isinstance(link, list):
            link = link[0] if link else None
        if not isinstance(link, str) or not link:
            continue
        dest = output_dir / "attachments" / str(issue_id) / name
        if dest.exists():
            continue
        try:
            download_attachment(session, link, dest)
        except requests.RequestException as e:
            print(f"    attachment '{name}' failed: {e}", file=sys.stderr)

    bundle = {
        "issue": issue,
        "comments": comments,
        "changes": changes,
        "attachments": attachments,
    }
    issue_file.write_text(
        json.dumps(bundle, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print(
        f"  #{issue_id}: {len(comments)} comments, "
        f"{len(changes)} changes, {len(attachments)} attachments"
    )


def main() -> int:
    load_credentials_file(CREDENTIALS_FILE)

    parser = argparse.ArgumentParser(
        description="Scrape Bitbucket Cloud issues to local JSON.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--workspace", default=os.environ.get("BITBUCKET_WORKSPACE"),
                        help="Workspace (org) slug — the part after bitbucket.org/")
    parser.add_argument("--repo", default=os.environ.get("BITBUCKET_REPO"),
                        help="Repository slug")
    parser.add_argument("--email", default=os.environ.get("BITBUCKET_EMAIL"),
                        help="Atlassian account email (pair with --api-token)")
    parser.add_argument("--api-token", default=os.environ.get("BITBUCKET_API_TOKEN"),
                        help="Atlassian API token from id.atlassian.com")
    parser.add_argument("--username", default=os.environ.get("BITBUCKET_USERNAME"),
                        help="[Legacy] Bitbucket username (pair with --app-password)")
    parser.add_argument("--app-password", default=os.environ.get("BITBUCKET_APP_PASSWORD"),
                        help="[Legacy] App password — being phased out by Atlassian")
    parser.add_argument("--output", default=os.environ.get("BITBUCKET_OUTPUT", "output"),
                        help="Output directory")
    parser.add_argument("--state", choices=["all", "open", "closed"], default="all",
                        help="Which issues to scrape")
    args = parser.parse_args()

    if args.email and args.api_token:
        auth_user, auth_secret, auth_kind = args.email, args.api_token, "api-token"
    elif args.username and args.app_password:
        auth_user, auth_secret, auth_kind = args.username, args.app_password, "app-password"
    else:
        parser.error(
            "missing credentials. Provide either --email + --api-token (preferred) "
            "or --username + --app-password (legacy)."
        )

    missing = [
        flag for flag, val in [
            ("--workspace", args.workspace),
            ("--repo", args.repo),
        ] if not val
    ]
    if missing:
        parser.error("missing required: " + ", ".join(missing))

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    session.auth = HTTPBasicAuth(auth_user, auth_secret)
    session.headers["Accept"] = "application/json"

    list_url = f"{API_BASE}/repositories/{args.workspace}/{args.repo}/issues"
    list_params: dict = {"sort": "id", "pagelen": PAGE_SIZE}
    if args.state == "open":
        list_params["q"] = 'state="new" OR state="open" OR state="on hold"'
    elif args.state == "closed":
        list_params["q"] = 'state="resolved" OR state="closed" OR state="invalid" OR state="wontfix" OR state="duplicate"'

    print(f"Scraping {args.workspace}/{args.repo} (auth: {auth_kind}) "
          f"-> {output_dir.resolve()}")
    all_issues: List[dict] = []
    try:
        for issue in paginate(session, list_url, params=list_params):
            all_issues.append(issue)
            scrape_issue(session, args.workspace, args.repo, issue, output_dir)
    except requests.HTTPError as e:
        print(f"Aborted: {e}", file=sys.stderr)
        if e.response is not None and e.response.status_code in (401, 403):
            if auth_kind == "api-token":
                print("  Check that --email matches the Atlassian account that owns the",
                      file=sys.stderr)
                print("  token, and that the token has read:issue:bitbucket +",
                      file=sys.stderr)
                print("  read:repository:bitbucket scopes for this workspace.",
                      file=sys.stderr)
            else:
                print("  Check that the app password has Issues:read + Repositories:read,",
                      file=sys.stderr)
                print("  and that --username is your Bitbucket username, not your email.",
                      file=sys.stderr)
        return 1

    index_path = output_dir / "issues.json"
    index_path.write_text(
        json.dumps(all_issues, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print(f"Done. {len(all_issues)} issues. Index: {index_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
