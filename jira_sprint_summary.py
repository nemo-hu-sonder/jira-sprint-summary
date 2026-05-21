#!/usr/bin/env python3
"""
jira-sprint-summary
-------------------
Fetches all issues from a Jira board, resolves the full Epic > Story/Task > Sub-task
hierarchy, then generates a sprint summary (by day or as a rolled-up sprint report)
and writes it to a Markdown file.

Usage:
    python jira_sprint_summary.py                     # uses config.json
    python jira_sprint_summary.py --days 14           # last 14 days (default)
    python jira_sprint_summary.py --days 7            # last 7 days
    python jira_sprint_summary.py --output report.md  # custom output file
    python jira_sprint_summary.py --by-day            # day-by-day breakdown instead of sprint view
"""

import argparse
import base64
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
CACHE_FILE  = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache_board.json")

FIELDS = ",".join([
    "summary", "status", "assignee", "priority", "issuetype",
    "labels", "created", "updated", "description", "sprint",
    "fixVersions", "reporter", "comment", "parent", "subtasks", "epic",
])


# ── Config ────────────────────────────────────────────────────────────────────

def load_config():
    if not os.path.exists(CONFIG_FILE):
        print(f"ERROR: config.json not found. Copy config.example.json to config.json and fill in your details.")
        sys.exit(1)
    with open(CONFIG_FILE) as f:
        cfg = json.load(f)
    required = ["jira_base_url", "jira_email", "jira_token", "board_id"]
    for key in required:
        if not cfg.get(key):
            print(f"ERROR: '{key}' is missing or empty in config.json")
            sys.exit(1)
    return cfg


# ── HTTP ──────────────────────────────────────────────────────────────────────

def auth_header(email, token):
    creds = base64.b64encode(f"{email}:{token}".encode()).decode()
    return {"Authorization": f"Basic {creds}", "Accept": "application/json"}


def fetch(url, email, token):
    req = Request(url, headers=auth_header(email, token))
    try:
        with urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as e:
        print(f"  HTTP {e.code} fetching {url}: {e.reason}")
        raise


# ── Fetch board issues ────────────────────────────────────────────────────────

def fetch_all_board_issues(cfg):
    base    = cfg["jira_base_url"].rstrip("/")
    board   = cfg["board_id"]
    email   = cfg["jira_email"]
    token   = cfg["jira_token"]

    issues, start, total = [], 0, None
    while True:
        url = f"{base}/rest/agile/1.0/board/{board}/issue?startAt={start}&maxResults=100&fields={FIELDS}"
        data = fetch(url, email, token)
        if total is None:
            total = data.get("total", 0)
            print(f"  Total issues on board: {total}")
        batch = data.get("issues", [])
        issues.extend(batch)
        print(f"  Fetched {len(batch)} (running total: {len(issues)})")
        start += len(batch)
        if not batch or start >= total:
            break
    return issues


def fetch_epic(key, cfg):
    base  = cfg["jira_base_url"].rstrip("/")
    email = cfg["jira_email"]
    token = cfg["jira_token"]
    try:
        url  = f"{base}/rest/api/3/issue/{key}?fields=summary,status,assignee,priority,created,updated"
        data = fetch(url, email, token)
        f    = data.get("fields", {})
        return {
            "id":      data.get("id"),
            "key":     data.get("key"),
            "url":     f"{base}/browse/{data.get('key')}",
            "summary": f.get("summary"),
            "status":  (f.get("status") or {}).get("name"),
        }
    except Exception as e:
        print(f"  Warning: could not fetch epic {key} — {e}")
        return {"key": key, "summary": None, "status": None}


# ── Parsing helpers ───────────────────────────────────────────────────────────

def adf_to_text(field):
    """Extract plain text from an Atlassian Document Format node or plain string."""
    if field is None:
        return None
    if isinstance(field, str):
        return field
    if isinstance(field, dict) and field.get("type") == "doc":
        parts = []
        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "text":
                    parts.append(node.get("text", ""))
                for child in node.get("content", []):
                    walk(child)
        walk(field)
        return " ".join(parts).strip() or None
    return str(field)


def named(field):
    if field is None:
        return None
    return field.get("displayName") or field.get("name") or field.get("value")


