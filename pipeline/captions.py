"""Hook lines and Instagram captions, plus the per-campaign rule check."""
from __future__ import annotations

import re

IG_CAPTION_MAX = 2200
IG_HASHTAG_MAX = 30


def pick_hook(cfg: dict, state: dict, streamer: str) -> str:
    hooks = cfg.get("hooks") or ["Wait for it..."]
    i = int(state.get("hook_index", 0)) % len(hooks)
    state["hook_index"] = i + 1
    return hooks[i].replace("{streamer}", streamer or "they")


def _snippet(text: str, limit: int = 90) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut + "..."


def build_caption(cfg: dict, campaign: dict, hook: str, transcript: str, title: str,
                  quote: bool = True) -> str:
    streamer = campaign.get("streamer") or ""
    lines = [hook]
    if quote:
        q = _snippet(transcript) or _snippet(title)
        if q:
            lines += ["", f"“{q}”"]
    elif transcript:
        lines += ["", transcript.strip()]
    ctas = cfg.get("ctas") or []
    if ctas:
        lines += ["", ctas[abs(hash(hook + (transcript or "")[:20])) % len(ctas)]]
    if campaign.get("required_text"):
        lines += ["", str(campaign["required_text"]).strip()]
    if streamer:
        lines += ["", f"Credit: {streamer} (live on Twitch)"]
    tags = []
    for t in (campaign.get("required_mentions") or []):
        tags.append(t if t.startswith("@") else "@" + t)
    for t in (campaign.get("required_hashtags") or []) + (cfg.get("default_hashtags") or []):
        t = t if t.startswith("#") else "#" + t
        if t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    lines += ["", " ".join(tags)]
    return "\n".join(lines).strip()[:IG_CAPTION_MAX]


def check_clip(campaign: dict, item: dict, allowed: set[str], posted_moments: set[str],
               live: bool) -> list[str]:
    """Problems that block posting. Empty list means OK."""
    problems = []
    if not live:
        problems.append("campaign is not live (paused, stopped or past deadline)")
    if item.get("source") not in allowed:
        problems.append(f"source {item.get('source')} is not in the campaign's approved sources")
    if item.get("moment_id") in posted_moments:
        problems.append("this moment was already posted")
    dur = float(item.get("duration") or 0)
    lo = float(campaign.get("min_seconds", 0) or 0)
    hi = float(campaign.get("max_seconds", 0) or 0)
    if lo and dur < lo - 0.5:
        problems.append(f"clip is {dur:.0f}s, campaign minimum is {lo:.0f}s")
    if hi and dur > hi + 0.5:
        problems.append(f"clip is {dur:.0f}s, campaign maximum is {hi:.0f}s")
    cap = (item.get("caption") or "").lower()
    for t in campaign.get("required_hashtags") or []:
        t = t if t.startswith("#") else "#" + t
        if t.lower() not in cap:
            problems.append(f"caption is missing {t}")
    for t in campaign.get("required_mentions") or []:
        t = t if t.startswith("@") else "@" + t
        if t.lower() not in cap:
            problems.append(f"caption is missing {t}")
    rt = str(campaign.get("required_text") or "").strip().lower()
    if rt and rt not in cap:
        problems.append("caption is missing the required text")
    if len(re.findall(r"#\w+", cap)) > IG_HASHTAG_MAX:
        problems.append("too many hashtags for Instagram")
    return problems
