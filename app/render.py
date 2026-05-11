"""Render a 9:16 MP4 from product images + TTS audio + word-level subtitles.

The render pipeline is:

1. Download all product images, normalize each to a 1080×1920 frame with a
   blurred background fill (so portrait + landscape images both look ok).
2. Build a Ken-Burns–style zoompan video clip for every script segment.
3. Concatenate the clips, overlay an ASS karaoke subtitle, mux the TTS voice
   and optional background music.

Everything is done via ``ffmpeg``; we never touch raw pixels in Python beyond
PIL preprocessing.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import shutil
import subprocess
import textwrap
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image, ImageFilter

from .binaries import ffmpeg, ffprobe
from .config import settings
from .models import Product, Script
from .templates import Template
from .tts import TTSResult, WordCue

log = logging.getLogger(__name__)

CANVAS_W = 1080
CANVAS_H = 1920


@dataclass
class RenderResult:
    video_path: Path
    audio_path: Path
    subtitle_path: Path
    duration_sec: float


async def _download_images(product: Product, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    async with httpx.AsyncClient(timeout=20.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
        for i, url in enumerate(product.images[:8]):
            try:
                r = await client.get(url)
                if r.status_code != 200:
                    continue
                p = out_dir / f"img_{i:02d}.jpg"
                p.write_bytes(r.content)
                paths.append(p)
            except httpx.HTTPError as e:
                log.warning("Failed to download image %s: %s", url, e)
    if not paths:
        # Fall back to a blank gray frame so the pipeline can still finish.
        blank = out_dir / "blank.jpg"
        Image.new("RGB", (CANVAS_W, CANVAS_H), (40, 40, 40)).save(blank, "JPEG", quality=90)
        paths.append(blank)
    return paths


def _normalize_image(src: Path, dst: Path) -> None:
    """Fit the image into 1080×1920 with a blurred background fill."""
    img = Image.open(src).convert("RGB")
    # Blurred background = the same image, scaled to fill, then blurred.
    bg = img.copy()
    bg_ratio = max(CANVAS_W / bg.width, CANVAS_H / bg.height)
    bg = bg.resize((int(bg.width * bg_ratio), int(bg.height * bg_ratio)), Image.LANCZOS)
    bx = (bg.width - CANVAS_W) // 2
    by = (bg.height - CANVAS_H) // 2
    bg = bg.crop((bx, by, bx + CANVAS_W, by + CANVAS_H))
    bg = bg.filter(ImageFilter.GaussianBlur(radius=40))
    # Darken the background a bit for legibility.
    dark = Image.new("RGB", bg.size, (0, 0, 0))
    bg = Image.blend(bg, dark, 0.35)

    # Fit the original image (preserve aspect) inside an area ~85% of canvas.
    fg_max_w = int(CANVAS_W * 0.92)
    fg_max_h = int(CANVAS_H * 0.78)
    fg = img.copy()
    fg.thumbnail((fg_max_w, fg_max_h), Image.LANCZOS)

    fx = (CANVAS_W - fg.width) // 2
    fy = int(CANVAS_H * 0.10)
    bg.paste(fg, (fx, fy))
    bg.save(dst, "JPEG", quality=92)


def _normalize_all(paths: list[Path], out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    normalized: list[Path] = []
    for i, p in enumerate(paths):
        dst = out_dir / f"norm_{i:02d}.jpg"
        try:
            _normalize_image(p, dst)
            normalized.append(dst)
        except Exception as e:  # noqa: BLE001
            log.warning("Failed to normalize %s: %s", p, e)
    return normalized


def _ass_color(c: str) -> str:
    """Pass-through helper kept for readability — colors are stored as ASS literals already."""
    return c


def _ass_time(t: float) -> str:
    if t < 0:
        t = 0
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t - (h * 3600 + m * 60)
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _group_words_into_lines(cues: list[WordCue], max_chars: int = 22) -> list[list[WordCue]]:
    """Pack consecutive words into screen lines of roughly ``max_chars`` chars."""
    lines: list[list[WordCue]] = []
    current: list[WordCue] = []
    cur_len = 0
    for cue in cues:
        w = cue.text
        added = len(w) + (1 if current else 0)
        if cur_len + added > max_chars and current:
            lines.append(current)
            current = [cue]
            cur_len = len(w)
        else:
            current.append(cue)
            cur_len += added
    if current:
        lines.append(current)
    return lines


def build_ass_subtitle(cues: list[WordCue], template: Template, out_path: Path) -> Path:
    """Karaoke-style subtitle: words light up in sync with the voice."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = _group_words_into_lines(cues)

    primary = template.primary_color
    karaoke = template.karaoke_color
    outline = template.outline_color

    header = textwrap.dedent(
        f"""\
        [Script Info]
        ScriptType: v4.00+
        PlayResX: {CANVAS_W}
        PlayResY: {CANVAS_H}
        WrapStyle: 2
        ScaledBorderAndShadow: yes

        [V4+ Styles]
        Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
        Style: Karaoke,Arial,84,{primary},{karaoke},{outline},&H80000000,1,0,0,0,100,100,0,0,1,5,1,2,80,80,260,1

        [Events]
        Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
        """
    )

    events: list[str] = []
    for line in lines:
        if not line:
            continue
        start = line[0].start_sec
        end = line[-1].end_sec + 0.05
        # Build karaoke tags: each word fades in at its own start. Word durations
        # are in centiseconds for the \kf tag.
        parts: list[str] = []
        prev_end = start
        for w in line:
            # Gap before the word counts as a pause we still display dimmed.
            gap_cs = max(0, int((w.start_sec - prev_end) * 100))
            if gap_cs:
                parts.append(rf"{{\kf{gap_cs}}} ")
            dur_cs = max(1, int((w.end_sec - w.start_sec) * 100))
            parts.append(rf"{{\kf{dur_cs}}}{w.text} ")
            prev_end = w.end_sec
        text = "".join(parts).strip()
        events.append(
            f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Karaoke,,0,0,0,,{text}"
        )

    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_path