def simplify_issue(raw, base_url):
    f = raw.get("fields", {})

    sprints = f.get("sprint")
    sprint_name = None
    if isinstance(sprints, dict):
        sprint_name = sprints.get("name")
    elif isinstance(sprints, list) and sprints:
        sprint_name = sprints[-1].get("name")

    comments = []
    for c in (f.get("comment") or {}).get("comments", []):
        comments.append({
            "author":  named(c.get("author")),
            "created": c.get("created"),
            "body":    adf_to_text(c.get("body")),
        })

    epic_raw = f.get("epic") or {}
    epic_key = epic_raw.get("key") if isinstance(epic_raw, dict) else None

    parent_raw     = f.get("parent") or {}
    parent_key     = parent_raw.get("key")
    parent_summary = (parent_raw.get("fields") or {}).get("summary")

    return {
        "id":             raw.get("id"),
        "key":            raw.get("key"),
        "url":            f"{base_url}/browse/{raw.get('key')}",
        "summary":        f.get("summary"),
        "status":         named(f.get("status")),
        "issue_type":     named(f.get("issuetype")),
        "priority":       named(f.get("priority")),
        "assignee":       named(f.get("assignee")),
        "reporter":       named(f.get("reporter")),
        "labels":         f.get("labels", []),
        "sprint":         sprint_name,
        "fix_versions":   [named(v) for v in (f.get("fixVersions") or [])],
        "created":        f.get("created"),
        "updated":        f.get("updated"),
        "description":    adf_to_text(f.get("description")),
        "epic_key":       epic_key,
        "epic_summary":   None,
        "parent_key":     parent_key,
        "parent_summary": parent_summary,
        "hierarchy_path": None,
        "subtasks":       [s.get("key") for s in (f.get("subtasks") or [])],
        "comments":       comments,
    }


def build_hierarchy(issues, epics):
    by_key = {i["key"]: i for i in issues}
    for issue in issues:
        if not issue["epic_key"] and issue["parent_key"]:
            parent = by_key.get(issue["parent_key"])
            if parent and parent["epic_key"]:
                issue["epic_key"] = parent["epic_key"]
        if issue["epic_key"] and issue["epic_key"] in epics:
            issue["epic_summary"] = epics[issue["epic_key"]]["summary"]
        parts = []
        if issue["epic_key"]:
            label = f"{issue['epic_key']}: {epics.get(issue['epic_key'], {}).get('summary') or issue['epic_key']}"
            parts.append(label)
        if issue["parent_key"] and issue["parent_key"] != issue["epic_key"]:
            parts.append(f"{issue['parent_key']}: {issue['parent_summary'] or ''}")
        parts.append(issue["key"])
        issue["hierarchy_path"] = " > ".join(parts)


# ── Fetch & cache ─────────────────────────────────────────────────────────────

def fetch_and_cache(cfg, refresh=False):
    if not refresh and os.path.exists(CACHE_FILE):
        with open(CACHE_FILE) as f:
            data = json.load(f)
        print(f"Using cached data from {data['fetched_at']} ({data['total_issues']} issues). Use --refresh to re-fetch.")
        return data

    print(f"Step 1: Fetching all issues from board {cfg['board_id']}...")
    raw_issues = fetch_all_board_issues(cfg)
    base_url   = cfg["jira_base_url"].rstrip("/")
    issues     = [simplify_issue(i, base_url) for i in raw_issues]

    epic_keys = sorted({i["epic_key"] for i in issues if i["epic_key"]})
    print(f"\nStep 2: Fetching {len(epic_keys)} unique epics...")
    epics = {}
    for key in epic_keys:
        print(f"  {key}...", end=" ", flush=True)
        epics[key] = fetch_epic(key, cfg)
        print(epics[key].get("summary") or "?")

    print(f"\nStep 3: Building hierarchy...")
    build_hierarchy(issues, epics)

    from datetime import datetime, timezone
    output = {
        "fetched_at":   datetime.now(timezone.utc).isoformat(),
        "board_id":     cfg["board_id"],
        "total_issues": len(issues),
        "total_epics":  len(epics),
        "epics":        epics,
        "issues":       issues,
    }
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False, default=str)
    print(f"  Saved {len(issues)} issues + {len(epics)} epics to cache.\n")
    return output


# ── Report generation ─────────────────────────────────────────────────────────

DONE_STATUSES   = {"Done", "WONT DO"}
ACTIVE_STATUSES = {"In Progress", "Under Review", "Blocked"}


