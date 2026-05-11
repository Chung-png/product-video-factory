"""Vietnamese TTS via edge-tts.

Edge-tts has one annoying quirk: for ``vi-VN-*`` voices it never emits any
``WordBoundary`` events, so we can't get word-level timing the same way we do
for English. To get accurate subtitle sync we synthesize **each script segment
separately**, measure its duration with ffprobe, then linearly distribute
words across that segment.

The result is a single concatenated MP3 + a list of ``WordCue`` entries the
renderer turns into ASS karaoke subtitles.
"""
from __future__ import annotations

import asyncio
import logging
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import edge_tts

from .binaries import ffmpeg, ffprobe

log = logging.getLogger(__name__)


@dataclass
class WordCue:
    start_sec: float
    end_sec: float
    text: str


@dataclass
class TTSResult:
    audio_path: Path
    duration_sec: float
    cues: list[WordCue]


def _ffprobe_duration(path: Path) -> float:
    r = subprocess.run(
        [
            ffprobe(),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def _split_words(text: str) -> list[str]:
    """Vietnamese word splitter — accept punctuation as part of the preceding token."""
    # Token = non-whitespace run.
    return [w for w in re.split(r"\s+", text.strip()) if w]


async def _synthesize_one(
    text: str,
    out_path: Path,
    voice: str,
    rate: str,
    max_attempts: int = 4,
) -> tuple[float, list]:
    """Stream a single sentence to ``out_path``. Returns (duration, raw_boundaries).

    Microsoft's Edge TTS endpoint occasionally returns an empty stream and
    raises ``edge_tts.exceptions.NoAudioReceived`` even for valid inputs.
    We retry a handful of times with exponential backoff before giving up.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)

    raw: list[tuple[float, float, str]] = []
    last_end = 0.0

    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        raw = []
        last_end = 0.0
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
        try:
            with out_path.open("wb") as f:
                async for chunk in communicate.stream():
                    t = chunk["type"]
                    if t == "audio":
                        f.write(chunk["data"])
                    elif t == "WordBoundary":
                        start = chunk["offset"] / 1e7
                        dur = chunk["duration"] / 1e7
                        end = start + dur
                        raw.append((start, end, chunk["text"]))
                        last_end = max(last_end, end)
            if out_path.exists() and out_path.stat().st_size > 0:
                break
            # Empty file = no audio. Treat the same way as NoAudioReceived.
            raise edge_tts.exceptions.NoAudioReceived(
                "edge-tts returned a zero-byte stream"
            )
        except edge_tts.exceptions.NoAudioReceived as e:
            last_exc = e
            if attempt < max_attempts:
                backoff = 0.6 * (2 ** (attempt - 1))
                log.warning(
                    "edge-tts NoAudioReceived (attempt %d/%d), retrying in %.1fs: %r",
                    attempt,
                    max_attempts,
                    backoff,
                    text[:60],
                )
                await asyncio.sleep(backoff)
                continue
            raise
        except Exception:
            raise
    else:  # pragma: no cover — loop always breaks or raises
        if last_exc is not None:
            raise last_exc

    # Always trust ffprobe over edge-tts' boundary-derived duration: for
    # languages with no WordBoundary support the latter is just 0.
    real = _ffprobe_duration(out_path)
    return max(real, last_end), raw


def _words_to_cues(text: str, duration: float, offset: float) -> list[WordCue]:
    """Distribute words evenly across the segment when no boundary info is available."""
    words = _split_words(text)
    if not words or duration <= 0:
        return []
    cues: list[WordCue] = []
    # Weight each word by its length so longer tokens get more screen time.
    weights = [max(len(w), 1) for w in words]
    total_w = sum(weights)
    t = offset
    for w, wt in zip(words, weights, strict=False):
        dur = duration * (wt / total_w)
        cues.append(WordCue(start_sec=t, end_sec=t + dur, text=w))
        t += dur
    return cues


async def synthesize_segments(
    segments: list[str],
    out_path: Path,
    voice: str = "vi-VN-HoaiMyNeural",
    rate: str = "+0%",
) -> TTSResult:
    """Synthesize each segment individually, concat them, return word cues.

    Per-segment synthesis lets us recover accurate timing even when edge-tts
    emits zero word boundaries (Vietnamese).
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="pvf-tts-"))
    segment_files: list[Path] = []
    all_cues: list[WordCue] = []
    offset = 0.0

    for i, seg_text in enumerate(segments):
        seg = seg_text.strip()
        if not seg:
            continue
        seg_path = work_dir / f"seg_{i:02d}.mp3"
        dur, raw = await _synthesize_one(seg, seg_path, voice, rate)
        segment_files.append(seg_path)

        if raw:
            for start, end, txt in raw:
                all_cues.append(
                    WordCue(start_sec=offset + start, end_sec=offset + end, text=txt)
                )
        else:
            all_cues.extend(_words_to_cues(seg, dur, offset))
        offset += dur

    if not segment_files:
        raise RuntimeError("Không có đoạn nào để TTS.")

    # ffmpeg concat-demuxer approach with absolute paths.
    #
    # Use a sync subprocess via ``asyncio.to_thread`` instead of
    # ``asyncio.create_subprocess_exec`` because on Windows uvicorn pins
    # asyncio to the ``SelectorEventLoop``, which raises
    # ``NotImplementedError`` on subprocess creation.
    list_path = work_dir / "concat.txt"
    list_path.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in segment_files), encoding="utf-8"
    )
    result = await asyncio.to_thread(
        subprocess.run,
        [
            ffmpeg(),
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
            "-c",
            "copy",
            str(out_path),
        ],
        capture_output=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"ffmpeg TTS concat failed: {result.stderr.decode('utf-8', 'ignore')[-400:]}"
        )

    duration = _ffprobe_duration(out_path)
    return TTSResult(audio_path=out_path, duration_sec=duration, cues=all_cues)


async def synthesize(
    text: str,
    out_path: Path,
    voice: str = "vi-VN-HoaiMyNeural",
    rate: str = "+0%",
) -> TTSResult:
    """Single-string entrypoint kept for back-compat. Internally splits on sentences."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not sentences:
        sentences = [text]
    return await synthesize_segments(sentences, out_path, voice=voice, rate=rate)


async def list_vietnamese_voices() -> list[dict]:
    voices = await edge_tts.list_voices()
    return [v for v in voices if v.get("Locale", "").startswith("vi")]
