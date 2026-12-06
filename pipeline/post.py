"""Post the next clip if a slot is due.

dry_run: the clip goes to the 'previews' release and an issue shows it to you.
auto:    the clip is published as an Instagram Reel and a 'submit now' issue
         reminds you to submit it on Content Rewards within 30 minutes.
"""
from __future__ import annotations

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


def publish_reel(video: Path, caption: str) -> dict:
    token = os.environ["IG_ACCESS_TOKEN"]
    ig_user = os.environ["IG_USER_ID"]
    # 1. container for a resumable upload
    c = _check(requests.post(f"{GRAPH}/{ig_user}/media", data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption,
        "share_to_feed": "true", "access_token": token}, timeout=60))
    cid = c["id"]
    # 2. upload the bytes
    size = video.stat().st_size
    with open(video, "rb") as f:
        _check(requests.post(f"{RUPLOAD}/{cid}", data=f, timeout=600, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)}))
    # 3. wait for Instagram to process it
    status = ""
    for _ in range(60):
        s = _check(requests.get(f"{GRAPH}/{cid}", params={
            "fields": "status_code,status", "access_token": token}, timeout=30))
        status = s.get("status_code", "")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise InstagramError(f"processing {status}: {s.get('status')}")
        time.sleep(10)
    else:
        raise InstagramError(f"processing timed out (last status {status})")
    # 4. publish
    p = _check(requests.post(f"{GRAPH}/{ig_user}/media_publish", data={
        "creation_id": cid, "access_token": token}, timeout=60))
    mid = p["id"]
    info = _check(requests.get(f"{GRAPH}/{mid}", params={
        "fields": "permalink,timestamp", "access_token": token}, timeout=30))
    return {"media_id": mid, "permalink": info.get("permalink", "")}


def _drop_from_stock(state: dict, item: dict) -> None:
    state["stock"] = [s for s in state["stock"] if s["file"] != item["file"]]
    release_delete_asset(STOCK_RELEASE, item["file"])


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
            res = publish_reel(local, item["caption"])
            rec.update(res)
            state.setdefault("posts", []).append(rec)
            state.setdefault("used_moments", []).append(item["moment_id"])
            _drop_from_stock(state, item)
            save_state(state)
            owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
            deadline = (datetime.now(timezone.utc).astimezone(at.tzinfo)
                        + timedelta(minutes=30)).strftime("%I:%M %p")
            body = (
                f"@{owner} **Submit before {deadline}** (30-minute rule).\n\n"
                f"### 1️⃣ Post link (copy this)\n{res['permalink']}\n\n"
                f"### 2️⃣ Campaign (open, tap Submit, paste)\n"
                f"{camp.get('campaign_url', '(no link saved)')}\n\n"
                f"Close this issue when done.\n\n---\n"
                f"Campaign: `{camp['slug']}` · Length: {item['duration']}s · "
                f"Source: {item['source_url']}\n\n**Caption used**\n\n```\n{item['caption']}\n```"
            )
            open_issue(f"📮 SUBMIT by {deadline}: {camp.get('name', camp['slug'])}", body, ["submit"])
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
            f"If something looks off, comment here and tell Claude what to change. "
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
    post_next()
