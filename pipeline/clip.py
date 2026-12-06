"""Fill the clip stock: find moments, cut, caption and render them, then park
the finished files in the 'stock' GitHub release.

Usage: python -m pipeline.clip [--local]   (--local keeps files in work/ only)
"""
from __future__ import annotations

import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import ai, faces, render, sources
from .captions import build_caption, check_clip, pick_hook
from .common import (STOCK_RELEASE, WORK, campaign_is_live, load_campaigns,
                     load_config, load_state, log, release_assets, release_delete_asset,
                     release_upload, save_state)


def _used(state: dict) -> set[str]:
    used = set(state.get("used_moments", []))
    used |= {s["moment_id"] for s in state.get("stock", [])}
    return used


def make_from_candidate(cfg: dict, state: dict, campaign: dict, cand: dict,
                        used: set[str], workdir: Path) -> dict | None:
    ccfg = cfg.get("clip", {})
    min_s = float(campaign.get("min_seconds") or ccfg.get("min_seconds", 12))
    max_s = float(campaign.get("max_seconds") or ccfg.get("max_seconds", 45))
    max_s = min(max_s, float(ccfg.get("max_seconds", 45)))
    payoff = float(ccfg.get("payoff_at_seconds", 11))

    if cand["kind"] == "clip":
        src = sources.download(cand["url"], workdir)
        dur = render.probe_duration(src)
        curve = sources.loudness_curve(src)
        peak = sources.loudest_points(curve, 0.5, 1, 9999)[0]
        win = sources.choose_window(dur, peak, min_s, max_s, payoff)
        moment_id = cand["moment_id"]
        peak_t = peak
    else:
        audio = sources.download_audio(cand["url"], workdir)
        curve = sources.loudness_curve(audio)
        peaks = sources.loudest_points(curve, 0.5, 8, 120)
        moment_id, win, src = None, None, None
        for p in peaks:
            mid = f"{cand['moment_id']}@{int(p) // 30 * 30}"
            if mid in used:
                continue
            a = max(0.0, p - payoff - 2)
            src = sources.download(cand["url"], workdir / "sec", (a, a + max_s + 6))
            dur = render.probe_duration(src)
            win = sources.choose_window(dur, p - a, min_s, max_s, payoff)
            moment_id = mid
            peak_t = p - a
            break
        if not moment_id:
            return None

    if not win:
        log(f"  skip {cand['moment_id']}: too short")
        state.setdefault("used_moments", []).append(cand["moment_id"])
        return None
    start, end = win

    # Skip clips where nobody is clearly on screen (scoreboards, menus, tiny facecams).
    min_face = float(ccfg.get("min_face_share", 0) or 0)
    if min_face:
        share = faces.largest_face_share(
            src, [peak_t - 2, peak_t, peak_t + 2, start + 1, (start + end) / 2])
        if share is not None and share < min_face:
            log(f"  skip {moment_id}: face too small on screen ({share:.2%})")
            state.setdefault("used_moments", []).append(moment_id)
            return None

    words_all = render.transcribe(src, ccfg.get("whisper_model", "base.en"))
    words = [{"w": w["w"], "s": w["s"] - start, "e": w["e"] - start}
             for w in words_all if w["s"] >= start and w["e"] <= end]
    if len(words) < 5:
        # Silent or unclear clips do badly without captions; skip them.
        log(f"  skip {cand['moment_id']}: no clear speech for captions")
        state.setdefault("used_moments", []).append(cand["moment_id"])
        return None
    streamer = campaign.get("streamer") or cand["source"].split(":", 1)[-1]
    text = render.transcript_text(words)
    written = ai.write_text(cfg, streamer, text, cand.get("title", ""))
    if not written and ai.available(cfg) and state.get("stock"):
        # AI is busy right now; keep this moment fresh and try it next run
        # instead of spending it on a generic hook.
        log(f"  defer {moment_id}: AI text unavailable, retry next run")
        state["_ai_busy"] = True
        return None
    if written:
        hook, context = written["hook"], written["context"]
        caption = build_caption(cfg, campaign, hook, written.get("caption_line") or text,
                                cand.get("title", ""), quote=not written.get("caption_line"))
    else:
        hook, context = pick_hook(cfg, state, streamer), ""
        caption = build_caption(cfg, campaign, hook, text, cand.get("title", ""))

    # Open on the payoff: ~1 s teaser of the peak, then the clip from just before it.
    tlen = float(ccfg.get("teaser_seconds", 1.2) or 0)
    teaser = None
    if tlen and peak_t - start >= 2.5:
        ts = max(0.0, peak_t - 0.4)
        teaser = (ts, min(end, ts + tlen))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = workdir / f"{campaign['slug']}-{stamp}.mp4"
    render.render(src, out, start, end, words, hook, teaser=teaser, context=context)
    tdur = (teaser[1] - teaser[0]) if teaser else 0.0
    cover = render.make_cover(out, out.with_suffix(".jpg"), tdur + max(0.0, peak_t - start),
                              hook)

    item = {
        "moment_id": moment_id, "campaign": campaign["slug"], "file": out.name,
        "cover": cover.name,
        "caption": caption, "hook": hook, "context": context, "ai_text": bool(written),
        "teaser": bool(teaser), "duration": round(end - start + tdur, 2),
        "source": cand["source"], "source_url": cand["url"],
        "created": datetime.now(timezone.utc).isoformat(),
    }
    problems = check_clip(campaign, item, sources.allowed_sources(campaign),
                          set(state.get("used_moments", [])), campaign_is_live(campaign))
    if problems:
        log(f"  rejected {moment_id}: {'; '.join(problems)}")
        state.setdefault("used_moments", []).append(moment_id)
        return None
    item["path"] = str(out)
    return item


