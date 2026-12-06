"""How big is the biggest face on screen around the payoff? Used to skip clips
where the streamer is only a tiny facecam over a scoreboard or menu."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .common import log

_cascade = None


def largest_face_share(media: Path, times: list[float]) -> float | None:
    """Largest face area / frame area over the sampled frames (0.0-1.0).
    None if OpenCV is unavailable."""
    global _cascade
    try:
        import cv2
    except Exception as e:  # noqa: BLE001
        log(f"opencv not available ({e}); face check skipped")
        return None
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(cv2.data.haarcascades +
                                         "haarcascade_frontalface_default.xml")
    best = 0.0
    for t in times:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(media),
             "-frames:v", "1", "-vf", "scale=640:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True)
        if not proc.stdout:
            continue
        img = cv2.imdecode(np.frombuffer(proc.stdout, np.uint8), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        faces = _cascade.detectMultiScale(img, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))
        area = img.shape[0] * img.shape[1]
        for (_, _, w, h) in faces:
            best = max(best, (w * h) / area)
    return best