def issues_in_window(issues, cutoff_str):
    created   = [i for i in issues if (i["created"] or "")[:10] >= cutoff_str]
    completed = []
    seen = set()
    for i in issues:
        if i["status"] in DONE_STATUSES and (i["updated"] or "")[:10] >= cutoff_str:
            if i["key"] not in seen:
                completed.append(i)
                seen.add(i["key"])
    active_now = [
        i for i in issues
        if i["status"] in ACTIVE_STATUSES and (i["updated"] or "")[:10] >= cutoff_str
    ]
    return created, completed, active_now


def epic_progress_table(issues, epics):
    by_epic = defaultdict(list)
    for i in issues:
        by_epic[i["epic_key"] or "__none__"].append(i)

    rows = []
    for ek, group in sorted(by_epic.items(), key=lambda x: -len(x[1])):
        if ek == "__none__":
            continue
        s     = defaultdict(int)
        for i in group: s[i["status"]] += 1
        total = len(group)
        done  = s["Done"]
        pct   = int(done * 100 / total) if total else 0
        bar   = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
        name  = (epics.get(ek) or {}).get("summary") or ek
        parts = []
        for label, key in [("Done", "Done"), ("InProgress", "In Progress"),
                            ("Review", "Under Review"), ("Todo", "To Do"),
                            ("Blocked", "Blocked"), ("WontDo", "WONT DO")]:
            if s[key]: parts.append(f"{label}:{s[key]}")
        rows.append((ek, name, total, pct, bar, "  ".join(parts)))
    return rows


def generate_sprint_report(data, cutoff_str, today_str):
    issues = data["issues"]
    epics  = data["epics"]

    created, completed, active_now = issues_in_window(issues, cutoff_str)

    lines = []
    lines.append(f"# Sprint Summary — {cutoff_str} to {today_str}")
    lines.append(f"\n**{len(created)} tickets created · {len(completed)} completed**\n")
    lines.append(f"> Generated from board `{data['board_id']}` · data fetched {data['fetched_at'][:10]}\n")
    lines.append("---\n")

    # ── Completed, grouped by epic ──
    lines.append("## Shipped\n")
    by_epic = defaultdict(list)
    for i in completed:
        by_epic[i["epic_key"] or "__none__"].append(i)

    for ek, group in sorted(by_epic.items(), key=lambda x: -len(x[1])):
        name = (epics.get(ek) or {}).get("summary") or "No Epic / Standalone" if ek != "__none__" else "No Epic / Standalone"
        epic_label = f"{ek} — {name}" if ek != "__none__" else name
        lines.append(f"### {epic_label}")
        lines.append(f"*{len(group)} completed*\n")
        lines.append("| Key | Ticket |")
        lines.append("|---|---|")
        for i in group:
            lines.append(f"| [{i['key']}]({i['url']}) | {i['summary']} |")
        lines.append("")

    # ── In Flight ──
    lines.append("---\n")
    lines.append("## In Flight\n")
    if active_now:
        by_epic_active = defaultdict(list)
        for i in active_now:
            by_epic_active[i["epic_key"] or "__none__"].append(i)
        lines.append("| Key | Status | Epic | Ticket |")
        lines.append("|---|---|---|---|")
        for i in sorted(active_now, key=lambda x: (x["epic_key"] or "", x["key"])):
            epic = i["epic_summary"] or i["epic_key"] or "—"
            status = i["status"]
            flag = " 🔴" if status == "Blocked" else ""
            lines.append(f"| [{i['key']}]({i['url']}) | {status}{flag} | {epic} | {i['summary']} |")
        lines.append("")
    else:
        lines.append("*No active tickets in this window.*\n")

    # ── Not Started ──
    todo = [i for i in issues if i["status"] == "To Do"]
    if todo:
        lines.append("---\n")
        lines.append("## Backlog / Not Started\n")
        by_epic_todo = defaultdict(list)
        for i in todo:
            by_epic_todo[i["epic_key"] or "__none__"].append(i)
        lines.append("| Epic | Todo count |")
        lines.append("|---|---|")
        for ek, group in sorted(by_epic_todo.items(), key=lambda x: -len(x[1])):
            name = (epics.get(ek) or {}).get("summary") or "No Epic" if ek != "__none__" else "No Epic"
            lines.append(f"| {name} | {len(group)} |")
        lines.append("")

    # ── Epic progress ──
    lines.append("---\n")
    lines.append("## Epic Progress Snapshot\n")
    lines.append("| Epic | Tickets | Progress | Status |")
    lines.append("|---|---|---|---|")
    for ek, name, total, pct, bar, status_str in epic_progress_table(issues, epics):
        done_flag = " ✅" if pct == 100 else ""
        lines.append(f"| **{ek}** {name}{done_flag} | {total} | `{bar}` {pct}% | {status_str} |")
    lines.append("")

    return "\n".join(lines)


