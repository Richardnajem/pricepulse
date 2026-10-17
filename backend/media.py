"""Ad-creative media service — real image and video resizing.

Why this exists
---------------
An ad slot has a fixed geometry. A creative that arrives at the wrong aspect
ratio is either stretched (unprofessional) or cropped by the browser (which can
cut the product out of the picture). This module resizes a supplied image or
video to a slot's exact dimensions server-side, so every slot receives a
creative that actually fits it.

Engines
-------
* **Images** — Pillow (``pip install Pillow``).
* **Video** — FFmpeg/ffprobe binaries (``ffmpeg -version``); H.264 + faststart so
  the browser can start playing before the file is fully downloaded.

Both are optional at import time: the module imports cleanly without them and
raises :class:`MediaError` with an actionable message only when a resize that
needs the missing engine is actually requested. Nothing here ever fabricates a
result — a resize either produces a real file or fails loudly.

Safety
------
* Every output path is confined to the caller-supplied directory and the file
  name is sanitised, so a creative name can never escape the uploads folder.
* Input size and duration are bounded (:data:`MAX_INPUT_BYTES`,
  :data:`MAX_VIDEO_SECONDS`) so a huge upload cannot exhaust the server.
* FFmpeg is always invoked with an argument list and ``shell=False`` — a file
  name is never interpreted by a shell.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

logger = logging.getLogger("pricepulse.media")

# ── Hard limits (security: bound what an upload can cost us) ────────────────
MAX_INPUT_BYTES = 64 * 1024 * 1024      # 64 MB per uploaded creative
MAX_VIDEO_SECONDS = 60.0                # an ad creative is never a movie
IMAGE_FORMATS = {"jpeg", "png", "webp"}
VIDEO_FORMATS = {"mp4", "webm"}
FFMPEG_TIMEOUT_S = 240


class MediaError(RuntimeError):
    """Raised when a creative cannot be processed. The message is user-facing."""


# ── Slot geometry presets ──────────────────────────────────────────────────
@dataclass(frozen=True)
class AdSpec:
    """The geometry and limits of one ad placement."""

    id: str
    label: str
    width: int
    height: int
    kind: str = "image"                 # image | video
    max_bytes: int = 2 * 1024 * 1024    # served creative budget
    max_duration_s: Optional[float] = None

    @property
    def aspect(self) -> str:
        return f"{self.width}x{self.height}"

    def as_dict(self) -> dict:
        return asdict(self)


# IAB standard units first, then the slot-specific shapes PricePulse uses.
_AD_SPECS: tuple[AdSpec, ...] = (
    AdSpec("mobile-banner", "Mobile banner", 320, 50, max_bytes=150 * 1024),
    AdSpec("large-mobile-banner", "Large mobile banner", 320, 100, max_bytes=200 * 1024),
    AdSpec("leaderboard", "Leaderboard", 728, 90),
    AdSpec("billboard", "Billboard", 970, 250, max_bytes=3 * 1024 * 1024),
    AdSpec("super-leaderboard", "Super leaderboard", 970, 90, max_bytes=3 * 1024 * 1024),
    AdSpec("half-page", "Half page", 300, 600),
    AdSpec("skyscraper", "Skyscraper", 160, 600),
    AdSpec("wide-skyscraper", "Wide skyscraper", 160, 600),
    AdSpec("medium-rectangle", "Medium rectangle", 300, 250),
    AdSpec("large-rectangle", "Large rectangle", 336, 280),
    AdSpec("square", "Square", 250, 250),
    AdSpec("inline-rectangle", "Inline rectangle", 300, 250),
    AdSpec("native-thumb", "Native thumbnail", 120, 120, max_bytes=200 * 1024),
    AdSpec("social-card", "Social card", 1080, 1080, max_bytes=4 * 1024 * 1024),
    AdSpec("story", "Story / reel", 1080, 1920, max_bytes=6 * 1024 * 1024),
    AdSpec("video-16x9", "Video 16:9", 1920, 1080, kind="video",
           max_bytes=32 * 1024 * 1024, max_duration_s=30.0),
    AdSpec("video-1x1", "Video 1:1", 1080, 1080, kind="video",
           max_bytes=24 * 1024 * 1024, max_duration_s=30.0),
    AdSpec("video-9x16", "Video 9:16", 1080, 1920, kind="video",
           max_bytes=24 * 1024 * 1024, max_duration_s=30.0),
)

SPECS: dict[str, AdSpec] = {s.id: s for s in _AD_SPECS}

_SIZE_RE = re.compile(r"^(\d{1,5})\s*[x×]\s*(\d{1,5})$")


def list_specs() -> list[dict]:
    """Every preset the API advertises."""
    return [s.as_dict() for s in _AD_SPECS]


def resolve_spec(name: str) -> AdSpec:
    """Look a spec up by preset id, or accept an explicit ``WIDTHxHEIGHT``.

    Accepting a raw size lets the dev panel resize to any geometry it likes
    without the backend having to know that slot in advance.
    """
    key = (name or "").strip().lower()
    if key in SPECS:
        return SPECS[key]
    m = _SIZE_RE.match(key)
    if m:
        w, h = int(m.group(1)), int(m.group(2))
        if 16 <= w <= 4096 and 16 <= h <= 4096:
            return AdSpec(id=f"custom-{w}x{h}", label=f"Custom {w}x{h}", width=w, height=h)
        raise MediaError(f"Custom size {w}x{h} is outside the supported 16–4096 px range")
    raise MediaError(
        f"Unknown ad size '{name}'. Use a preset id ({', '.join(sorted(SPECS))}) "
        "or an explicit WIDTHxHEIGHT such as 728x90."
    )


# ── Engine discovery ───────────────────────────────────────────────────────
def image_engine() -> Optional[str]:
    """Name of the available image engine, or ``None``."""
    try:
        import PIL  # noqa: F401
    except Exception:
        return None
    return "pillow"


def ffmpeg_path() -> Optional[str]:
    """Locate the ffmpeg binary, or ``None`` when it is not installed."""
    return shutil.which("ffmpeg")


def ffprobe_path() -> Optional[str]:
    """Locate the ffprobe binary, or ``None`` when it is not installed."""
    return shutil.which("ffprobe")


def capabilities() -> dict:
    """What this deployment can actually do — surfaced by the API."""
    return {
        "image": {
            "available": image_engine() is not None,
            "engine": image_engine(),
            "formats": sorted(IMAGE_FORMATS),
        },
        "video": {
            "available": ffmpeg_path() is not None,
            "engine": "ffmpeg" if ffmpeg_path() else None,
            "formats": sorted(VIDEO_FORMATS),
            "max_duration_s": MAX_VIDEO_SECONDS,
            "max_bytes": MAX_INPUT_BYTES,
        },
        "presets": list_specs(),
    }


# ── Path safety ────────────────────────────────────────────────────────────
def safe_output_path(directory: os.PathLike | str, filename: str) -> Path:
    """A path inside ``directory`` — never outside it.

    The name is reduced to a conservative character set, so neither traversal
    (``../``) nor an absolute path can escape the uploads directory.
    """
    base = Path(directory).resolve()
    base.mkdir(parents=True, exist_ok=True)
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(filename)).strip("._") or "creative"
    if len(cleaned) > 120:
        stem, dot, ext = cleaned.rpartition(".")
        cleaned = (stem[:110] + dot + ext) if dot else cleaned[:120]
    target = (base / cleaned).resolve()
    if base not in target.parents:
        raise MediaError("Refusing to write outside the media directory")
    return target


def _check_input(src: os.PathLike | str) -> Path:
    """Validate that an input creative exists and is within our size budget."""
    path = Path(src)
    if not path.is_file():
        raise MediaError(f"Creative not found: {path.name}")
    size = path.stat().st_size
    if size == 0:
        raise MediaError("Creative file is empty")
    if size > MAX_INPUT_BYTES:
        raise MediaError(
            f"Creative is {size / 1048576:.1f} MB — the limit is "
            f"{MAX_INPUT_BYTES / 1048576:.0f} MB"
        )
    return path


# ── Probing ────────────────────────────────────────────────────────────────
def probe_image(path: os.PathLike | str) -> dict:
    """Dimensions and format of an image."""
    if image_engine() is None:
        raise MediaError("Image support needs Pillow — run: pip install Pillow")
    from PIL import Image

    src = _check_input(path)
    try:
        with Image.open(src) as im:
            fmt = (im.format or src.suffix.lstrip(".") or "unknown").lower()
            return {
                "kind": "image",
                "format": "jpeg" if fmt == "jpg" else fmt,
                "width": im.width,
                "height": im.height,
                "bytes": src.stat().st_size,
                "mode": im.mode,
            }
    except MediaError:
        raise
    except Exception as exc:  # Pillow raises a wide range of errors on bad input
        raise MediaError(f"Could not read image: {exc}") from exc


def probe_video(path: os.PathLike | str) -> dict:
    """Width, height, duration and codec of a video via ffprobe."""
    probe = ffprobe_path()
    if not probe:
        raise MediaError("Video support needs FFmpeg — install it and put 'ffmpeg' on PATH")

    src = _check_input(path)
    cmd = [
        probe, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,codec_name:format=duration,size,format_name",
        "-of", "json", str(src),
    ]
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError("ffprobe timed out reading this video") from exc
    if out.returncode != 0:
        raise MediaError(f"Could not read video: {(out.stderr or '').strip()[:200]}")

    try:
        data = json.loads(out.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("ffprobe returned malformed data for this video") from exc

    stream = (data.get("streams") or [{}])[0]
    fmt = data.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0

    return {
        "kind": "video",
        "format": (stream.get("codec_name") or "").lower(),
        "container": (fmt.get("format_name") or "").split(",")[0],
        "width": int(stream.get("width") or 0),
        "height": int(stream.get("height") or 0),
        "duration_s": round(duration, 3),
        "bytes": int(fmt.get("size") or src.stat().st_size),
    }


def probe(path: os.PathLike | str) -> dict:
    """Detect whether a creative is an image or a video, and describe it."""
    kind = detect_kind(path)
    return probe_video(path) if kind == "video" else probe_image(path)


def detect_kind(path: os.PathLike | str) -> str:
    """``'video'`` or ``'image'`` — by magic bytes first, extension second."""
    path = Path(path)
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError as exc:
        raise MediaError(f"Could not open creative: {exc}") from exc

    if head[4:8] == b"ftyp":            # ISO base media (mp4/mov)
        return "video"
    if head.startswith(b"\x1a\x45\xdf\xa3"):  # Matroska/WebM
        return "video"
    if head.startswith(b"\xff\xd8\xff"):      # JPEG
        return "image"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):  # PNG
        return "image"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "image"
    return "video" if path.suffix.lower() in {".mp4", ".webm", ".mov", ".m4v"} else "image"


# ── Resizing ───────────────────────────────────────────────────────────────
def _fit_box(src_w: int, src_h: int, spec: AdSpec, mode: str) -> tuple[int, int, int, int]:
    """Where the scaled creative lands inside the slot canvas.

    ``contain`` letterboxes (nothing is lost, background shows), ``cover`` fills
    the canvas (edges are trimmed). Both keep the aspect ratio — a creative is
    never stretched.
    """
    ratio = src_w / src_h if src_h else 1.0
    target = spec.width / spec.height if spec.height else 1.0
    if mode == "cover":
        if ratio > target:
            return 0, 0, spec.width, spec.height      # handled by crop
        return 0, 0, spec.width, spec.height
    # contain
    if ratio > target:
        new_w = spec.width
        new_h = max(1, round(spec.width / ratio))
    else:
        new_h = spec.height
        new_w = max(1, round(spec.height * ratio))
    return (spec.width - new_w) // 2, (spec.height - new_h) // 2, new_w, new_h


def resize_image(
    src: os.PathLike | str,
    spec: AdSpec | str,
    out_dir: os.PathLike | str,
    filename: Optional[str] = None,
    mode: str = "contain",
    fmt: str = "jpeg",
    quality: int = 85,
    background: str = "#0b1220",
) -> dict:
    """Scale an image to a slot's exact geometry.

    Args:
        src: the uploaded image.
        spec: an :class:`AdSpec`, a preset id, or ``WIDTHxHEIGHT``.
        out_dir: directory to write into (the file name is sanitised).
        filename: optional output name; a deterministic name is derived otherwise.
        mode: ``contain`` (letterbox, nothing cropped) or ``cover`` (fill, edges
            trimmed). Both preserve the aspect ratio.
        fmt: ``jpeg``, ``png`` or ``webp``.
        quality: encoder quality for lossy formats.
        background: colour used to fill the letterbox bars.

    Returns:
        A dict describing the written file: path, url-ready file name, width,
        height, bytes, format, and the source geometry it came from.
    """
    if image_engine() is None:
        raise MediaError("Image support needs Pillow — run: pip install Pillow")
    if mode not in {"contain", "cover"}:
        raise MediaError("mode must be 'contain' or 'cover'")
    fmt = (fmt or "jpeg").lower()
    if fmt not in IMAGE_FORMATS:
        raise MediaError(f"Unsupported output format '{fmt}' — use {sorted(IMAGE_FORMATS)}")
    if not 1 <= int(quality) <= 100:
        raise MediaError("quality must be between 1 and 100")

    from PIL import Image, ImageOps

    resolved = resolve_spec(spec) if isinstance(spec, str) else spec
    source = _check_input(src)

    try:
        with Image.open(source) as im:
            im = ImageOps.exif_transpose(im)   # honour camera rotation
            src_w, src_h = im.width, im.height
            if mode == "cover":
                canvas = ImageOps.fit(
                    im.convert("RGBA" if fmt in {"png", "webp"} else "RGB"),
                    (resolved.width, resolved.height),
                    method=Image.LANCZOS,
                    centering=(0.5, 0.5),
                )
            else:
                scaled = im.convert("RGBA" if fmt in {"png", "webp"} else "RGB")
                scaled.thumbnail((resolved.width, resolved.height), Image.LANCZOS)
                if fmt in {"png", "webp"}:
                    canvas = Image.new("RGBA", (resolved.width, resolved.height), background)
                else:
                    canvas = Image.new("RGB", (resolved.width, resolved.height), background)
                x, y, _, _ = _fit_box(src_w, src_h, resolved, mode)
                canvas.paste(scaled, (x, y), scaled if scaled.mode == "RGBA" else None)

            out_name = filename or f"creative-{resolved.width}x{resolved.height}.{_ext(fmt)}"
            dest = safe_output_path(out_dir, out_name)
            save_kwargs = {}
            if fmt == "jpeg":
                save_kwargs = {"quality": int(quality), "optimize": True, "progressive": True}
            elif fmt == "webp":
                save_kwargs = {"quality": int(quality), "method": 4}
            else:
                save_kwargs = {"optimize": True}
            canvas.save(dest, format={"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}[fmt], **save_kwargs)
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError(f"Could not resize image: {exc}") from exc

    stat = dest.stat()
    result = {
        "kind": "image",
        "ok": True,
        "path": str(dest),
        "file": dest.name,
        "width": resolved.width,
        "height": resolved.height,
        "bytes": stat.st_size,
        "format": fmt,
        "mode": mode,
        "source_width": src_w,
        "source_height": src_h,
        "spec_id": resolved.id,
    }
    logger.info(
        "Resized image %s -> %s (%s, %s, %d bytes)",
        source.name, dest.name, resolved.aspect, mode, stat.st_size,
    )
    return result


def _ext(fmt: str) -> str:
    return {"jpeg": "jpg", "png": "png", "webp": "webp"}.get(fmt, "jpg")


def resize_video(
    src: os.PathLike | str,
    spec: AdSpec | str,
    out_dir: os.PathLike | str,
    filename: Optional[str] = None,
    mode: str = "contain",
    crf: int = 23,
    mute: bool = True,
    max_seconds: Optional[float] = None,
    background: str = "black",
    preset: str = "veryfast",
) -> dict:
    """Scale and pad/crop a video to a slot's exact geometry.

    Output is H.264/yuv420p in MP4 with ``+faststart`` so browsers begin playing
    immediately. ``contain`` letterboxes the full frame; ``cover`` centre-crops
    to fill. Audio is dropped by default — ad creatives autoplay muted.
    """
    exe = ffmpeg_path()
    if not exe:
        raise MediaError("Video support needs FFmpeg — install it and put 'ffmpeg' on PATH")
    if mode not in {"contain", "cover"}:
        raise MediaError("mode must be 'contain' or 'cover'")
    if not 0 <= int(crf) <= 51:
        raise MediaError("crf must be between 0 and 51")
    if max_seconds is not None and not 0 < float(max_seconds) <= MAX_VIDEO_SECONDS:
        raise MediaError(f"max_seconds must be between 0 and {MAX_VIDEO_SECONDS:g}")

    resolved = resolve_spec(spec) if isinstance(spec, str) else spec
    source = _check_input(src)

    # Refuse a clip longer than a creative may be, rather than silently trimming
    # it into something the advertiser did not approve.
    limit = resolved.max_duration_s or MAX_VIDEO_SECONDS
    info = probe_video(source)
    if info["duration_s"] and info["duration_s"] > limit + 0.5 and max_seconds is None:
        raise MediaError(
            f"Video is {info['duration_s']:.1f}s — {resolved.id} allows at most "
            f"{limit:g}s. Trim it or pass max_seconds to clip it deliberately."
        )

    w, h = resolved.width, resolved.height
    if mode == "cover":
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},setsar=1"
        )
    else:
        vf = (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={background},setsar=1"
        )

    out_name = filename or f"creative-{w}x{h}.mp4"
    dest = safe_output_path(out_dir, out_name)
    cmd = [
        exe, "-y",
        "-i", str(source),
        "-vf", vf,
        "-c:v", "libx264", "-preset", preset, "-crf", str(int(crf)),
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    cut = max_seconds if max_seconds is not None else (limit if info["duration_s"] > limit else None)
    if cut:
        cmd += ["-t", f"{float(cut):g}"]
    if mute:
        cmd += ["-an"]
    else:
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    cmd.append(str(dest))

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=FFMPEG_TIMEOUT_S, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError("Video transcoding timed out") from exc
    if proc.returncode != 0 or not dest.exists():
        tail = (proc.stderr or "").strip().splitlines()
        detail = " / ".join(tail[-3:])[:300] if tail else "ffmpeg failed"
        raise MediaError(f"Could not resize video: {detail}")

    stat = dest.stat()
    if stat.st_size > resolved.max_bytes:
        # Keep the slot inside its byte budget rather than shipping a creative
        # that slow-loads. Re-encode harder once; if that still misses, say so.
        logger.warning(
            "Resized video %s is %.1f MB, over the %s budget — re-encoding",
            dest.name, stat.st_size / 1048576, resolved.id,
        )
        _shrink_video(exe, dest, resolved.max_bytes, cut, mute, preset)
        stat = dest.stat()
        if stat.st_size > resolved.max_bytes:
            logger.warning("Video %s still above budget after re-encode", dest.name)

    result = {
        "kind": "video",
        "ok": True,
        "path": str(dest),
        "file": dest.name,
        "width": w,
        "height": h,
        "bytes": stat.st_size,
        "format": "mp4",
        "mode": mode,
        "duration_s": round(min(cut or info["duration_s"] or 0.0, MAX_VIDEO_SECONDS), 3),
        "muted": bool(mute),
        "source_width": info["width"],
        "source_height": info["height"],
        "source_duration_s": info["duration_s"],
        "spec_id": resolved.id,
    }
    logger.info(
        "Resized video %s -> %s (%s, %s, %d bytes)",
        source.name, dest.name, resolved.aspect, mode, stat.st_size,
    )
    return result


def _shrink_video(exe: str, path: Path, budget: int, cut, mute: bool, preset: str) -> None:
    """Re-encode an oversized video to a temporary file and swap it in."""
    tmp = path.with_name(path.stem + "-shrink.mp4")
    cmd = [
        exe, "-y", "-i", str(path),
        "-c:v", "libx264", "-preset", preset, "-crf", "30",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
    ]
    if cut:
        cmd += ["-t", f"{float(cut):g}"]
    cmd += (["-an"] if mute else ["-c:a", "aac", "-b:a", "96k"])
    cmd.append(str(tmp))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=FFMPEG_TIMEOUT_S, check=False)
        if proc.returncode == 0 and tmp.exists():
            os.replace(tmp, path)
        else:
            tmp.unlink(missing_ok=True)
    except Exception as exc:
        logger.warning("Shrink pass failed for %s: %s", path.name, exc)
        tmp.unlink(missing_ok=True)


def resize(
    src: os.PathLike | str,
    spec: AdSpec | str,
    out_dir: os.PathLike | str,
    **kwargs,
) -> dict:
    """Resize whatever the file actually is — image or video."""
    if detect_kind(src) == "video":
        return resize_video(src, spec, out_dir, **kwargs)
    kwargs.pop("crf", None)
    kwargs.pop("mute", None)
    kwargs.pop("max_seconds", None)
    kwargs.pop("preset", None)
    return resize_image(src, spec, out_dir, **kwargs)


def validate_creative(src: os.PathLike | str, spec: AdSpec | str) -> dict:
    """Check a creative against a slot without modifying it.

    Returns ``{ok, kind, spec, info, problems[]}``. ``problems`` is empty when
    the creative is ready to serve in that slot; each entry explains what an
    editor has to change. Nothing is guessed — an unreadable file is a problem,
    not a pass.
    """
    resolved = resolve_spec(spec) if isinstance(spec, str) else spec
    problems: list[str] = []
    info: dict = {}

    try:
        info = probe(src)
    except MediaError as exc:
        return {
            "ok": False, "kind": "unknown", "spec": resolved.as_dict(),
            "info": {}, "problems": [str(exc)],
        }

    if resolved.kind == "video" and info["kind"] != "video":
        problems.append(f"This slot needs a video, but the file is an image")
    if resolved.kind == "image" and info["kind"] == "video":
        problems.append("This slot needs an image, but the file is a video")

    if info.get("width") and info.get("height"):
        ratio_src = info["width"] / info["height"]
        ratio_fit = resolved.width / resolved.height
        # A wildly different ratio letterboxes into a thin strip, which reads as
        # a broken ad. Warn when the mismatch costs more than a third of the slot.
        if max(ratio_src, ratio_fit) / min(ratio_src, ratio_fit) > 1.34:
            problems.append(
                f"Aspect ratio {info['width']}x{info['height']} does not match the "
                f"{resolved.aspect} slot — the creative will be letterboxed or cropped"
            )
        if info["width"] < resolved.width * 0.75:
            problems.append(
                f"Source is only {info['width']}px wide; scaling up to {resolved.width}px "
                "will look soft"
            )

    if info.get("duration_s") and resolved.max_duration_s:
        if info["duration_s"] > resolved.max_duration_s + 0.5:
            problems.append(
                f"Video runs {info['duration_s']:.1f}s; this slot allows "
                f"{resolved.max_duration_s:g}s"
            )

    if info.get("bytes") and info["bytes"] > MAX_INPUT_BYTES:
        problems.append(
            f"File is {info['bytes'] / 1048576:.1f} MB — the upload limit is "
            f"{MAX_INPUT_BYTES / 1048576:.0f} MB"
        )

    if info["kind"] == "image" and info.get("format") not in IMAGE_FORMATS | {"jpg"}:
        problems.append(f"Unsupported image format '{info.get('format')}'")

    return {
        "ok": not problems,
        "kind": info["kind"],
        "spec": resolved.as_dict(),
        "info": info,
        "problems": problems,
    }


__all__ = [
    "AdSpec", "MediaError", "MAX_INPUT_BYTES", "MAX_VIDEO_SECONDS",
    "SPECS", "capabilities", "detect_kind", "ffmpeg_path", "ffprobe_path",
    "image_engine", "list_specs", "probe", "probe_image", "probe_video",
    "resize", "resize_image", "resize_video", "resolve_spec",
    "safe_output_path", "validate_creative",
]