def _segment_durations(script: Script, total_sec: float) -> list[float]:
    """Distribute total audio duration across hook + body + cta segments.

    Weighting is roughly proportional to character count of each piece so faster
    sentences don't get cut off.
    """
    pieces = [script.hook] + [s.text for s in script.body] + [script.cta]
    weights = [max(len(p), 1) for p in pieces]
    total_w = sum(weights)
    return [total_sec * w / total_w for w in weights]


def _image_for_segment(script: Script, seg_index: int, n_images: int) -> int:
    """Map segment index → image index, looping if needed."""
    if n_images == 0:
        return 0
    # 0 = hook (image 0), then body[i].image_index, then cta = last image.
    pieces = len(script.body) + 2
    if seg_index == 0:
        return 0
    if seg_index == pieces - 1:
        return min(n_images - 1, pieces - 1)
    body_idx = seg_index - 1
    if body_idx < len(script.body):
        return script.body[body_idx].image_index % n_images
    return seg_index % n_images


async def _run(cmd: list[str]) -> tuple[int, str, str]:
    """Run an ffmpeg/ffprobe command without blocking the event loop.

    We deliberately use a sync ``subprocess.run`` inside ``asyncio.to_thread``
    instead of ``asyncio.create_subprocess_exec``: on Windows uvicorn pins the
    asyncio loop to ``SelectorEventLoop``, which raises
    ``NotImplementedError`` for subprocess creation. The threaded sync call
    works on every platform/event loop.
    """
    log.info("Running: %s", " ".join(cmd))
    result = await asyncio.to_thread(subprocess.run, cmd, capture_output=True)
    return (
        result.returncode or 0,
        result.stdout.decode("utf-8", "ignore"),
        result.stderr.decode("utf-8", "ignore"),
    )


def _ffprobe_duration_sync(path: Path) -> float:
    import subprocess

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


def _pick_bgm(template: Template) -> Path | None:
    base = Path(__file__).parent / "static" / "bgm"
    if not base.exists():
        return None
    pool = sorted(base.glob(f"{template.bgm_tag}_*.mp3")) + sorted(base.glob(f"{template.bgm_tag}_*.m4a"))
    if not pool:
        pool = sorted(base.glob("*.mp3")) + sorted(base.glob("*.m4a"))
    if not pool:
        return None
    return random.choice(pool)