def generate_daily_report(data, cutoff_str, today_str):
    issues = data["issues"]

    daily_created  = defaultdict(list)
    daily_done     = defaultdict(list)
    daily_active   = defaultdict(list)

    for i in issues:
        cd = (i["created"] or "")[:10]
        ud = (i["updated"] or "")[:10]
        if cd and cd >= cutoff_str:
            daily_created[cd].append(i)
        if ud and ud != cd and ud >= cutoff_str:
            if i["status"] in DONE_STATUSES:
                daily_done[ud].append(i)
            elif i["status"] in ACTIVE_STATUSES:
                daily_active[ud].append(i)

    lines = []
    lines.append(f"# Daily Activity — {cutoff_str} to {today_str}")
    lines.append(f"\n> Generated from board `{data['board_id']}` · data fetched {data['fetched_at'][:10]}\n")
    lines.append("---\n")

    all_days = sorted(set(list(daily_created) + list(daily_done) + list(daily_active)))
    total_created = total_done = 0

    for day in all_days:
        created = daily_created[day]
        done    = daily_done[day]
        active  = daily_active[day]
        if not created and not done and not active:
            continue
        total_created += len(created)
        total_done    += len(done)
        lines.append(f"## {day}\n")
        if created:
            lines.append(f"**Created ({len(created)})**\n")
            lines.append("| Key | Type | Ticket | Epic |")
            lines.append("|---|---|---|---|")
            for i in created:
                epic = i["epic_summary"] or i["epic_key"] or "—"
                lines.append(f"| [{i['key']}]({i['url']}) | {i['issue_type']} | {i['summary']} | {epic} |")
            lines.append("")
        if done:
            lines.append(f"**Completed ({len(done)})**\n")
            lines.append("| Key | Ticket | Epic |")
            lines.append("|---|---|---|")
            for i in done:
                epic = i["epic_summary"] or i["epic_key"] or "—"
                lines.append(f"| [{i['key']}]({i['url']}) | {i['summary']} | {epic} |")
            lines.append("")
        if active:
            lines.append(f"**In Progress / Status Changed ({len(active)})**\n")
            lines.append("| Key | Status | Ticket | Epic |")
            lines.append("|---|---|---|---|")
            for i in active:
                epic   = i["epic_summary"] or i["epic_key"] or "—"
                flag   = " 🔴" if i["status"] == "Blocked" else ""
                lines.append(f"| [{i['key']}]({i['url']}) | {i['status']}{flag} | {i['summary']} | {epic} |")
            lines.append("")

    lines.append("---\n")
    lines.append(f"**Total: {total_created} created · {total_done} completed**\n")
    return "\n".join(lines)


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Generate a sprint summary or daily activity report from a Jira board."
    )
    parser.add_argument("--days",    type=int, default=14,    help="Number of days to look back (default: 14)")
    parser.add_argument("--output",  type=str, default=None,  help="Output markdown file path")
    parser.add_argument("--by-day",  action="store_true",     help="Generate day-by-day breakdown instead of sprint summary")
    parser.add_argument("--refresh", action="store_true",     help="Re-fetch from Jira instead of using cached data")
    args = parser.parse_args()

    cfg      = load_config()
    data     = fetch_and_cache(cfg, refresh=args.refresh)
    today    = date.today()
    cutoff   = str(today - timedelta(days=args.days))
    today_str = str(today)

    if args.by_day:
        report   = generate_daily_report(data, cutoff, today_str)
        filename = args.output or f"daily_activity_{cutoff}_{today_str}.md"
    else:
        report   = generate_sprint_report(data, cutoff, today_str)
        filename = args.output or f"sprint_summary_{cutoff}_{today_str}.md"

    with open(filename, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"Report written to: {filename}")


if __name__ == "__main__":
    main()
