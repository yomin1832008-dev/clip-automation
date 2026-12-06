"""Find candidate moments from a campaign's approved sources, using yt-dlp only
(no Twitch API key needed)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

from .common import log, run

YTDLP = ["yt-dlp", "--no-warnings", "--no-progress"]


def twitch_clip_candidates(channel: str, limit: int = 60) -> list[dict]:
    """Top clips of the last 30 days for a channel, most viewed first."""
    url = f"https://www.twitch.tv/{channel}/clips?filter=clips&range=30d"
    try:
        out = run(YTDLP + ["--flat-playlist", "-J", "--playlist-end", str(limit), url])
    except RuntimeError as e:
        log(f"twitch list failed for {channel}: {e}")
        return []
    data = json.loads(out or "{}")
    items = []
    for e in data.get("entries") or []:
        cid = e.get("id") or e.get("url")
        if not cid:
            continue
        items.append({
            "moment_id": f"twitch-clip:{cid}",
            "url": e.get("url") or f"https://clips.twitch.tv/{cid}",
            "title": e.get("title") or "",
            "views": e.get("view_count") or 0,
            "duration": e.get("duration") or 0,
            "source": f"twitch:{channel.lower()}",
            "kind": "clip",
        })
    items.sort(key=lambda x: x["views"], reverse=True)
    return items


def url_candidates(url: str) -> list[dict]:
    """One long video. Moments are picked later from its loudest parts."""
    return [{"moment_id": f"url:{url}", "url": url, "title": "", "views": 0,
             "duration": 0, "source": f"url:{url}", "kind": "long"}]


def candidates_for(campaign: dict) -> list[dict]:
    out = []
    for s in campaign.get("sources") or []:
        if isinstance(s, dict) and s.get("twitch"):
            out += twitch_clip_candidates(str(s["twitch"]).strip().lstrip("@"))
        elif isinstance(s, dict) and s.get("url"):
            out += url_candidates(str(s["url"]).strip())
    return out


def allowed_sources(campaign: dict) -> set[str]:
    allowed = set()
    for s in campaign.get("sources") or []:
        if isinstance(s, dict) and s.get("twitch"):
            allowed.add(f"twitch:{str(s['twitch']).strip().lstrip('@').lower()}")
        elif isinstance(s, dict) and s.get("url"):
            allowed.add(f"url:{str(s['url']).strip()}")
    return allowed


def download(url: str, dest: Path, section: tuple[float, float] | None = None) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    tmpl = str(dest / "src.%(ext)s")
    cmd = YTDLP + ["-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
                   "--merge-output-format", "mp4", "-o", tmpl]
    if section:
        cmd += ["--download-sections", f"*{section[0]:.1f}-{section[1]:.1f}",
                "--force-keyframes-at-cuts"]
    run(cmd + [url])
    files = sorted(dest.glob("src.*"))
    if not files:
        raise RuntimeError("download produced no file")
    return files[0]


def download_audio(url: str, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    run(YTDLP + ["-f", "ba/b", "-x", "--audio-format", "m4a",
                 "-o", str(dest / "audio.%(ext)s"), url])
    return sorted(dest.glob("audio.*"))[0]


def loudness_curve(media: Path, hop: float = 0.5) -> np.ndarray:
    """RMS loudness per `hop` seconds, mono 16 kHz."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(media), "-ac", "1", "-ar", "16000",
         "-f", "s16le", "-"], capture_output=True, check=True)
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
    n = int(16000 * hop)
    if len(pcm) < n:
        return np.array([float(np.sqrt(np.mean(pcm ** 2))) if len(pcm) else 0.0])
    frames = pcm[: len(pcm) // n * n].reshape(-1, n)
    return np.sqrt(np.mean(frames ** 2, axis=1))


def loudest_points(curve: np.ndarray, hop: float, count: int, min_gap: float) -> list[float]:
    """Times (s) of the loudest moments, at least `min_gap` apart.
    Smoothed over ~2 s so one pop does not win over a real reaction."""
    if len(curve) == 0:
        return [0.0]
    k = max(1, int(2 / hop))
    smooth = np.convolve(curve, np.ones(k) / k, mode="same")
    order = np.argsort(smooth)[::-1]
    picked: list[float] = []
    for i in order:
        t = float(i * hop)
        if all(abs(t - p) >= min_gap for p in picked):
            picked.append(t)
        if len(picked) >= count:
            break
    return picked


def choose_window(duration: float, peak: float, min_s: float, max_s: float,
                  payoff_at: float) -> tuple[float, float] | None:
    """Window [start, end] that puts the peak near `payoff_at` seconds."""
    if duration < min_s:
        return None
    start = max(0.0, peak - payoff_at)
    end = min(duration, start + max_s)
    if end - start < min_s:
        start = max(0.0, end - min_s)
    return round(start, 2), round(end, 2)
