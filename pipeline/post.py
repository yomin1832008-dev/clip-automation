"""Post the next clip if a slot is due.

dry_run: the clip goes to the 'previews' release and an issue shows it to you.
auto:    the clip is published as an Instagram Reel and a 'submit now' issue
         reminds you to submit it on Content Rewards within 30 minutes.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .captions import check_clip
from .common import (PREVIEW_RELEASE, STOCK_RELEASE, WORK, can_post_now, campaign_is_live,
                     load_campaigns, load_config, load_state, log, now_local, open_issue,
                     release_delete_asset, release_download, release_upload, repo, save_state)
from .sources import allowed_sources

GRAPH = "https://graph.facebook.com/v22.0"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/v22.0"


class InstagramError(RuntimeError):
    pass


def _check(r: requests.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {"raw": r.text[:300]}
    if r.status_code >= 400 or "error" in data:
        err = data.get("error", data)
        raise InstagramError(f"HTTP {r.status_code}: {err}")
    return data


def _wait(cid: str, token: str) -> None:
    status = ""
    for _ in range(60):
        s = _check(requests.get(f"{GRAPH}/{cid}", params={
            "fields": "status_code,status", "access_token": token}, timeout=30))
        status = s.get("status_code", "")
        if status == "FINISHED":
            return
        if status in ("ERROR", "EXPIRED"):
            raise InstagramError(f"processing {status}: {s.get('status')}")
        time.sleep(10)
    raise InstagramError(f"processing timed out (last status {status})")


def _publish(cid: str, token: str, ig_user: str) -> dict:
    p = _check(requests.post(f"{GRAPH}/{ig_user}/media_publish", data={
        "creation_id": cid, "access_token": token}, timeout=60))
    mid = p["id"]
    info = _check(requests.get(f"{GRAPH}/{mid}", params={
        "fields": "permalink,timestamp", "access_token": token}, timeout=30))
    return {"media_id": mid, "permalink": info.get("permalink", "")}


def pick_music(cfg: dict, state: dict, seconds: float) -> dict | None:
    """A trending track that Instagram licenses for API use (Audio API)."""
    mcfg = cfg.get("music") or {}
    if not mcfg.get("enabled"):
        return None
    token, ig_user = os.environ["IG_ACCESS_TOKEN"], os.environ["IG_USER_ID"]
    recent = set(state.get("recent_audio", [])[-15:])
    for q in mcfg.get("queries") or [""]:
        params = {"audio_type": "music", "user_id": ig_user, "access_token": token}
        if q:
            params["search_query"] = q
        items = []
        try:
            r = requests.get(f"{GRAPH}/ig_audio", params=params, timeout=30)
            if r.status_code == 200:
                items = r.json().get("data", [])
                log(f"audio search '{q}': {len(items)} tracks")
            else:
                log(f"audio search HTTP {r.status_code}: {r.text[:200]}")
        except Exception as e:  # noqa: BLE001
            log(f"audio search failed: {e}")
        for a in items:
            aid = str(a.get("audio_id") or a.get("id") or "")
            dur = int(a.get("duration_in_ms") or 0)
            if aid and aid not in recent and (dur == 0 or dur >= seconds * 1000):
                return {"audio_id": aid, "title": a.get("title", ""),
                        "artist": a.get("display_artist", "")}
    log("no licensed track found; posting without music")
    return None


def publish_reel(video: Path, caption: str, *, video_url: str = "", cover_url: str = "",
                 music: dict | None = None, cfg: dict | None = None) -> dict:
    token = os.environ["IG_ACCESS_TOKEN"]
    ig_user = os.environ["IG_USER_ID"]
    base = {"media_type": "REELS", "caption": caption, "share_to_feed": "true",
            "access_token": token}
    if cover_url:
        base["cover_url"] = cover_url

    # Licensed music at low volume needs the video_url route.
    if music and video_url:
        mcfg = (cfg or {}).get("music") or {}
        try:
            c = _check(requests.post(f"{GRAPH}/{ig_user}/media", data={
                **base, "video_url": video_url,
                "audio_configuration": json.dumps({
                    "audio_id": music["audio_id"],
                    "audio_volume": int(mcfg.get("audio_volume", 12)),
                    "video_volume": int(mcfg.get("video_volume", 100))})}, timeout=60))
            _wait(c["id"], token)
            res = _publish(c["id"], token, ig_user)
            res["music"] = music
            return res
        except InstagramError as e:
            log(f"music upload failed, posting without music: {e}")

    # Plain resumable upload of the file.
    c = _check(requests.post(f"{GRAPH}/{ig_user}/media", data={
        **base, "upload_type": "resumable"}, timeout=60))
    cid = c["id"]
    size = video.stat().st_size
    with open(video, "rb") as f:
        _check(requests.post(f"{RUPLOAD}/{cid}", data=f, timeout=600, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)}))
    _wait(cid, token)
    return _publish(cid, token, ig_user)


def push_alert(title: str, message: str, click: str = "") -> None:
    """Instant phone notification through ntfy.sh (free, no account).
    Set the NTFY_TOPIC secret and subscribe to that topic in the ntfy app."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return
    headers = {"Title": title, "Priority": "urgent", "Tags": "rotating_light"}
    if click:
        headers["Click"] = click
    try:
        requests.post(f"https://ntfy.sh/{topic}", data=message.encode("utf-8"),
                      headers=headers, timeout=15)
    except Exception as e:  # noqa: BLE001
        log(f"push alert failed: {e}")


