"""Clip-specific hook, context line and caption line, written by an AI model
from the transcript. Uses GEMINI_API_KEY (free tier) or ANTHROPIC_API_KEY,
whichever is set. Returns None when neither is set or the call fails, so the
pipeline falls back to the rotating hook list."""
from __future__ import annotations

import json
import os
import re
import time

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

Rules: describe only what the transcript supports, never invent events, places or
people's names that are not in the transcript (no guessing where they are). No insults,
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


GEMINI = "https://generativelanguage.googleapis.com/v1beta"
_gemini_models: list[str] | None = None


def _gemini_candidates(key: str, preferred: str) -> list[str]:
    """Usable text 'flash' models for this key, newest first, preferred model first."""
    global _gemini_models
    if _gemini_models is None:
        names = []
        try:
            r = requests.get(f"{GEMINI}/models", params={"key": key, "pageSize": 200}, timeout=30)
            r.raise_for_status()
            for m in r.json().get("models", []):
                name = m.get("name", "").split("/")[-1]
                if ("generateContent" in (m.get("supportedGenerationMethods") or [])
                        and "flash" in name
                        and not any(x in name for x in ("lite", "image", "tts", "audio", "live",
                                                        "thinking", "exp", "preview", "8b"))):
                    names.append(name)
        except Exception as e:  # noqa: BLE001
            log(f"  could not list gemini models: {e}")

        def ver(n: str) -> tuple:
            return tuple(float(x) for x in re.findall(r"\d+(?:\.\d+)?", n)) or (0.0,)
        names.sort(key=ver, reverse=True)
        # Lighter models last: less capable but usually less busy.
        lites = []
        try:
            lites = [m.get("name", "").split("/")[-1] for m in r.json().get("models", [])
                     if "flash-lite" in m.get("name", "") and "preview" not in m.get("name", "")
                     and "generateContent" in (m.get("supportedGenerationMethods") or [])]
        except Exception:  # noqa: BLE001
            pass
        lites.sort(key=ver, reverse=True)
        names = [n for n in names if not n.startswith("gemini-2.")] + lites[:2]
        if names:
            log(f"  gemini models available: {', '.join(names[:4])}")
        _gemini_models = names
    out = [preferred] + [n for n in _gemini_models if n != preferred]
    return out[:6]


def _gemini(prompt: str, key: str, model: str) -> str:
    """Try the preferred model, then newer/other flash models; retry busy ones once."""
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.8, "responseMimeType": "application/json"}}
    last = ""
    for name in _gemini_candidates(key, model):
        for attempt in range(2):
            try:
                r = requests.post(f"{GEMINI}/models/{name}:generateContent",
                                  params={"key": key}, timeout=25, json=body)
            except requests.RequestException as e:
                last = f"{name}: {type(e).__name__}"
                continue
            if r.status_code == 200:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"]
            last = f"{name}: HTTP {r.status_code}"
            if r.status_code in (429, 500, 503) and attempt == 0:
                time.sleep(4)
                continue
            break   # 404 or other: try the next model
    raise RuntimeError(f"no Gemini model answered ({last})")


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


def available(cfg: dict) -> bool:
    """True when AI text is switched on and a key is configured."""
    return bool((cfg.get("ai") or {}).get("enabled", True)) and bool(
        os.environ.get("GEMINI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))
