"""Evidence capture: the camera frame and the last few seconds of audio behind each scan.

The live bridge keeps the latest JPEG frame and a short rolling buffer of microphone audio per session.
When a scan finishes, both are saved as evidence for that scan:
  - Cloud Storage (gs://$EVIDENCE_BUCKET/evidence/<scan_id>/photo.jpg, audio.wav) when EVIDENCE_BUCKET is set
  - otherwise kept in memory (demo mode)
The console fetches them through /api/evidence/<scan_id>/<kind>, so the bucket can stay private.
"""
from __future__ import annotations

import io
import logging
import os
import wave
from collections import deque

log = logging.getLogger("mediproof.evidence")

BUCKET = os.environ.get("EVIDENCE_BUCKET", "")
AUDIO_RATE = 16000
AUDIO_SECONDS = 8

_frames: dict[str, bytes] = {}
_audio: dict[str, deque] = {}
_memory: dict[tuple[str, str], tuple[bytes, str]] = {}
_index: dict[str, list[dict]] = {}
_gcs = None


def remember_frame(session_id: str, jpeg: bytes):
    _frames[session_id] = jpeg


def remember_audio(session_id: str, pcm: bytes):
    buf = _audio.setdefault(session_id, deque())
    buf.append(pcm)
    total = sum(len(b) for b in buf)
    while buf and total > AUDIO_RATE * 2 * AUDIO_SECONDS:
        total -= len(buf.popleft())


def latest_frame(session_id: str | None) -> bytes | None:
    return _frames.get(session_id or "")


def forget(session_id: str):
    _frames.pop(session_id, None)
    _audio.pop(session_id, None)


def _wav(pcm: bytes) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(AUDIO_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def _bucket():
    global _gcs
    if _gcs is None:
        from google.cloud import storage
        _gcs = storage.Client().bucket(BUCKET)
    return _gcs


def _put(scan_id: str, kind: str, data: bytes, mime: str) -> dict:
    name = f"evidence/{scan_id}/{'photo.jpg' if kind == 'photo' else 'audio.wav'}"
    uri = None
    if BUCKET:
        try:
            _bucket().blob(name).upload_from_string(data, content_type=mime)
            uri = f"gs://{BUCKET}/{name}"
        except Exception as exc:  # never lose the evidence because of a storage hiccup
            log.warning("evidence upload failed: %s", exc)
    _memory[(scan_id, kind)] = (data, mime)
    return {"kind": kind, "uri": uri or f"memory://{name}", "url": f"/api/evidence/{scan_id}/{kind}",
            "bytes": len(data)}


def save_for_scan(scan_id: str, session_id: str | None) -> list[dict]:
    """Save the current frame + audio snippet for a scan. Returns evidence descriptors."""
    items = []
    frame = latest_frame(session_id)
    if frame:
        items.append(_put(scan_id, "photo", frame, "image/jpeg"))
    buf = _audio.get(session_id or "")
    if buf:
        items.append(_put(scan_id, "audio", _wav(b"".join(buf)), "audio/wav"))
    if items:
        _index[scan_id] = items
    return items


def get(scan_id: str, kind: str) -> tuple[bytes, str] | None:
    hit = _memory.get((scan_id, kind))
    if hit:
        return hit
    if BUCKET:
        try:
            name = f"evidence/{scan_id}/{'photo.jpg' if kind == 'photo' else 'audio.wav'}"
            data = _bucket().blob(name).download_as_bytes()
            return data, "image/jpeg" if kind == "photo" else "audio/wav"
        except Exception:
            return None
    return None


def reset():
    """Forget all evidence: in memory and, when a bucket is configured, every object under evidence/."""
    _memory.clear()
    _index.clear()
    _frames.clear()
    _audio.clear()
    if BUCKET:
        try:
            for blob in _bucket().client.list_blobs(BUCKET, prefix="evidence/"):
                blob.delete()
        except Exception as exc:
            log.warning("evidence delete failed: %s", exc)