def _drop_from_stock(state: dict, item: dict) -> None:
    state["stock"] = [s for s in state["stock"] if s["file"] != item["file"]]
    release_delete_asset(STOCK_RELEASE, item["file"])
    if item.get("cover"):
        release_delete_asset(STOCK_RELEASE, item["cover"])


def post_next() -> str:
    cfg = load_config()
    state = load_state()
    at = now_local(cfg)
    ok, why = can_post_now(cfg, state, at)
    if not ok:
        log(f"not posting: {why}")
        return why
    campaigns = load_campaigns(include_inactive=True)
    posted = {p["moment_id"] for p in state.get("posts", [])}

    for item in sorted(state.get("stock", []), key=lambda s: s["created"]):
        camp = campaigns.get(item["campaign"])
        if not camp:
            log(f"dropping {item['file']}: campaign file removed")
            _drop_from_stock(state, item)
            continue
        problems = check_clip(camp, item, allowed_sources(camp), posted, campaign_is_live(camp))
        if problems:
            log(f"dropping {item['file']}: {'; '.join(problems)}")
            _drop_from_stock(state, item)
            continue

        local = release_download(STOCK_RELEASE, item["file"], WORK / "post")
        mode = cfg.get("mode", "dry_run")
        rec = {"moment_id": item["moment_id"], "campaign": item["campaign"],
               "file": item["file"], "at": datetime.now(timezone.utc).isoformat(),
               "mode": mode}

        if mode == "auto":
            asset = f"https://github.com/{repo()}/releases/download/{STOCK_RELEASE}/"
            use_music = camp.get("music", True)
            music = pick_music(cfg, state, float(item["duration"])) if use_music else None
            res = publish_reel(local, item["caption"],
                               video_url=asset + item["file"],
                               cover_url=asset + item["cover"] if item.get("cover") else "",
                               music=music, cfg=cfg)
            if res.get("music"):
                state.setdefault("recent_audio", []).append(res["music"]["audio_id"])
            rec.update(res)
            rec["hook"] = item.get("hook")
            rec["hour_local"] = at.hour
            rec["duration"] = item.get("duration")
            state.setdefault("posts", []).append(rec)
            state.setdefault("used_moments", []).append(item["moment_id"])
            _drop_from_stock(state, item)
            save_state(state)
            owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
            deadline = (datetime.now(timezone.utc).astimezone(at.tzinfo)
                        + timedelta(minutes=20)).strftime("%I:%M %p")
            body = (
                f"@{owner} **Submit NOW, before {deadline}.** Content Rewards closes at 30 minutes "
                f"after posting; the check itself can take a minute, so do not wait.\n\n"
                f"### 1️⃣ Post link (copy this)\n{res['permalink']}\n\n"
                f"### 2️⃣ Campaign (open, tap Submit, paste)\n"
                f"{camp.get('campaign_url', '(no link saved)')}\n\n"
                f"Close this issue when done.\n\n---\n"
                f"Campaign: `{camp['slug']}` · Length: {item['duration']}s · "
                f"Source: {item['source_url']}\n\n**Caption used**\n\n```\n{item['caption']}\n```"
            )
            open_issue(f"📮 SUBMIT by {deadline}: {camp.get('name', camp['slug'])}", body, ["submit"])
            push_alert(f"Submit by {deadline}", f"{res['permalink']}\n\nCampaign: "
                       f"{camp.get('campaign_url', '')}", click=camp.get("campaign_url", ""))
            log(f"posted {res['permalink']}")
            return "posted"

        # dry run: show it to you instead of posting
        url = release_upload(PREVIEW_RELEASE, local)
        rec["preview_url"] = url
        state.setdefault("previews", []).append(rec)
        state.setdefault("used_moments", []).append(item["moment_id"])
        _drop_from_stock(state, item)
        save_state(state)
        body = (
            f"@{os.environ.get('GITHUB_REPOSITORY_OWNER', '')} "
            f"Dry run: this would have been posted now.\n\n"
            f"▶️ **Watch:** {url}\n\n"
            f"Campaign: `{camp['slug']}` · Length: {item['duration']}s · Hook: {item['hook']}\n"
            f"Source: {item['source_url']}\n\n**Caption**\n\n```\n{item['caption']}\n```\n\n"
            f"If something looks off, tell Claude in the chat what to change. "
            f"When the clips look right, set `mode: auto` in `config.yaml` "
            f"or comment `/mode auto` on any issue."
        )
        open_issue(f"🎬 Dry-run clip: {camp.get('name', camp['slug'])}", body, ["dry-run"])
        log(f"preview ready {url}")
        return "previewed"

    log("nothing in stock to post")
    return "empty"


if __name__ == "__main__":
    print(f"repo {repo()}")
    # Dry run: send every clip in stock so you can review them quickly.
    for _ in range(10):
        if post_next() != "previewed" or load_config().get("mode") == "auto":
            break