async def render_video(
    product: Product,
    script: Script,
    template: Template,
    tts: TTSResult,
    out_dir: Path,
    use_bgm: bool = True,
    bgm_volume: float = 0.12,
) -> RenderResult:
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()

    # 1. Images.
    raw_imgs = await _download_images(product, work / "imgs_raw")
    images = _normalize_all(raw_imgs, work / "imgs")

    # 2. Subtitles.
    subs = build_ass_subtitle(tts.cues, template, work / "subs.ass")

    # 3. Plan per-segment durations.
    total_audio = tts.duration_sec
    durations = _segment_durations(script, total_audio)
    seg_image_idx = [_image_for_segment(script, i, len(images)) for i in range(len(durations))]

    # 4. Build per-segment clips with Ken Burns zoom, then concat-demuxer them.
    fps = settings.fps
    clips: list[Path] = []
    for i, (dur, img_idx) in enumerate(zip(durations, seg_image_idx, strict=False)):
        img = images[img_idx % len(images)]
        clip = work / f"clip_{i:02d}.mp4"
        frames = max(1, int(dur * fps))
        # Alternate zoom-in and zoom-out for visual rhythm.
        zoom_expr = (
            "min(zoom+0.0010,1.25)"
            if i % 2 == 0
            else "if(eq(on,1),1.25,max(zoom-0.0010,1.00))"
        )
        vf = (
            f"zoompan=z='{zoom_expr}':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={CANVAS_W}x{CANVAS_H}:fps={fps}"
        )
        cmd = [
            ffmpeg(),
            "-y",
            "-loop",
            "1",
            "-i",
            str(img),
            "-t",
            f"{dur:.3f}",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-r",
            str(fps),
            str(clip),
        ]
        rc, _out, err = await _run(cmd)
        if rc != 0:
            raise RuntimeError(f"ffmpeg clip {i} failed: {err[-400:]}")
        clips.append(clip)

    # 5. Concat all clips. Paths inside the concat file are interpreted
    # relative to the concat file's directory by ffmpeg, so we use absolute
    # paths to avoid surprises when the server is launched from any cwd.
    concat_list = work / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{c.resolve().as_posix()}'" for c in clips), encoding="utf-8"
    )
    silent_video = work / "silent.mp4"
    rc, _, err = await _run(
        [
            ffmpeg(),
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c",
            "copy",
            str(silent_video),
        ]
    )
    if rc != 0:
        raise RuntimeError(f"ffmpeg concat failed: {err[-400:]}")

    # 6. Burn subtitle + mux audio.
    bgm = _pick_bgm(template) if use_bgm else None
    final = out_dir / "video.mp4"
    audio = tts.audio_path

    # ffmpeg's subtitle filter parses '\' as an escape character, so a raw
    # Windows path like ``storage\jobid\work\subs.ass`` gets its slashes
    # eaten and ffmpeg looks for ``storagejobidworksubs.ass`` instead.
    # The reliable cross-platform recipe is:
    #   1. Convert to an absolute POSIX-style path ("forward slashes").
    #   2. Escape ``:`` (e.g. drive-letter colon ``C:``) and ``'``.
    sub_path = subs.resolve().as_posix().replace(":", r"\:").replace("'", r"\'")
    vf = f"subtitles='{sub_path}'"

    if bgm:
        # Mix voice + bgm.
        cmd = [
            ffmpeg(),
            "-y",
            "-i",
            str(silent_video),
            "-i",
            str(audio),
            "-stream_loop",
            "-1",
            "-i",
            str(bgm),
            "-filter_complex",
            f"[1:a]volume=1.4[v];[2:a]volume={bgm_volume}[b];[v][b]amix=inputs=2:duration=first:dropout_transition=0[a];[0:v]{vf}[vout]",
            "-map",
            "[vout]",
            "-map",
            "[a]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(final),
        ]
    else:
        cmd = [
            ffmpeg(),
            "-y",
            "-i",
            str(silent_video),
            "-i",
            str(audio),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            str(final),
        ]
    rc, _, err = await _run(cmd)
    if rc != 0:
        raise RuntimeError(f"ffmpeg final failed: {err[-400:]}")

    duration = _ffprobe_duration_sync(final)
    return RenderResult(video_path=final, audio_path=audio, subtitle_path=subs, duration_sec=duration)


def cleanup_work_dirs(out_dir: Path) -> None:
    work = out_dir / "work"
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)


__all__ = [
    "RenderResult",
    "build_ass_subtitle",
    "cleanup_work_dirs",
    "render_video",
]


# Make linter happy about unused import on some Python versions.
_ = os