def clean_orphans(state: dict) -> None:
    """Delete stock files that the state no longer points to."""
    keep = {s["file"] for s in state.get("stock", [])} | \
           {s.get("cover") for s in state.get("stock", []) if s.get("cover")}
    for name in release_assets(STOCK_RELEASE):
        if name not in keep:
            release_delete_asset(STOCK_RELEASE, name)
            log(f"removed orphan {name}")


def fill_stock(local: bool = False) -> int:
    cfg = load_config()
    state = load_state()
    if not local:
        clean_orphans(state)
    campaigns = load_campaigns()
    if not campaigns:
        log("no live campaigns; nothing to make")
        return 0
    need = int(cfg.get("stock_target", 4)) - len(state.get("stock", []))
    budget = min(need, int(cfg.get("max_clips_per_run", 2)))
    if budget <= 0:
        log("stock is full")
        return 0

    # Best-paying campaigns first, then take turns.
    order = sorted(campaigns.values(), key=lambda c: -float(c.get("pay_per_1k_views") or 0))
    per_campaign = {c["slug"]: 0 for c in order}
    for c in state.get("stock", []):
        if c["campaign"] in per_campaign:
            per_campaign[c["campaign"]] += 1

    made = 0
    WORK.mkdir(exist_ok=True)
    for _ in range(budget):
        order.sort(key=lambda c: per_campaign[c["slug"]])
        progressed = False
        for camp in order:
            used = _used(state)
            cands = [x for x in sources.candidates_for(camp) if x["moment_id"] not in used]
            log(f"{camp['slug']}: {len(cands)} fresh candidates")
            for cand in cands[:5]:
                wd = WORK / f"job-{made}-{abs(hash(cand['moment_id'])) % 10**8}"
                try:
                    item = make_from_candidate(cfg, state, camp, cand, used, wd)
                except Exception as e:  # noqa: BLE001
                    log(f"  failed {cand['moment_id']}: {e}")
                    state.setdefault("used_moments", []).append(cand["moment_id"])
                    item = None
                if state.get("_ai_busy"):
                    break
                if item:
                    if not local:
                        release_upload(STOCK_RELEASE, Path(item["path"]))
                        release_upload(STOCK_RELEASE, Path(item["path"]).with_suffix(".jpg"))
                        shutil.rmtree(wd, ignore_errors=True)
                        item.pop("path", None)
                    state.setdefault("stock", []).append(item)
                    per_campaign[camp["slug"]] += 1
                    made += 1
                    progressed = True
                    log(f"  made {item['file']} ({item['duration']}s)")
                    save_state(state)
                    break
            if progressed or state.pop("_ai_busy", False):
                break
        if not progressed:
            break
    save_state(state)
    log(f"made {made} clip(s); stock now {len(state['stock'])}")
    return made


if __name__ == "__main__":
    fill_stock(local="--local" in sys.argv)
