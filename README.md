# Bitbucket Issue Extractor

Scrape every issue from a Bitbucket Cloud repository into local JSON files —
including comments, change history, and attachment downloads. Useful when:

- You need to migrate off Bitbucket Issues (Atlassian is sunsetting them) but
  don't have admin rights to use the built-in transfer tooling.
- You want a local archive of issues before a repo is deleted or moved.
- You're feeding the issues into another tracker (GitHub, Jira, Linear, etc.)
  and need the source data in a structured form.

Only **read** access to the repo and its issues is required. No admin rights.

## Requirements

- Python 3.9+
- `requests` (`pip install -r requirements.txt`)

## Setup

1. Install dependencies:

   ```
   pip install -r requirements.txt
   ```

2. Create an Atlassian API token at
   <https://id.atlassian.com/manage-profile/security/api-tokens>:
   - Click **"Create API token with scopes"**.
   - Pick the Bitbucket site you want to scrape.
   - Select scopes `read:issue:bitbucket` and `read:repository:bitbucket`.
   - Copy the token immediately (Atlassian only shows it once).

3. Copy `credentials.example.txt` to `credentials.txt` and fill in:

   ```
   BITBUCKET_WORKSPACE=your-org-slug
   BITBUCKET_REPO=your-repo-slug
   BITBUCKET_EMAIL=you@company.com
   BITBUCKET_API_TOKEN=ASDF3xFGOBG1...
   ```

   The workspace and repo slugs are the parts of the URL after
   `bitbucket.org/`. `credentials.txt` is already in `.gitignore`.

## Run

```
python scrape.py
```

That's it. Progress is printed per issue. The script is **idempotent and
resumable** — if it crashes or you interrupt it, just run it again and it will
skip everything already on disk.

### Optional flags

| Flag | Purpose |
| --- | --- |
| `--state {all,open,closed}` | Only scrape issues in a given state (default: all). |
| `--output <dir>` | Write to a directory other than `./output`. |
| `--workspace`, `--repo`, `--email`, `--api-token` | Override values from `credentials.txt` for a single run. |

Precedence: CLI args > environment variables > `credentials.txt`.

## Output layout

```
output/
  issues.json                  # flat array of every issue (index)
  issues/<id>.json             # full bundle per issue
  attachments/<id>/<filename>  # downloaded attachment files
```

Each per-issue file looks like:

```json
{
  "issue":       { ...all fields returned by Bitbucket... },
  "comments":    [ { id, content, user, created_on, ... }, ... ],
  "changes":     [ { id, changes, user, created_on, ... }, ... ],
  "attachments": [ { name, links, ... }, ... ]
}
```

Nothing is mutated or filtered — the raw Bitbucket API response is preserved so
any downstream importer has full fidelity.

## Legacy app-password fallback

If your workspace can't use API tokens yet, the script also accepts the older
app-password auth. Generate one at
<https://bitbucket.org/account/settings/app-passwords/> with **Issues: read**
and **Repositories: read**, then in `credentials.txt` leave the API token blank
and fill in:

```
BITBUCKET_USERNAME=your-bitbucket-username
BITBUCKET_APP_PASSWORD=your-app-password
```

Note: the username for app-password auth is your **Bitbucket username** (visible
at `bitbucket.org/<username>/`), *not* your email.

## After you're done

Once you've got the data you need:

1. Revoke the API token at
   <https://id.atlassian.com/manage-profile/security/api-tokens>.
2. Delete or blank out `credentials.txt`.

The scraped `output/` directory does not contain the token and is safe to keep.

## Troubleshooting

- **401 / 403**: the token doesn't have the right scopes, or the email doesn't
  match the account that owns the token. For app-password auth, double-check
  that `--username` is your Bitbucket username, not your email.
- **429 rate limit**: the script backs off automatically using the
  `Retry-After` header. Just let it run.
- **Crash mid-scrape**: re-run the script. Issues already on disk are skipped,
  so it picks up where it left off.
