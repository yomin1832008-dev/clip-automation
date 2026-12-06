"""Refresh reel metrics, write STATS.md, and turn the numbers into lessons."""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timezone

import requests

from .common import ROOT, load_campaigns, load_state, log, save_state

GRAPH = "https://graph.facebook.com/v22.0"

# Tried in order: the richest set first, then smaller sets if Instagram refuses one.
METRIC_SETS = [
    "views,reach,likes,comments,shares,saved,total_interactions,"
    "ig_reels_avg_watch_time,ig_reels_video_view_total_time",
    "views,reach,likes,comments,shares,saved,ig_reels_avg_watch_time",
    "views,reach,likes,comments,shares,saved",
    "plays,reach,likes,comments",
]
MIN_PER_GROUP = 3       # posts needed in a group before it is compared
MIN_AGE_HOURS = 24      # reels younger than this are shown but not judged


def media_metrics(media_id: str, token: str) -> dict:
    last = ""
    for metrics in METRIC_SETS:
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
        last = r.text[:200]
    log(f"insights failed for {media_id}: {last}")
    return {}


def refresh() -> None:
    token = os.environ.get("IG_ACCESS_TOKEN")
    state = load_state()
    if token:
        for p in state.get("posts", []):
            if not p.get("media_id"):
                continue
            m = media_metrics(p["media_id"], token)
            if m:
                p["metrics"] = m
                p["metrics_at"] = datetime.now(timezone.utc).isoformat()
                log(f"{p.get('permalink')}: {m}")
        save_state(state)
    write_report(state)


# ---------------------------------------------------------------- analysis

def _age_h(p: dict) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(p["at"])).total_seconds() / 3600


def _watch_pct(p: dict) -> float | None:
    m = p.get("metrics") or {}
    avg_ms = m.get("ig_reels_avg_watch_time")
    dur = float(p.get("duration") or 0)
    if not avg_ms or not dur:
        return None
    return min(100.0, float(avg_ms) / 1000 / dur * 100)


def _len_bucket(p: dict) -> str:
    d = float(p.get("duration") or 0)
    if not d:
        return "unknown"
    return "28-35s" if d <= 35 else "36-45s" if d <= 45 else "46-60s"


def _hour_bucket(p: dict) -> str:
    h = p.get("hour_local")
    if h is None:
        return "unknown"
    return "19-21" if 19 <= h < 21 else "21-23" if 21 <= h < 23 else "23-01:30"


def _engagement(p: dict) -> float:
    m = p.get("metrics") or {}
    v = float(m.get("views") or 0)
    if not v:
        return 0.0
    acts = sum(float(m.get(k) or 0) for k in ("likes", "comments", "shares", "saved"))
    return acts / v * 100


def lessons(posts: list[dict]) -> list[str]:
    """Plain-language findings. Only judges groups with enough mature posts."""
    mature = [p for p in posts if p.get("metrics") and _age_h(p) >= MIN_AGE_HOURS]
    out = []
    if len(mature) < MIN_PER_GROUP * 2:
        out.append(f"Not enough data yet: {len(mature)} reel(s) older than {MIN_AGE_HOURS} h. "
                   f"Lessons start once there are at least {MIN_PER_GROUP * 2}.")
    else:
        for name, key in (("Hook", lambda p: p.get("hook") or "?"),
                          ("Posting time (PKT)", _hour_bucket),
                          ("Length", _len_bucket),
                          ("Music", lambda p: "with music" if p.get("music") else "no music")):
            groups = defaultdict(list)
            for p in mature:
                groups[key(p)].append(float(p["metrics"].get("views") or 0))
            ok = {g: sum(v) / len(v) for g, v in groups.items() if len(v) >= MIN_PER_GROUP}
            if len(ok) >= 2:
                best = max(ok, key=ok.get)
                worst = min(ok, key=ok.get)
                if ok[worst] > 0 and ok[best] / ok[worst] >= 1.3:
                    out.append(f"**{name}:** `{best}` averages {ok[best]:,.0f} views vs "
                               f"{ok[worst]:,.0f} for `{worst}`. Use more of `{best}`.")
    # Retention advice works per reel, so it can start early.
    wps = [(p, _watch_pct(p)) for p in posts if _watch_pct(p) is not None
           and float((p.get("metrics") or {}).get("views") or 0) >= 200]
    if wps:
        avg = sum(w for _, w in wps) / len(wps)
        if avg < 40:
            out.append(f"**Retention:** viewers watch {avg:.0f}% of a reel on average. "
                       f"That is low: try shorter clips (28-35 s) and a stronger first 2 seconds.")
        elif avg > 70:
            out.append(f"**Retention:** viewers watch {avg:.0f}% on average. "
                       f"Clips hold attention; longer clips (45-60 s) are worth testing.")
    eng = [_engagement(p) for p in mature]
    if eng and sum(eng) / len(eng) < 2:
        out.append("**Engagement:** under 2% of viewers like, comment, share or save. "
                   "Test stronger comment prompts and more surprising moments.")
    for p in mature:
        v = float(p["metrics"].get("views") or 0)
        if v < 200:
            out.append(f"**Low reach:** {p.get('permalink')} has {v:,.0f} views after "
                       f"{_age_h(p):.0f} h. New accounts start slow; if most reels stay this low "
                       f"after 2 weeks, change hooks and moments before posting more.")
            break
    return out


def write_report(state: dict) -> None:
    camps = load_campaigns(include_inactive=True)
    posts = state.get("posts", [])
    by = defaultdict(lambda: {"posts": 0, "views": 0})
    for p in posts:
        by[p["campaign"]]["posts"] += 1
        by[p["campaign"]]["views"] += int((p.get("metrics") or {}).get("views", 0) or 0)
    lines = ["# Moment Heist stats", "",
             f"Updated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}", "",
             "## What the numbers say", ""]
    lines += [f"- {x}" for x in lessons(posts)] or ["- Nothing to report yet."]
    lines += ["", "## Campaigns", "",
              "| Campaign | Posts | Views | Views/post | Est. earnings (USD) |",
              "|---|---|---|---|---|"]
    for slug, v in sorted(by.items(), key=lambda kv: -kv[1]["views"]):
        rate = float((camps.get(slug) or {}).get("pay_per_1k_views") or 0)
        vpp = v["views"] // max(1, v["posts"])
        lines.append(f"| {slug} | {v['posts']} | {v['views']:,} | {vpp:,} | "
                     f"{v['views'] / 1000 * rate:,.2f} |")
    lines += ["", "## Every reel", "",
              "| Posted (PKT hour) | Hook | Length | Views | Reach | Watch % | Likes | "
              "Comments | Shares | Saves | Music | Link |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in sorted(posts, key=lambda x: x["at"], reverse=True):
        m = p.get("metrics") or {}
        wp = _watch_pct(p)
        lines.append(
            f"| {p['at'][:10]} ({p.get('hour_local', '?')}h) | {p.get('hook', '')} | "
            f"{p.get('duration', '?')}s | {m.get('views', '-')} | {m.get('reach', '-')} | "
            f"{f'{wp:.0f}%' if wp is not None else '-'} | {m.get('likes', '-')} | "
            f"{m.get('comments', '-')} | {m.get('shares', '-')} | {m.get('saved', '-')} | "
            f"{'yes' if p.get('music') else 'no'} | {p.get('permalink', '')} |")
    lines += ["", f"Stock ready: {len(state.get('stock', []))} · Paused: {state.get('paused')}"]
    (ROOT / "STATS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("STATS.md written")


if __name__ == "__main__":
    refresh()
