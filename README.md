# Naukri Career MCP

A local MCP server for Naukri profile review, job search, application tracking, and resume assistance. It uses Playwright with a persistent browser profile and SQLite stored on the user's machine.

This is an independent community project. It is not affiliated with or endorsed by Naukri or DeepSeek. Naukri may change its website, restrict automation, or require CAPTCHA/manual interaction; selectors and login checks can stop working without notice.

## Features

- Read and audit profile details
- Search jobs and inspect job descriptions
- Match jobs against a locally supplied resume
- Track applications locally
- Draft profile improvements, resumes, and cover letters
- Apply profile changes only through explicit confirmation tools

## Requirements

- Python 3.10 or newer
- Playwright Chromium
- An MCP-compatible client (for example, DeepSeek Harness)

## Install

```powershell
git clone https://github.com/Auchit-Sawai/naukri-career-mcp.git naukri-career-mcp
cd naukri-career-mcp/python
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -e .
playwright install chromium
```

On macOS/Linux, activate `.venv` with `source .venv/bin/activate` and use `python` in place of `py`.

## Configure the MCP client

Add a stdio MCP server entry to your client's configuration. Use absolute paths appropriate for your computer:

```json
{
  "mcpServers": {
    "naukri-career": {
      "command": "<absolute-path-to-venv-python>",
      "args": ["-m", "naukri_mcp.server"],
      "cwd": "<absolute-path-to-this-repository>/python"
    }
  }
}
```

For DeepSeek Harness, install the repository as a local package or add its MCP client entry to your own profile. Keep that profile and its paths local; do not copy machine-specific settings from someone else's setup.

The server optionally reads `python/naukri_mcp_config.json`. Start from `naukri_mcp_config.json.example` and set a private browser profile directory. The default browser profile is under the current user's home directory. Never share the browser profile, cookies, database, or config containing private paths.

Example `python/naukri_mcp_config.json`:

```json
{
  "database_path": "naukri_career.db",
  "headless": false,
  "browser_profile_dir": "<private-path-on-your-computer>/naukri-browser-profile"
}
```

## Login and first checks

Start with `naukri_check_session`. If you need to sign in, use the visible browser login flow and complete any CAPTCHA or verification yourself. Do not send your password to an AI model or store it in this repository. Then try read-only `naukri_get_profile` and `naukri_search_jobs`.

Phone login: `naukri_login_with_otp` takes only your 10-digit phone number, asks Naukri to send the OTP, and waits up to 2 minutes for you to type the OTP in the visible browser (set `headless` to `false`). The OTP never passes through the AI model.

If searches return "Cloudflare challenge", run with `headless` set to `false`; a visible browser is blocked far less often.

Some Naukri pages may return access-denied responses or load incompletely in automation. Treat errors as inconclusive; do not bypass CAPTCHA or access controls.

## Use your own logged-in browser (CDP mode)

Start Chrome or Edge with `--remote-debugging-port=9333 --user-data-dir=<private profile dir>`, log in to Naukri there yourself,
and set `"cdp_url": "http://localhost:9333"` in `naukri_mcp_config.json` (or `NAUKRI_CDP_URL`). The server opens its own tab in
that browser and closes only that tab on exit. The browser starts on first use, so offline tools work without one.
The server finds its config via `NAUKRI_MCP_CONFIG`, then `./naukri_mcp_config.json`, then `python/naukri_mcp_config.json`.

## Editing the profile

Every edit tool needs `confirm=true`, saves a text snapshot of the whole profile first (`~/.naukri_mcp_snapshots/`), and
reads the section back after Save.

| Tool | What it changes |
|---|---|
| `naukri_list_profile_entries` | read-only: employment entries and projects with dates and notice period |
| `naukri_update_headline` | resume headline (5+ words, max 250 chars) |
| `naukri_update_summary` | profile summary (max 1000 chars) |
| `naukri_update_skills` | key skills set to exactly the list given (max 15, about 250 chars in total; picks Naukri's exact suggestion) |
| `naukri_update_employment_description` | one job's description (max 4000 chars). Re-asserts current/previous status and end date, compares all employment dates and the notice period before/after, and repairs them automatically |
| `naukri_repair_employment_dates` | make one job current (with notice period) and give previous jobs their end dates |
| `naukri_update_project` / `naukri_add_project` | project details, client, skills; new project with dates and employment tag |
| `naukri_upload_resume` | replace the resume file (pdf/doc/docx/rtf, max 2 MB) |

Naukri quirks handled:
- Edit drawers are fixed layers: visibility = `getClientRects()`.
- Suggestor inputs drop pasted text: they are typed char by char, then the exact suggestion is clicked.
- The key-skills input's maxlength shrinks to the characters left.
- A previous job's form can open with "previous" ticked but the current-job layout, with no end date. Saving it turns the job into the current one. The editor toggles the status to bring back the end-date fields.
- The client suggester can swap free text for an unrelated company on save. The client is checked in the read-back.

## Reviewing recruiter invites (NVites)

`naukri_review_nvites` opens every invite in the Naukri inbox (it only clicks the cards, which marks them read; it never
clicks Apply or Not interested). For each invite it does four things:
- extracts the recruiter e-mails and phone numbers, and flags e-mail domains that look misspelt;
- scores the fit against your targets;
- returns an action list: APPLY, EMAIL (follow-up), CALL, MAYBE, WAIT or SKIP, with reasons, the skills the job description asks for, and call notes;
- writes draft e-mails. They are never sent.

It also opens each invite's job page and reads Naukri's own "Job match score" (Early Applicant, Keyskills, Location, Work
Experience). A job with 3 or more criteria matched, or with Keyskills matched, is listed first as MUST APPLY.
`naukri_get_job_details` returns the same score, plus whether you have already applied or the job is "Apply on company site".

Put your targets and signature in your private `naukri_mcp_config.json`:

```json
{
  "reports_dir": "<private folder>",
  "candidate": {"name": "...", "years": 5, "phone": "...", "email": "...", "linkedin": "...", "notice": "2 months",
                "current_role": "...", "cv_file": "<path to CV>", "pitch": ["one line", "two", "three"]},
  "targets": {"strong": ["performance measurement", "..."], "medium": ["business analyst", "..."],
              "negative": ["construction", "..."], "gaps": ["sql", "python"], "locations": ["Hyderabad", "Mumbai"],
              "min_salary_lpa": 15, "strong_score": 8, "medium_score": 4}
}
```

## Privacy and safety

- Browser cookies, profile data, resume files, application history, and database remain local by default.
- Do not commit credentials, browser profiles, SQLite databases, resumes, exports, or logs.
- Review generated text before using it.
- Profile edits and job applications affect your account; inspect each proposed action and explicitly authorize it.
- Use the automation only in ways permitted by Naukri's current terms and applicable law.

## Tools

The server provides tools for profile audit/read/proposals, job search/details/matching, application tracking, resume parsing/tailoring, cover letters, login/session checks, and local data export. Tool names and inputs are defined in `python/naukri_mcp/server.py`.

## Development

Run the server directly from the `python` folder:

```powershell
py -m naukri_mcp.server
```

MCP stdio protocol messages use standard output; diagnostics are written to standard error and `naukri_mcp.log`.

## License

MIT. See `LICENSE`.

