"""Clip-specific hook, context line and caption line, written by an AI model
from the transcript. Uses GEMINI_API_KEY (free tier) or ANTHROPIC_API_KEY,
whichever is set. Returns None when neither is set or the call fails, so the
pipeline falls back to the rotating hook list."""
from __future__ import annotations

import json
import os
import re

import requests

from .common import log

PROMPT = """You write on-screen text for a vertical clip of the streamer {streamer}.
It will be posted on Instagram Reels by a fan clip page for a paid clipping campaign.

Transcript of the clip (auto-generated, may have errors):
\"\"\"{transcript}\"\"\"
Original clip title: "{title}"

Write three things, specific to what actually happens in THIS clip:
1. hook: max 7 words, shown in the first 2 seconds. A curiosity or reaction line about
   this exact moment (name the object, number, person or action). Not generic.
2. context: max 9 words, shown at the top for the rest of the clip, explaining the
   situation for someone who has never seen {streamer}.
3. caption_line: one natural sentence for the Instagram caption, max 15 words.

Rules: describe only what the transcript supports, never invent events. No insults,
no negative or mocking portrayal of {streamer}, no drama or rage-bait, no slurs, no
emojis in hook or context. Plain English.

Answer with JSON only: {{"hook": "...", "context": "...", "caption_line": "..."}}"""


def _parse(text: str) -> dict | None:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    out = {k: str(d.get(k, "")).strip().strip('"') for k in ("hook", "context", "caption_line")}
    if not out["hook"]:
        return None
    # keep on-screen text short and emoji-free (the font has no emoji)
    for k, n in (("hook", 7), ("context", 9)):
        words = re.sub(r"[^\w\s'?!.,$%-]", "", out[k]).split()
        out[k] = " ".join(words[:n])
    return out


def _gemini(prompt: str, key: str, model: str) -> str:
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": key}, timeout=60,
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"}})
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def _claude(prompt: str, key: str, model: str) -> str:
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=60, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": model, "max_tokens": 300,
              "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json().get("content", []))


def write_text(cfg: dict, streamer: str, transcript: str, title: str) -> dict | None:
    acfg = cfg.get("ai") or {}
    if not acfg.get("enabled", True) or len(transcript.split()) < 5:
        return None
    prompt = PROMPT.format(streamer=streamer or "the streamer",
                           transcript=transcript[:2500], title=title[:200])
    try:
        if os.environ.get("GEMINI_API_KEY"):
            raw = _gemini(prompt, os.environ["GEMINI_API_KEY"],
                          acfg.get("gemini_model", "gemini-2.5-flash"))
        elif os.environ.get("ANTHROPIC_API_KEY"):
            raw = _claude(prompt, os.environ["ANTHROPIC_API_KEY"],
                          acfg.get("claude_model", "claude-haiku-5-5"))
        else:
            return None
    except Exception as e:  # noqa: BLE001
        log(f"AI text failed ({e}); using the hook list")
        return None
    out = _parse(raw)
    if out:
        log(f"  AI hook: {out['hook']} | context: {out['context']}")
    return out
