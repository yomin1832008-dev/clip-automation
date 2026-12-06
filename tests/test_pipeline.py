from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

import numpy as np

from pipeline.captions import build_caption, check_clip
from pipeline.commands import campaign_from_form
from pipeline.common import campaign_is_live, can_post_now, in_posting_window
from pipeline.render import build_ass
from pipeline.sources import allowed_sources, choose_window, loudest_points

TZ = ZoneInfo("Asia/Karachi")
CFG = {"mode": "auto", "posts_per_day": 3, "min_minutes_between_posts": 50,
       "timezone": "Asia/Karachi", "posting_window": {"start": "13:00", "end": "01:00"},
       "default_hashtags": ["#gaming", "#streamer", "#clips"]}
CAMP = {"slug": "kai", "status": "active", "platforms": ["instagram"],
        "deadline": "2099-01-01", "sources": [{"twitch": "KaiCenat"}],
        "streamer": "Kai Cenat", "required_hashtags": ["#KaiCenat"],
        "required_mentions": ["@kaicenat"], "min_seconds": 12, "max_seconds": 45}


def at(h, m=0, day=10):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


def test_window_wraps_midnight():
    assert in_posting_window(CFG, at(13))
    assert in_posting_window(CFG, at(23, 59))
    assert in_posting_window(CFG, at(0, 30))
    assert not in_posting_window(CFG, at(1, 0))
    assert not in_posting_window(CFG, at(9))


def _post(t, mode="auto"):
    return {"at": t.isoformat(), "mode": mode, "moment_id": str(t)}


def test_limits():
    st = {"posts": [], "previews": []}
    assert can_post_now(CFG, st, at(14))[0]
    st["posts"] = [_post(at(14))]
    assert not can_post_now(CFG, st, at(14, 30))[0]          # spacing
    assert can_post_now(CFG, st, at(14, 51))[0]
    st["posts"] += [_post(at(16)), _post(at(18))]
    assert can_post_now(CFG, st, at(20))[1] == "daily limit reached"
    # 00:30 still counts toward the same day
    assert can_post_now(CFG, st, at(0, 30, day=11))[1] == "daily limit reached"
    assert can_post_now(CFG, st, at(13, 0, day=11))[0]
    # dry-run previews don't count against auto mode
    st2 = {"posts": [], "previews": [_post(at(14), "dry_run")]}
    assert can_post_now(CFG, st2, at(14, 10))[0]
    assert can_post_now({**CFG, "mode": "dry_run"}, st, at(9))[0]   # previews any time
    assert not can_post_now(CFG, {"paused": True}, at(14))[0]


def test_campaign_live():
    assert campaign_is_live(CAMP)
    assert not campaign_is_live({**CAMP, "deadline": "2020-01-01"})
    assert not campaign_is_live({**CAMP, "status": "stopped"})
    assert not campaign_is_live({**CAMP, "platforms": ["tiktok"]})
    assert campaign_is_live({**CAMP, "deadline": date(2026, 12, 12)}, today=date(2026, 12, 10))
    assert not campaign_is_live({**CAMP, "deadline": date(2026, 12, 11)}, today=date(2026, 12, 10))


def test_caption_and_rules():
    cap = build_caption(CFG, CAMP, "Wait for it...", "no way he just did that " * 20, "")
    assert "#KaiCenat" in cap and "@kaicenat" in cap and "Credit: Kai Cenat" in cap
    item = {"source": "twitch:kaicenat", "moment_id": "x", "duration": 30, "caption": cap}
    assert check_clip(CAMP, item, allowed_sources(CAMP), set(), True) == []
    bad = {**item, "source": "twitch:someoneelse", "duration": 80, "caption": "hi"}
    probs = check_clip(CAMP, bad, allowed_sources(CAMP), {"x"}, False)
    assert len(probs) >= 5


def test_window_and_peaks():
    assert choose_window(30, 15, 12, 45, 11) == (4.0, 30.0)
    assert choose_window(100, 50, 12, 45, 11) == (39.0, 84.0)
    assert choose_window(100, 99, 12, 45, 11) == (88.0, 100.0)
    assert choose_window(8, 4, 12, 45, 11) is None
    curve = np.zeros(400)
    curve[100] = 10
    curve[300] = 9
    pts = loudest_points(curve, 0.5, 2, 60)
    assert pts[0] == 50.0 and 150.0 - 1 <= pts[1] <= 150.0 + 1


def test_form_parse():
    body = """### Campaign link

https://contentrewards.com/c/campaign/abc

### Campaign name

Kai Cenat Clips

### Streamer (as credited)

Kai Cenat

### Pay per 1,000 views (USD)

$1.50

### Deadline (YYYY-MM-DD)

2026-12-31

### Approved sources

https://www.twitch.tv/kaicenat
https://youtu.be/xyz

### Required hashtags

#KaiCenat, #Mafiathon

### Required mentions

_No response_

### Required caption text

_No response_

### Min seconds

15

### Max seconds

_No response_"""
    c = campaign_from_form(body)
    assert c["sources"] == [{"twitch": "kaicenat"}, {"url": "https://youtu.be/xyz"}]
    assert c["pay_per_1k_views"] == 1.5
    assert c["required_hashtags"] == ["#KaiCenat", "#Mafiathon"]
    assert "required_mentions" not in c and c["min_seconds"] == 15.0


def test_ass():
    words = [{"w": "no", "s": 0.1, "e": 0.3}, {"w": "way", "s": 0.35, "e": 0.6},
             {"w": "bro", "s": 2.0, "e": 2.3}]
    ass = build_ass(words, "Wait for it...", 10)
    assert "WAIT FOR IT" in ass and ass.count("Dialogue: 0") == 3


def test_captions_never_overlap():
    import re
    # overlapping Whisper timings, across a chunk boundary
    words = [{"w": "oh", "s": 0.0, "e": 0.5}, {"w": "i", "s": 0.4, "e": 0.6},
             {"w": "gotta", "s": 0.55, "e": 0.9}, {"w": "go", "s": 0.85, "e": 1.2},
             {"w": "now", "s": 1.1, "e": 1.4}]
    ass = build_ass(words, "", 10)
    spans = []
    for line in ass.splitlines():
        if line.startswith("Dialogue: 0"):
            a, b = re.match(r"Dialogue: 0,([\d:.]+),([\d:.]+)", line).groups()
            to_s = lambda x: sum(float(p) * m for p, m in zip(x.split(":"), (3600, 60, 1)))
            spans.append((to_s(a), to_s(b)))
    spans.sort()
    assert all(spans[i][1] <= spans[i + 1][0] + 1e-6 for i in range(len(spans) - 1))


def test_lessons():
    from datetime import timezone
    from pipeline.stats import lessons
    old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    posts = []
    for i in range(6):
        posts.append({"at": old, "hook": "A" if i < 3 else "B", "hour_local": 20, "duration": 30,
                      "permalink": f"p{i}", "metrics": {"views": 1000 if i < 3 else 300,
                      "likes": 5, "ig_reels_avg_watch_time": 9000}})
    out = " ".join(lessons(posts))
    assert "`A` averages 1,000" in out and "Retention" in out
    assert "Not enough data" in " ".join(lessons(posts[:2]))


def test_ai_parse():
    from pipeline.ai import _parse
    d = _parse('```json\n{"hook": "He bet his CARAVAN on one flip 😭 now", '
               '"context": "Yugi gambles his whole caravan in Rust", "caption_line": "No way."}\n```')
    assert d["hook"] == "He bet his CARAVAN on one flip" and "😭" not in d["hook"]
    assert _parse("no json") is None
