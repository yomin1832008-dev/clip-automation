"""Handle your issue comments.

On a campaign issue:  approve | skip
Anywhere:             /pause | /resume | /mode auto | /mode dry_run
                      /stop <campaign> | /start <campaign> | /status
Inputs come from environment variables set by the workflow (never inlined).
"""
from __future__ import annotations

import os
import re
import sys

import yaml

from .common import (CAMPAIGN_DIR, ROOT, gh, load_campaigns, load_config, load_state, log,
                     save_state, slugify)

FIELDS = {
    "Campaign link": "campaign_url",
    "Campaign name": "name",
    "Streamer (as credited)": "streamer",
    "Pay per 1,000 views (USD)": "pay_per_1k_views",
    "Deadline (YYYY-MM-DD)": "deadline",
    "Approved sources": "sources",
    "Required hashtags": "required_hashtags",
    "Required mentions": "required_mentions",
    "Required caption text": "required_text",
    "Min seconds": "min_seconds",
    "Max seconds": "max_seconds",
}


def parse_issue_form(body: str) -> dict:
    out, current = {}, None
    for line in (body or "").splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            current = m.group(1)
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def _none(v: str) -> bool:
    return not v or v.strip().lower() in ("_no response_", "none", "-", "n/a")


def campaign_from_form(body: str) -> dict:
    raw = parse_issue_form(body)
    c: dict = {"status": "active", "platforms": ["instagram"]}
    for label, key in FIELDS.items():
        v = raw.get(label, "")
        if _none(v):
            continue
        if key == "sources":
            srcs = []
            for ln in v.splitlines():
                ln = ln.strip().strip("-").strip()
                if not ln:
                    continue
                m = re.match(r"(?:https?://)?(?:www\.)?twitch\.tv/([A-Za-z0-9_]+)/?$", ln)
                if m:
                    srcs.append({"twitch": m.group(1)})
                elif ln.startswith("http"):
                    srcs.append({"url": ln})
                else:
                    srcs.append({"twitch": ln.lstrip("@")})
            c[key] = srcs
        elif key in ("required_hashtags", "required_mentions"):
            c[key] = [t for t in re.split(r"[\s,]+", v) if t]
        elif key in ("pay_per_1k_views", "min_seconds", "max_seconds"):
            try:
                c[key] = float(re.sub(r"[^0-9.]", "", v))
            except ValueError:
                pass
        else:
            c[key] = v.strip()
    return c


def set_mode(mode: str) -> None:
    p = ROOT / "config.yaml"
    text = p.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^mode:\s*\S+", f"mode: {mode}", text, count=1)
    p.write_text(text, encoding="utf-8")


def set_campaign_status(slug: str, status: str) -> bool:
    p = CAMPAIGN_DIR / f"{slug}.yaml"
    if not p.exists():
        return False
    text = p.read_text(encoding="utf-8")
    if re.search(r"(?m)^status:", text):
        text = re.sub(r"(?m)^status:\s*\S+", f"status: {status}", text, count=1)
    else:
        text = f"status: {status}\n" + text
    p.write_text(text, encoding="utf-8")
    return True


def reply(issue: str, msg: str) -> None:
    gh("issue", "comment", issue, "--body", msg, check=False)


def handle(comment: str, issue: str, labels: str, issue_body: str, issue_title: str) -> str:
    text = comment.strip()
    first = text.splitlines()[0].strip().lower() if text else ""
    state = load_state()

    if "campaign" in labels.split(","):
        if first in ("approve", "/approve"):
            c = campaign_from_form(issue_body)
            if not c.get("sources"):
                reply(issue, "Can't approve: the form has no approved sources.")
                return "error"
            slug = slugify(c.get("name") or issue_title)
            c.setdefault("name", issue_title)
            c.setdefault("streamer", (c["sources"][0].get("twitch") or ""))
            c["issue"] = int(issue)
            (CAMPAIGN_DIR / f"{slug}.yaml").write_text(
                yaml.safe_dump(c, sort_keys=False, allow_unicode=True), encoding="utf-8")
            reply(issue, f"Approved. Saved as `campaigns/{slug}.yaml`. Clips start on the next "
                         f"hourly run. Comment `/stop {slug}` any time to stop it.")
            gh("issue", "close", issue, check=False)
            return "approved"
        if first in ("skip", "/skip"):
            reply(issue, "Skipped.")
            gh("issue", "close", issue, "--reason", "not planned", check=False)
            return "skipped"

    if first == "/pause":
        state["paused"] = True
        save_state(state)
        reply(issue, "Paused. Nothing will be posted until `/resume`.")
        return "paused"
    if first == "/resume":
        state["paused"] = False
        save_state(state)
        reply(issue, "Resumed.")
        return "resumed"
    m = re.match(r"^/mode\s+(auto|dry_run)$", first)
    if m:
        set_mode(m.group(1))
        reply(issue, f"Mode set to `{m.group(1)}`.")
        return "mode"
    m = re.match(r"^/(stop|start)\s+([a-z0-9-]+)$", first)
    if m:
        ok = set_campaign_status(m.group(2), "stopped" if m.group(1) == "stop" else "active")
        reply(issue, f"Campaign `{m.group(2)}` {'updated' if ok else 'not found'}.")
        return "campaign"
    if first == "/status":
        cfg = load_config()
        live = ", ".join(load_campaigns()) or "none"
        reply(issue, f"Mode `{cfg.get('mode')}` · paused {state.get('paused')} · "
                     f"stock {len(state.get('stock', []))} · posts {len(state.get('posts', []))} · "
                     f"live campaigns: {live}")
        return "status"
    log("no command in comment")
    return "none"


if __name__ == "__main__":
    r = handle(os.environ.get("COMMENT_BODY", ""), os.environ.get("ISSUE_NUMBER", ""),
               os.environ.get("ISSUE_LABELS", ""), os.environ.get("ISSUE_BODY", ""),
               os.environ.get("ISSUE_TITLE", ""))
    print(r)
    sys.exit(0)
