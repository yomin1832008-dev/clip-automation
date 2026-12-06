"""Shared helpers: config, campaigns, state, time window, GitHub issues and releases."""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, date, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
STATE_FILE = ROOT / "state" / "state.json"
CAMPAIGN_DIR = ROOT / "campaigns"
WORK = ROOT / "work"

STOCK_RELEASE = "stock"
PREVIEW_RELEASE = "previews"


# ---------------------------------------------------------------- config

def load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_campaigns(include_inactive: bool = False) -> dict[str, dict]:
    out = {}
    for p in sorted(CAMPAIGN_DIR.glob("*.yaml")):
        if p.name.startswith("_"):
            continue
        with open(p, encoding="utf-8") as f:
            c = yaml.safe_load(f) or {}
        c["slug"] = p.stem
        if include_inactive or campaign_is_live(c):
            out[p.stem] = c
    return out


def campaign_is_live(c: dict, today: date | None = None) -> bool:
    if c.get("status", "active") != "active":
        return False
    if "instagram" not in [str(x).lower() for x in c.get("platforms", ["instagram"])]:
        return False
    dl = c.get("deadline")
    if dl:
        if isinstance(dl, str):
            dl = date.fromisoformat(dl)
        # Kill switch: stop one day before the campaign ends (Council rule §3.7).
        if (today or date.today()) >= dl - timedelta(days=1):
            return False
    return True


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:50] or "campaign"


# ---------------------------------------------------------------- state

def empty_state() -> dict:
    return {"paused": False, "used_moments": [], "stock": [], "posts": [],
            "hook_index": 0, "previews": []}


def load_state() -> dict:
    if STATE_FILE.exists():
        with open(STATE_FILE, encoding="utf-8") as f:
            s = json.load(f)
        base = empty_state()
        base.update(s)
        return base
    return empty_state()


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True, default=str)
    tmp.replace(STATE_FILE)


# ---------------------------------------------------------------- time

def now_local(cfg: dict) -> datetime:
    return datetime.now(ZoneInfo(cfg.get("timezone", "UTC")))


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def in_posting_window(cfg: dict, at: datetime) -> bool:
    w = cfg.get("posting_window") or {}
    if not w:
        return True
    start, end = _t(w["start"]), _t(w["end"])
    t = at.timetz().replace(tzinfo=None)
    if start <= end:
        return start <= t < end
    return t >= start or t < end  # wraps midnight


def posting_day(cfg: dict, at: datetime) -> date:
    """The 'day' a post counts toward. A window that wraps midnight counts
    the early-morning hours toward the previous day."""
    w = cfg.get("posting_window") or {}
    if w:
        start, end = _t(w["start"]), _t(w["end"])
        if start > end and at.timetz().replace(tzinfo=None) < end:
            return (at - timedelta(days=1)).date()
    return at.date()


def can_post_now(cfg: dict, state: dict, at: datetime) -> tuple[bool, str]:
    if state.get("paused"):
        return False, "paused"
    if cfg.get("mode") != "auto":
        return True, "dry run: previews are not rate limited"
    if not in_posting_window(cfg, at):
        return False, "outside posting window"
    tz = at.tzinfo
    today = posting_day(cfg, at)
    sent = [p for p in state.get("posts", []) + state.get("previews", [])
            if p.get("mode") == cfg.get("mode")]
    todays = [p for p in sent
              if posting_day(cfg, datetime.fromisoformat(p["at"]).astimezone(tz)) == today]
    if len(todays) >= int(cfg.get("posts_per_day", 3)):
        return False, "daily limit reached"
    if sent:
        last = max(datetime.fromisoformat(p["at"]) for p in sent)
        gap = (at - last.astimezone(tz)).total_seconds() / 60
        if gap < int(cfg.get("min_minutes_between_posts", 50)):
            return False, f"last post {gap:.0f} min ago"
    return True, "ok"


# ---------------------------------------------------------------- shell / gh

def run(cmd: list[str], check: bool = True, capture: bool = True, **kw) -> str:
    r = subprocess.run(cmd, check=False, text=True,
                       capture_output=capture, **kw)
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])}... failed: {(r.stderr or '')[-800:]}")
    return (r.stdout or "").strip()


def repo() -> str:
    return os.environ.get("GITHUB_REPOSITORY", "yomin1832008-dev/clip-automation")


def gh(*args: str, check: bool = True) -> str:
    return run(["gh", *args, "--repo", repo()], check=check)


def ensure_release(tag: str) -> None:
    r = subprocess.run(["gh", "api", f"repos/{repo()}/releases/tags/{tag}"],
                       capture_output=True, text=True)
    if r.returncode == 0:
        return
    run(["gh", "api", "-X", "POST", f"repos/{repo()}/releases",
         "-f", f"tag_name={tag}", "-f", f"name={tag}",
         "-f", "body=Working storage for the clip pipeline. Do not delete.",
         "-f", "make_latest=false"])


def release_upload(tag: str, path: Path) -> str:
    ensure_release(tag)
    run(["gh", "release", "upload", tag, str(path), "--clobber", "--repo", repo()])
    return f"https://github.com/{repo()}/releases/download/{tag}/{path.name}"


def release_download(tag: str, name: str, dest: Path) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    run(["gh", "release", "download", tag, "-p", name, "-D", str(dest),
         "--clobber", "--repo", repo()])
    return dest / name


def release_delete_asset(tag: str, name: str) -> None:
    run(["gh", "release", "delete-asset", tag, name, "-y", "--repo", repo()], check=False)


def open_issue(title: str, body: str, labels: list[str]) -> str:
    for lb in labels:
        run(["gh", "label", "create", lb, "--repo", repo(), "--force"], check=False)
    args = ["issue", "create", "--title", title, "--body", body]
    for lb in labels:
        args += ["--label", lb]
    return gh(*args)


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def release_assets(tag: str) -> list[str]:
    r = subprocess.run(["gh", "api", f"repos/{repo()}/releases/tags/{tag}",
                        "--jq", ".assets[].name"], capture_output=True, text=True)
    return r.stdout.split() if r.returncode == 0 else []
