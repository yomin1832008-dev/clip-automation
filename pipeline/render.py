"""Turn a 16:9 moment into a 9:16 reel: blurred fill, gameplay in the middle,
a hook line for the first 2.5 s and word-by-word captions."""
from __future__ import annotations

from pathlib import Path

from .common import log, run

W, H = 1080, 1920
FONT = "Bangers"  # SIL OFL, closest free match to the MrBeast caption look
FONTS_DIR = Path(__file__).resolve().parent.parent / "fonts"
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
    head = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,{FONT},150,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,2,0,1,10,5,8,60,60,190,1
Style: Cap,{FONT},160,&H00FFFFFF,&H0000F0FF,&H00000000,&H80000000,0,0,0,0,100,100,2,0,1,11,5,2,50,50,470,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""".replace("{FONT}", FONT)
    lines = []
    if hook:
        lines.append(f"Dialogue: 1,{_ts(0)},{_ts(min(HOOK_SECONDS, duration))},Hook,,0,0,0,,"
                     "{\\fscx70\\fscy70\\t(0,120,\\fscx100\\fscy100)\\c&H0000F0FF&}"
                     + _esc(hook.upper()))
    # 1-3 words per card; the current word is yellow. Build every card first,
    # then make sure no two cards are ever on screen at the same time.
    cards: list[tuple[float, float, str]] = []
    i = 0
    while i < len(words):
        chunk = words[i:i + 3]
        for j in range(1, len(chunk)):
            if chunk[j]["s"] - chunk[j - 1]["e"] > 0.6:   # break on a pause
                chunk = chunk[:j]
                break
        for k, w in enumerate(chunk):
            start = w["s"]
            end = chunk[k + 1]["s"] if k + 1 < len(chunk) else w["e"] + 0.15
            parts = []
            for m, x in enumerate(chunk):
                txt = _esc(x["w"]).upper()
                parts.append("{\\c&H0000F0FF&\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}"
                             + txt + "{\\c&H00FFFFFF&\\fscx100\\fscy100}" if m == k else txt)
            cards.append((start, end, " ".join(parts)))
        i += len(chunk)
    cards.sort(key=lambda c: c[0])
    for n, (start, end, text) in enumerate(cards):
        if n + 1 < len(cards):
            end = min(end, cards[n + 1][0])
        end = min(end, duration)
        if end - start < 0.04:
            continue
        lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{text}")
    return head + "\n".join(lines) + "\n"


# ------------------------------------------------------------ ffmpeg

def _farg(p: Path) -> str:
    return str(p).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def render(src: Path, out: Path, start: float, end: float, words: list[dict],
           hook: str) -> Path:
    """`words` must already be relative to `start`."""
    duration = end - start
    ass = out.with_suffix(".ass")
    ass.write_text(build_ass(words, hook, duration), encoding="utf-8")
    ass_arg = _farg(ass)
    fonts_arg = _farg(FONTS_DIR)
    vf = (
        f"[0:v]split=2[a][b];"
        f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"boxblur=24:2,eq=brightness=-0.08[bg];"
        f"[b]scale=w='if(gt(a,{W}/760),-2,{W})':h='if(gt(a,{W}/760),760,-2)',"
        f"crop='min(iw,{W})':'min(ih,1700)'[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2-80,"
        f"subtitles='{ass_arg}':fontsdir='{fonts_arg}',fps=30,format=yuv420p[v]"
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


def make_cover(video: Path, out: Path, at: float, text: str) -> Path:
    """Reel cover: the frame at `at` seconds with the hook in big Bangers text."""
    ass = out.with_suffix(".cover.ass")
    ass.write_text(build_ass([], "", 1).split("[Events]")[0] + "[Events]\n"
                   "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                   "Dialogue: 0,0:00:00.00,0:00:05.00,Hook,,0,0,0,,{\\an8\\fs200\\c&H0000F0FF&}"
                   + _esc(text.upper()) + "\n", encoding="utf-8")
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, at):.2f}", "-i", str(video),
         "-frames:v", "1", "-vf", f"subtitles='{_farg(ass)}':fontsdir='{_farg(FONTS_DIR)}'",
         "-q:v", "3", str(out)])
    return out
