# jira-sprint-summary

A zero-dependency Python CLI that pulls any Jira board, resolves the full
**Epic → Story/Task → Sub-task** hierarchy, and generates a clean Markdown
sprint summary or day-by-day activity report.

## Requirements

- Python 3.8+
- A Jira Cloud account with API access
- No pip installs — uses only the Python standard library

## Setup

**1. Clone the repo**
```bash
git clone https://github.com/YOUR_USERNAME/jira-sprint-summary.git
cd jira-sprint-summary
```

**2. Create your config**
```bash
cp config.example.json config.json
```

Edit `config.json`:
```json
{
  "jira_base_url": "https://yourcompany.atlassian.net",
  "jira_email": "you@yourcompany.com",
  "jira_token": "YOUR_API_TOKEN",
  "board_id": 123
}
```

**Get your API token:** https://id.atlassian.com/manage-profile/security/api-tokens

**Find your board ID:** Open your board in Jira — the number in the URL
(`/boards/123`) is your board ID.

## Usage

```bash
# Sprint summary for the last 14 days (default)
python jira_sprint_summary.py

# Last 7 days
python jira_sprint_summary.py --days 7

# Day-by-day breakdown instead of rolled-up sprint view
python jira_sprint_summary.py --by-day

# Custom output filename
python jira_sprint_summary.py --output my_report.md

# Force re-fetch from Jira (ignores cache)
python jira_sprint_summary.py --refresh

# Combine flags
python jira_sprint_summary.py --days 7 --by-day --refresh --output week.md
```

## Output

Running the tool generates a Markdown file with:

**Sprint summary (default)**
- **Shipped** — all tickets completed in the window, grouped by Epic
- **In Flight** — tickets currently In Progress / Under Review / Blocked
- **Backlog** — Todo ticket counts by Epic
- **Epic progress snapshot** — progress bar + status breakdown for every Epic

**Daily view (`--by-day`)**
- Per-day tables of created, completed, and status-changed tickets with Epic context

## How it works

1. Fetches all issues from the board via the Jira Agile REST API (paginated, 100 per request)
2. Fetches each Epic individually via the Jira REST API v3 to get full details
3. Propagates Epic context down to Sub-tasks (which the Agile API doesn't provide directly)
4. Caches the full board to `.cache_board.json` — subsequent runs are instant unless you pass `--refresh`
5. Generates the Markdown report and writes it to a file

## Notes

- `config.json` and `.cache_board.json` are gitignored — your credentials are never committed
- The cache means you can re-run with different `--days` values without hitting the Jira API again
- Works with Jira Cloud (atlassian.net). Jira Server/Data Center may require adjusting the API paths.
