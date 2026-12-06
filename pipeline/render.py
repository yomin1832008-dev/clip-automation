"""Turn a 16:9 moment into a 9:16 reel: blurred fill, gameplay in the middle,
a hook line for the first 2.5 s and word-by-word captions."""
from __future__ import annotations

from pathlib import Path

from .common import log, run

W, H = 1080, 1920
HOOK_SECONDS = 2.5


# ------------------------------------------------------------ transcription

_model = None


def transcribe(media: Path, model_name: str) -> list[dict]:
    """Word timings [{'w','s','e'}]. Empty list if Whisper is unavailable."""
    global _model
    try:
        from faster_whisper import WhisperModel
    except Exception as e:  # noqa: BLE001
        log(f"whisper not available ({e}); captions skipped")
        return []
    try:
        import subprocess

        import numpy as np
        if _model is None:
            _model = WhisperModel(model_name, device="cpu", compute_type="int8")
        # Decode with ffmpeg ourselves: avoids PyAV version breakage.
        pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", str(media), "-ac", "1",
                              "-ar", "16000", "-f", "s16le", "-"],
                             capture_output=True, check=True).stdout
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        segs, _ = _model.transcribe(audio, word_timestamps=True,
                                    vad_filter=True, language="en")
        words = []
        for s in segs:
            for w in s.words or []:
                txt = w.word.strip()
                if txt:
                    words.append({"w": txt, "s": float(w.start), "e": float(w.end)})
        return words
    except Exception as e:  # noqa: BLE001
        log(f"transcription failed ({e}); captions skipped")
        return []


def transcript_text(words: list[dict]) -> str:
    return " ".join(w["w"] for w in words).strip()


# ------------------------------------------------------------ subtitles

def _ts(t: float) -> str:
    t = max(0.0, t)
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words: list[dict], hook: str, duration: float) -> str:
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,DejaVu Sans,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,3,0,0,8,70,70,300,1
Style: Cap,DejaVu Sans,88,&H00FFFFFF,&H0000F0FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if hook:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(min(HOOK_SECONDS, duration))},Hook,,0,0,0,,"
                     f"{_esc(hook.upper())}")
    # 1-3 words per card; the current word is yellow.
    i = 0
    while i < len(words):
        chunk = words[i:i + 3]
        # break early on a long pause
        for j in range(1, len(chunk)):
            if chunk[j]["s"] - chunk[j - 1]["e"] > 0.6:
                chunk = chunk[:j]
                break
        for k, w in enumerate(chunk):
            start = w["s"]
            end = chunk[k + 1]["s"] if k + 1 < len(chunk) else w["e"] + 0.15
            parts = []
            for m, x in enumerate(chunk):
                t = _esc(x["w"]).upper()
                parts.append("{\\c&H0000F0FF&}" + t + "{\\c&H00FFFFFF&}" if m == k else t)
            lines.append(f"Dialogue: 0,{_ts(start)},{_ts(min(end, duration))},Cap,,0,0,0,,"
                         + " ".join(parts))
        i += len(chunk)
    return head + "\n".join(lines) + "\n"


# ------------------------------------------------------------ ffmpeg

def render(src: Path, out: Path, start: float, end: float, words: list[dict],
           hook: str) -> Path:
    """`words` must already be relative to `start`."""
    duration = end - start
    ass = out.with_suffix(".ass")
    ass.write_text(build_ass(words, hook, duration), encoding="utf-8")
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    vf = (
        f"[0:v]split=2[a][b];"
        f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"boxblur=24:2,eq=brightness=-0.08[bg];"
        f"[b]scale=w='if(gt(a,{W}/760),-2,{W})':h='if(gt(a,{W}/760),760,-2)',"
        f"crop='min(iw,{W})':'min(ih,1700)'[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-80,"
        f"subtitles='{ass_arg}',fps=30,format=yuv420p[v]"
    )
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-to", f"{end:.2f}",
         "-i", str(src), "-filter_complex", vf, "-map", "[v]", "-map", "0:a?",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
         "-profile:v", "high", "-level", "4.1", "-maxrate", "8M", "-bufsize", "16M",
         "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
         "-movflags", "+faststart", str(out)])
    return out


def probe_duration(media: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", str(media)])
    try:
        return float(out)
    except ValueError:
        return 0.0
