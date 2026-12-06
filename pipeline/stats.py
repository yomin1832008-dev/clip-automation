"""Refresh view counts of posted reels and write STATS.md."""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timezone

import requests

from .common import ROOT, load_campaigns, load_state, log, save_state

GRAPH = "https://graph.facebook.com/v22.0"


def media_views(media_id: str, token: str) -> dict:
    for metrics in ("views,reach,likes,comments,shares,saved", "plays,reach,likes,comments"):
        r = requests.get(f"{GRAPH}/{media_id}/insights",
                         params={"metric": metrics, "access_token": token}, timeout=30)
        if r.status_code == 200:
            out = {}
            for m in r.json().get("data", []):
                vals = m.get("values") or [{}]
                out[m["name"]] = vals[0].get("value", m.get("total_value", {}).get("value", 0))
            if "plays" in out and "views" not in out:
                out["views"] = out["plays"]
            return out
    log(f"insights failed for {media_id}: {r.text[:200]}")
    return {}


def refresh() -> None:
    token = os.environ.get("IG_ACCESS_TOKEN")
    state = load_state()
    posts = [p for p in state.get("posts", []) if p.get("media_id")]
    if token:
        for p in posts:
            m = media_views(p["media_id"], token)
            if m:
                p["metrics"] = m
                p["metrics_at"] = datetime.now(timezone.utc).isoformat()
        save_state(state)
    write_report(state)


def write_report(state: dict) -> None:
    camps = load_campaigns(include_inactive=True)
    by = defaultdict(lambda: {"posts": 0, "views": 0})
    for p in state.get("posts", []):
        by[p["campaign"]]["posts"] += 1
        by[p["campaign"]]["views"] += int((p.get("metrics") or {}).get("views", 0) or 0)
    lines = ["# Moment Heist stats", "",
             f"Updated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", "",
             "| Campaign | Posts | Views | Views/post | Est. earnings (USD) |",
             "|---|---|---|---|---|"]
    for slug, v in sorted(by.items(), key=lambda kv: -kv[1]["views"]):
        rate = float((camps.get(slug) or {}).get("pay_per_1k_views") or 0)
        vpp = v["views"] // max(1, v["posts"])
        lines.append(f"| {slug} | {v['posts']} | {v['views']:,} | {vpp:,} | "
                     f"{v['views'] / 1000 * rate:,.2f} |")
    lines += ["", "## Last 20 posts", "", "| When | Campaign | Views | Link |", "|---|---|---|---|"]
    for p in sorted(state.get("posts", []), key=lambda x: x["at"], reverse=True)[:20]:
        views = (p.get("metrics") or {}).get("views", "-")
        lines.append(f"| {p['at'][:16].replace('T', ' ')} | {p['campaign']} | {views} | "
                     f"{p.get('permalink', '')} |")
    lines += ["", f"Stock ready: {len(state.get('stock', []))} · "
                  f"Dry-run previews sent: {len(state.get('previews', []))} · "
                  f"Paused: {state.get('paused')}"]
    (ROOT / "STATS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("STATS.md written")


if __name__ == "__main__":
    refresh()
