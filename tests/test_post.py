import json
import os
from pathlib import Path
from unittest import mock

import pipeline.post as P


class R:
    def __init__(self, data, code=200):
        self._d, self.status_code, self.text = data, code, json.dumps(data)

    def json(self):
        return self._d


def _env():
    os.environ.update(IG_ACCESS_TOKEN="t", IG_USER_ID="u")


def test_music_route_then_fallback(tmp_path):
    _env()
    v = tmp_path / "a.mp4"
    v.write_bytes(b"x" * 10)
    posts, statuses = [], iter([{"status_code": "ERROR", "status": "bad url"},
                                {"status_code": "FINISHED"}])

    def post(url, data=None, **kw):
        posts.append((url, data if isinstance(data, dict) else "bytes"))
        if url.endswith("/media"):
            return R({"id": f"c{len(posts)}"})
        if url.endswith("media_publish"):
            return R({"id": "m1"})
        return R({"success": True})

    def get(url, params=None, **kw):
        if url.endswith("/m1"):
            return R({"permalink": "https://instagram.com/reel/X/"})
        return R(next(statuses))

    with mock.patch.object(P.requests, "post", side_effect=post), \
         mock.patch.object(P.requests, "get", side_effect=get), \
         mock.patch.object(P.time, "sleep"):
        res = P.publish_reel(v, "cap", video_url="https://x/a.mp4", cover_url="https://x/a.jpg",
                             music={"audio_id": "77"}, cfg={"music": {"audio_volume": 12}})
    first = posts[0][1]
    assert json.loads(first["audio_configuration"]) == {"audio_id": "77", "audio_volume": 12,
                                                        "video_volume": 100}
    assert first["cover_url"] == "https://x/a.jpg" and first["video_url"] == "https://x/a.mp4"
    # fell back to resumable upload without music
    assert posts[1][1]["upload_type"] == "resumable" and "audio_configuration" not in posts[1][1]
    assert res["permalink"].endswith("/X/") and "music" not in res


def test_pick_music_skips_short_and_recent():
    _env()
    data = {"data": [{"audio_id": "1", "duration_in_ms": 10000},
                     {"audio_id": "2", "duration_in_ms": 60000},
                     {"audio_id": "3", "duration_in_ms": 60000}]}
    with mock.patch.object(P.requests, "get", return_value=R(data)):
        m = P.pick_music({"music": {"enabled": True, "queries": ["phonk"]}},
                         {"recent_audio": ["2"]}, 30)
    assert m["audio_id"] == "3"
    assert P.pick_music({"music": {"enabled": False}}, {}, 30) is None
