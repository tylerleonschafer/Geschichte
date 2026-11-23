"""MediaBox Kern: Formaterkennung, FFmpeg-Befehlsbau, Konvertierung, Extras.

Alle Konvertierungen laufen über FFmpeg. Das Modul hat keine Abhängigkeiten
außer der Python-Standardbibliothek und einer installierten FFmpeg-Binary.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable, Iterable

# --------------------------------------------------------------------------- #
# Formate
# --------------------------------------------------------------------------- #

VIDEO_FORMATS = ["mp4", "webm", "mkv", "mov", "avi", "gif"]
AUDIO_FORMATS = ["mp3", "wav", "flac", "ogg", "opus", "m4a", "aac"]
IMAGE_FORMATS = ["png", "jpg", "webp", "avif", "bmp", "tiff", "ico"]

# Eingabe-Endungen zur schnellen Erkennung (sonst ffprobe)
_VIDEO_IN = {"mp4", "m4v", "webm", "mkv", "mov", "avi", "wmv", "flv", "mpg", "mpeg",
             "ts", "m2ts", "3gp", "ogv"}
_AUDIO_IN = {"mp3", "wav", "flac", "ogg", "oga", "opus", "m4a", "aac", "wma", "aiff",
             "aif", "alac", "amr"}
_IMAGE_IN = {"png", "jpg", "jpeg", "webp", "avif", "bmp", "tif", "tiff", "ico", "tga",
             "ppm", "pgm", "jfif"}

ALL_OUTPUT_FORMATS = {"video": VIDEO_FORMATS, "audio": AUDIO_FORMATS, "image": IMAGE_FORMATS}

KIND_LABEL = {"video": "Video", "audio": "Audio", "image": "Bild"}


class MediaBoxError(Exception):
    """Fehler mit verständlicher Meldung für Benutzer."""


# --------------------------------------------------------------------------- #
# FFmpeg finden
# --------------------------------------------------------------------------- #

def _exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def find_binary(name: str) -> str | None:
    """Sucht ffmpeg/ffprobe: Umgebungsvariable, ./bin neben dem Programm, PATH."""
    env = os.environ.get(f"MEDIABOX_{name.upper()}")
    if env and Path(env).is_file():
        return env
    here = Path(__file__).resolve().parent
    for cand in (here / "bin" / _exe(name), here.parent / "bin" / _exe(name)):
        if cand.is_file():
            return str(cand)
    found = shutil.which(name)
    if found:
        return found
    if name == "ffmpeg":  # optionaler Fallback: pip install imageio-ffmpeg
        try:
            import imageio_ffmpeg  # type: ignore
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
    return None


INSTALL_HINT = (
    "FFmpeg wurde nicht gefunden.\n"
    "  Windows:  winget install Gyan.FFmpeg   (danach Terminal neu öffnen)\n"
    "  macOS:    brew install ffmpeg\n"
    "  Linux:    sudo apt install ffmpeg\n"
    "Alternativ ffmpeg(.exe)/ffprobe(.exe) in den Ordner 'mediabox/bin' legen\n"
    "oder MEDIABOX_FFMPEG / MEDIABOX_FFPROBE setzen."
)


def ffmpeg_path() -> str:
    p = find_binary("ffmpeg")
    if not p:
        raise MediaBoxError(INSTALL_HINT)
    return p


_ENCODER_CACHE: set[str] | None = None


def available_encoders() -> set[str]:
    global _ENCODER_CACHE
    if _ENCODER_CACHE is None:
        try:
            out = subprocess.run([ffmpeg_path(), "-hide_banner", "-encoders"],
                                 capture_output=True, text=True, **_no_window()).stdout
            _ENCODER_CACHE = {m.group(1) for m in re.finditer(r"^\s[VAS][\w.]{5}\s+(\S+)", out, re.M)}
        except (OSError, MediaBoxError):
            _ENCODER_CACHE = set()
    return _ENCODER_CACHE


def _no_window() -> dict:
    """Unter Windows kein Konsolenfenster für Unterprozesse öffnen (GUI)."""
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


# --------------------------------------------------------------------------- #
# Analyse
# --------------------------------------------------------------------------- #

def probe(path: str | Path) -> dict:
    """ffprobe-JSON (format + streams). Fällt auf ffmpeg -i zurück, wenn ffprobe fehlt."""
    path = str(path)
    if not Path(path).is_file():
        raise MediaBoxError(f"Datei nicht gefunden: {path}")
    fp = find_binary("ffprobe")
    if fp:
        res = subprocess.run(
            [fp, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", **_no_window())
        if res.returncode != 0:
            raise MediaBoxError(f"ffprobe konnte die Datei nicht lesen:\n{res.stderr.strip()}")
        return json.loads(res.stdout or "{}")
    # Minimal-Fallback über ffmpeg -i
    res = subprocess.run([ffmpeg_path(), "-hide_banner", "-i", path],
                         capture_output=True, text=True, encoding="utf-8", errors="replace",
                         **_no_window())
    info: dict = {"format": {"filename": path}, "streams": []}
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", res.stderr)
    if m:
        h, mi, s = m.groups()
        info["format"]["duration"] = str(int(h) * 3600 + int(mi) * 60 + float(s))
    for sm in re.finditer(r"Stream #\S+: (Video|Audio): (\w+)", res.stderr):
        info["streams"].append({"codec_type": sm.group(1).lower(), "codec_name": sm.group(2)})
    return info


def duration_of(path: str | Path) -> float | None:
    try:
        d = probe(path).get("format", {}).get("duration")
        return float(d) if d not in (None, "N/A") else None
    except (MediaBoxError, ValueError, json.JSONDecodeError):
        return None


def kind_of(path: str | Path) -> str:
    """'video', 'audio' oder 'image'."""
    ext = Path(path).suffix.lower().lstrip(".")
    if ext in _VIDEO_IN:
        return "video"
    if ext in _AUDIO_IN:
        return "audio"
    if ext in _IMAGE_IN:
        return "image"
    if ext == "gif":  # animiert = Video, sonst Bild
        try:
            st = probe(path).get("streams", [])
            frames = int(next((s.get("nb_frames", "1") for s in st if s.get("codec_type") == "video"), "1") or 1)
            return "video" if frames > 1 else "image"
        except (MediaBoxError, ValueError):
            return "image"
    try:
        streams = probe(path).get("streams", [])
    except MediaBoxError:
        return "video"
    types = {s.get("codec_type") for s in streams}
    if "video" in types:
        return "video"
    if "audio" in types:
        return "audio"
    return "video"


def kind_of_format(fmt: str) -> str:
    for k, fmts in ALL_OUTPUT_FORMATS.items():
        if fmt in fmts:
            return k
    raise MediaBoxError(f"Unbekanntes Zielformat: {fmt}")


def targets_for(kind: str) -> list[str]:
    """Erlaubte Zielformate je Quellart."""
    if kind == "video":
        return VIDEO_FORMATS + AUDIO_FORMATS + IMAGE_FORMATS  # Bild = Einzelbild
    if kind == "audio":
        return AUDIO_FORMATS
    return IMAGE_FORMATS + ["gif"]


# --------------------------------------------------------------------------- #
# Optionen & Presets
# --------------------------------------------------------------------------- #

@dataclass
class Options:
    width: int | None = None          # Zielbreite (px), Höhe proportional wenn leer
    height: int | None = None
    quality: int = 75                 # 0..100, wird pro Codec umgerechnet
    fps: float | None = None
    start: str | None = None          # Trim-Start "00:00:05" oder "5.2"
    end: str | None = None            # Trim-Ende
    mute: bool = False                # Tonspur entfernen
    audio_bitrate: str | None = None  # z.B. "192k"
    sample_rate: int | None = None
    channels: int | None = None       # 1 = mono, 2 = stereo
    frame_time: str | None = None     # Zeitpunkt für Einzelbild aus Video
    speed: str = "medium"             # x264-Preset: ultrafast..veryslow
    overwrite: bool = True
    extra_args: list[str] = field(default_factory=list)  # freie FFmpeg-Argumente

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Options":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


PRESETS: dict[str, dict] = {
    "web-video":   {"format": "mp4",  "desc": "MP4/H.264, max. 1280px, Faststart – fürs Web",
                    "options": {"width": 1280, "quality": 70, "audio_bitrate": "128k"}},
    "web-video-small": {"format": "webm", "desc": "WebM/VP9, 854px, sehr klein",
                    "options": {"width": 854, "quality": 55, "audio_bitrate": "96k"}},
    "gif-preview": {"format": "gif",  "desc": "Animiertes GIF, 480px, 12 fps (README/Docs)",
                    "options": {"width": 480, "fps": 12}},
    "extract-audio": {"format": "mp3", "desc": "Tonspur als MP3 192k",
                    "options": {"audio_bitrate": "192k"}},
    "podcast":     {"format": "mp3",  "desc": "Sprache: Mono, 96k, 44.1 kHz",
                    "options": {"audio_bitrate": "96k", "channels": 1, "sample_rate": 44100}},
    "lossless-audio": {"format": "flac", "desc": "Verlustfrei als FLAC", "options": {}},
    "web-image":   {"format": "webp", "desc": "WebP, max. 1920px, Qualität 80",
                    "options": {"width": 1920, "quality": 80}},
    "thumbnail":   {"format": "jpg",  "desc": "JPG-Vorschaubild 320px",
                    "options": {"width": 320, "quality": 80}},
    "png-icon-512": {"format": "png", "desc": "PNG 512x512 (App-Icon)",
                    "options": {"width": 512, "height": 512}},
}


# --------------------------------------------------------------------------- #
# Befehlsbau
# --------------------------------------------------------------------------- #

def _scale_filter(o: Options, flags: str = "lanczos", even: bool = False) -> str | None:
    if not o.width and not o.height:
        return None
    w = o.width or -1
    h = o.height or -1
    if even:  # H.264 & Co. verlangen gerade Maße
        w = -2 if w == -1 else w
        h = -2 if h == -1 else h
    if o.width and not o.height:
        # nicht hochskalieren; bei Video gerade Breite erzwingen
        w_expr = f"trunc(min({o.width},iw)/2)*2" if even else f"min({o.width},iw)"
        return f"scale='{w_expr}':{h}:flags={flags}"
    return f"scale={w}:{h}:flags={flags}"


def _lerp(q: int, lo: float, hi: float) -> int:
    q = max(0, min(100, q))
    return round(lo + (hi - lo) * q / 100)


def _audio_args(fmt: str, o: Options) -> list[str]:
    a: list[str] = []
    br = o.audio_bitrate
    if fmt == "mp3":
        a += ["-c:a", "libmp3lame", "-b:a", br or "192k"]
    elif fmt == "wav":
        a += ["-c:a", "pcm_s16le"]
    elif fmt == "flac":
        a += ["-c:a", "flac"]
    elif fmt == "ogg":
        a += ["-c:a", "libvorbis"] + (["-b:a", br] if br else ["-q:a", str(_lerp(o.quality, 0, 10))])
    elif fmt == "opus":
        a += ["-c:a", "libopus", "-b:a", br or "128k"]
    elif fmt in ("m4a", "aac"):
        a += ["-c:a", "aac", "-b:a", br or "192k"]
    if o.sample_rate:
        a += ["-ar", str(o.sample_rate)]
    if o.channels:
        a += ["-ac", str(o.channels)]
    return a


def build_command(src: str | Path, dst: str | Path, fmt: str | None = None,
                  opts: Options | None = None, progress: bool = False) -> list[str]:
    """Erzeugt die komplette FFmpeg-Kommandozeile als Liste."""
    o = opts or Options()
    src, dst = str(src), str(dst)
    fmt = (fmt or Path(dst).suffix.lstrip(".")).lower()
    if fmt == "jpeg":
        fmt = "jpg"
    src_kind = kind_of(src)
    dst_kind = kind_of_format(fmt)
    if fmt not in targets_for(src_kind):
        raise MediaBoxError(
            f"{KIND_LABEL[src_kind]} → {fmt.upper()} wird nicht unterstützt "
            f"(z.B. Audio kann nicht zu Bild/Video werden).")

    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error"]
    cmd += ["-y"] if o.overwrite else ["-n"]
    if progress:
        cmd += ["-progress", "pipe:1", "-nostats"]

    # Trim / Frame-Zeitpunkt vor -i => schnelles Seeken
    seek = o.frame_time if (src_kind == "video" and dst_kind == "image") else o.start
    if seek and src_kind != "image":
        cmd += ["-ss", str(seek)]
    cmd += ["-i", src]
    if o.end and src_kind != "image" and dst_kind != "image":
        if o.start:
            dur = _to_seconds(o.end) - _to_seconds(o.start)
            if dur <= 0:
                raise MediaBoxError("Ende muss nach dem Start liegen.")
            cmd += ["-t", f"{dur:.3f}"]
        else:
            cmd += ["-to", str(o.end)]

    vf: list[str] = []

    # ---------------- Audio-Ziel ----------------
    if dst_kind == "audio":
        cmd += ["-vn", "-map", "0:a:0?"] + _audio_args(fmt, o)

    # ---------------- Bild-Ziel -----------------
    elif dst_kind == "image":
        if "%" in Path(dst).name and o.fps:  # Bildsequenz mit Frame-Rate
            vf.append(f"fps={o.fps:g}")
        sf = _scale_filter(o)
        if fmt == "ico":
            # ICO erlaubt maximal 256x256 (Mehrfach-Größen: Werkzeug 'Favicon')
            w, h = min(o.width or 256, 256), min(o.height or 256, 256)
            sf = (f"scale='min({w},iw)':'min({h},ih)':force_original_aspect_ratio=decrease"
                  ":flags=lanczos")
        if sf:
            vf.append(sf)
        if fmt == "jpg":
            vf.append("format=yuvj444p" if o.quality >= 90 else "format=yuvj420p")
            cmd += ["-c:v", "mjpeg", "-q:v", str(_lerp(o.quality, 31, 2))]
        elif fmt == "webp":
            cmd += ["-c:v", "libwebp", "-quality", str(o.quality)]
            if o.quality >= 100:
                cmd += ["-lossless", "1"]
        elif fmt == "avif":
            enc = "libaom-av1" if "libaom-av1" in available_encoders() else "libsvtav1"
            cmd += ["-c:v", enc, "-crf", str(_lerp(o.quality, 50, 15)), "-still-picture", "1"]
            if enc == "libaom-av1":
                cmd += ["-cpu-used", "6"]
            vf.append("format=yuv420p")
        elif fmt == "png":
            cmd += ["-c:v", "png", "-compression_level", "9" if o.speed in ("slow", "veryslow") else "6"]
        elif fmt == "tiff":
            cmd += ["-c:v", "tiff", "-compression_algo", "deflate"]
        elif fmt == "bmp":
            cmd += ["-c:v", "bmp"]
            vf.append("format=bgr24")
        elif fmt == "ico":
            cmd += ["-c:v", "png"]  # PNG-in-ICO: Transparenz & kleine Dateien
            vf.append("format=rgba")
        if "%" not in Path(dst).name:
            cmd += ["-frames:v", "1", "-update", "1"]
        cmd += ["-an"]

    # ---------------- GIF ----------------
    elif fmt == "gif":
        sf = _scale_filter(o) or "scale='min(480,iw)':-1:flags=lanczos"
        if src_kind == "image":  # Standbild -> GIF
            graph = f"{sf},split[a][b];[a]palettegen[p];[b][p]paletteuse"
            cmd += ["-filter_complex", graph, "-frames:v", "1"]
        else:
            fps = f"{o.fps or 12:g}"
            graph = (f"fps={fps},{sf},split[a][b];"
                     f"[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5")
            cmd += ["-filter_complex", graph, "-loop", "0"]
        cmd += ["-an"]

    # ---------------- Video-Ziel ----------------
    else:
        sf = _scale_filter(o, even=True)
        if sf:
            vf.append(sf)
        if o.fps:
            vf.append(f"fps={o.fps:g}")
        if fmt == "webm":
            cmd += ["-c:v", "libvpx-vp9", "-crf", str(_lerp(o.quality, 50, 20)), "-b:v", "0",
                    "-row-mt", "1", "-deadline", "good",
                    "-cpu-used", {"ultrafast": "8", "fast": "5", "medium": "3"}.get(o.speed, "2")]
            acodec = ["-c:a", "libopus", "-b:a", o.audio_bitrate or "128k"]
        elif fmt == "avi":
            cmd += ["-c:v", "mpeg4", "-q:v", str(_lerp(o.quality, 20, 2))]
            acodec = ["-c:a", "libmp3lame", "-b:a", o.audio_bitrate or "192k"]
        else:  # mp4, mkv, mov
            cmd += ["-c:v", "libx264", "-preset", o.speed, "-crf", str(_lerp(o.quality, 35, 17))]
            vf.append("format=yuv420p")
            acodec = ["-c:a", "aac", "-b:a", o.audio_bitrate or "160k"]
            if fmt in ("mp4", "mov"):
                cmd += ["-movflags", "+faststart"]
        if o.mute:
            cmd += ["-an"]
        else:
            cmd += acodec
            if o.sample_rate:
                cmd += ["-ar", str(o.sample_rate)]
            if o.channels:
                cmd += ["-ac", str(o.channels)]

    if vf:
        cmd += ["-vf", ",".join(vf)]
    cmd += list(o.extra_args)
    cmd += [dst]
    return cmd


def _to_seconds(t: str | float) -> float:
    if isinstance(t, (int, float)):
        return float(t)
    parts = [float(p) for p in str(t).strip().split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def format_command(cmd: list[str]) -> str:
    """Kommandozeile zum Kopieren (Shell-Quoting passend zum OS)."""
    if os.name == "nt":
        return subprocess.list2cmdline(cmd)
    return shlex.join(cmd)


# --------------------------------------------------------------------------- #
# Ausführung
# --------------------------------------------------------------------------- #

def output_path(src: str | Path, fmt: str, out_dir: str | Path | None = None,
                suffix: str = "") -> Path:
    src = Path(src)
    d = Path(out_dir) if out_dir else src.parent
    dst = d / f"{src.stem}{suffix}.{fmt}"
    if dst.resolve() == src.resolve():
        dst = d / f"{src.stem}_konvertiert.{fmt}"
    return dst


@dataclass
class Result:
    src: str
    dst: str
    ok: bool
    command: str
    error: str = ""
    src_bytes: int = 0
    dst_bytes: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def convert(src: str | Path, dst: str | Path, fmt: str | None = None,
            opts: Options | None = None,
            on_progress: Callable[[float], None] | None = None,
            cancel: Callable[[], bool] | None = None) -> Result:
    """Konvertiert eine Datei. on_progress erhält Werte 0.0..1.0."""
    src, dst = Path(src), Path(dst)
    o = opts or Options()
    try:
        cmd = build_command(src, dst, fmt, o, progress=on_progress is not None)
    except MediaBoxError as e:
        return Result(str(src), str(dst), False, "", str(e))
    cmd_str = format_command(cmd)
    if not o.overwrite and dst.exists():
        return Result(str(src), str(dst), False, cmd_str, "Ziel existiert bereits (überspringe).")
    dst.parent.mkdir(parents=True, exist_ok=True)

    total = None
    if on_progress:
        total = duration_of(src)
        if total and o.start:
            total -= _to_seconds(o.start)
        if total and o.end:
            total = min(total, _to_seconds(o.end) - (_to_seconds(o.start) if o.start else 0))

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                            errors="replace", **_no_window())
    # stderr in eigenem Thread lesen, damit die Pipe nicht vollläuft
    import threading
    err_chunks: list[str] = []
    t = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True)
    t.start()
    cancelled = False
    assert proc.stdout is not None
    for line in proc.stdout:
        if cancel and cancel():
            proc.terminate()
            cancelled = True
            break
        if on_progress and total and line.startswith("out_time_us="):
            try:
                us = int(line.split("=", 1)[1])
                on_progress(max(0.0, min(1.0, us / 1e6 / total)))
            except ValueError:
                pass
    proc.wait()
    t.join(timeout=2)
    stderr = "".join(err_chunks).strip()
    if cancelled:
        try:
            dst.unlink()
        except OSError:
            pass
        return Result(str(src), str(dst), False, cmd_str, "Abgebrochen.")
    if proc.returncode != 0:
        return Result(str(src), str(dst), False, cmd_str, stderr or f"FFmpeg-Fehlercode {proc.returncode}")
    if on_progress:
        on_progress(1.0)
    if "%" in dst.name:  # Bildsequenz: Summe aller erzeugten Frames
        pat = re.compile("^" + re.sub(r"%0?\d*d", r"\\d+", re.escape(dst.name)) + "$")
        size = sum(f.stat().st_size for f in dst.parent.iterdir() if pat.match(f.name))
    else:
        size = dst.stat().st_size if dst.exists() else 0
    return Result(str(src), str(dst), True, cmd_str, "", src.stat().st_size, size)


def collect_inputs(items: Iterable[str], recursive: bool = False) -> list[Path]:
    """Dateien, Ordner und Glob-Muster zu einer Dateiliste auflösen."""
    exts = _VIDEO_IN | _AUDIO_IN | _IMAGE_IN | {"gif"}
    files: list[Path] = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            pattern = "**/*" if recursive else "*"
            files += sorted(f for f in p.glob(pattern)
                            if f.is_file() and f.suffix.lower().lstrip(".") in exts)
        elif any(ch in it for ch in "*?["):
            base = Path(it).anchor or "."
            rel = str(Path(it).relative_to(base)) if Path(it).is_absolute() else it
            files += sorted(f for f in Path(base).glob(rel) if f.is_file())
        else:
            files.append(p)
    seen, uniq = set(), []
    for f in files:
        k = str(f.resolve())
        if k not in seen:
            seen.add(k)
            uniq.append(f)
    return uniq


# --------------------------------------------------------------------------- #
# Entwickler-Extras
# --------------------------------------------------------------------------- #

def human_size(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if f < 1024 or unit == "GB":
            return f"{f:.0f} {unit}" if unit == "B" else f"{f:.1f} {unit}"
        f /= 1024
    return f"{n} B"


def summarize(info: dict) -> str:
    """Kurzbeschreibung einer ffprobe-Ausgabe."""
    fmt = info.get("format", {})
    lines = [f"Datei:    {fmt.get('filename', '?')}",
             f"Container: {fmt.get('format_long_name') or fmt.get('format_name', '?')}"]
    if fmt.get("duration") not in (None, "N/A"):
        lines.append(f"Dauer:    {float(fmt['duration']):.2f} s")
    if fmt.get("size"):
        lines.append(f"Größe:    {human_size(int(fmt['size']))}")
    if fmt.get("bit_rate"):
        lines.append(f"Bitrate:  {int(fmt['bit_rate']) // 1000} kb/s")
    for s in info.get("streams", []):
        t = s.get("codec_type", "?")
        if t == "video":
            fr = s.get("avg_frame_rate", "0/0")
            try:
                n, d = fr.split("/")
                fps = f"{float(n) / float(d):.2f} fps" if float(d) else ""
            except ValueError:
                fps = ""
            lines.append(f"  #{s.get('index')} Video: {s.get('codec_name')} "
                         f"{s.get('width')}x{s.get('height')} {s.get('pix_fmt', '')} {fps}".rstrip())
        elif t == "audio":
            lines.append(f"  #{s.get('index')} Audio: {s.get('codec_name')} "
                         f"{s.get('sample_rate', '?')} Hz, {s.get('channels', '?')} ch")
        else:
            lines.append(f"  #{s.get('index')} {t}: {s.get('codec_name')}")
    return "\n".join(lines)


def data_uri(path: str | Path) -> str:
    """Datei als data:-URI (für CSS/HTML/JSON)."""
    path = Path(path)
    mime = mimetypes.guess_type(path.name)[0] or {
        ".webp": "image/webp", ".avif": "image/avif", ".opus": "audio/ogg",
        ".ico": "image/x-icon"}.get(path.suffix.lower(), "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def snippets(path: str | Path) -> dict[str, str]:
    """Fertige Code-Schnipsel zum Einbetten."""
    uri = data_uri(path)
    k = kind_of(path)
    name = Path(path).name
    out = {"data-uri": uri, "base64": uri.split(",", 1)[1]}
    if k == "image":
        out["html"] = f'<img src="{uri}" alt="{Path(path).stem}">'
        out["css"] = f"background-image: url('{uri}');"
        out["markdown"] = f"![{Path(path).stem}]({uri})"
    elif k == "audio":
        out["html"] = f'<audio controls src="{uri}"></audio>'
    else:
        out["html"] = f'<video controls src="{uri}"></video>'
    out["json"] = json.dumps({"name": name, "data": uri})
    return out


FAVICON_PNGS = {"favicon-16x16.png": 16, "favicon-32x32.png": 32,
                "apple-touch-icon.png": 180, "android-chrome-192x192.png": 192,
                "android-chrome-512x512.png": 512}
ICO_SIZES = (16, 32, 48)


def _square_png(src: Path, size: int, dst: Path) -> None:
    vf = (f"scale={size}:{size}:force_original_aspect_ratio=decrease:flags=lanczos,"
          f"format=rgba,pad={size}:{size}:(ow-iw)/2:(oh-ih)/2:color=0x00000000")
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-vf", vf, "-frames:v", "1", "-update", "1", "-c:v", "png", str(dst)]
    res = subprocess.run(cmd, capture_output=True, text=True, **_no_window())
    if res.returncode != 0:
        raise MediaBoxError(res.stderr.strip())


def write_ico(pngs: list[tuple[int, bytes]], dst: Path) -> None:
    """Mehrgrößen-ICO aus PNG-Daten schreiben (PNG-komprimierte Einträge)."""
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries, blobs = b"", b""
    for size, data in pngs:
        s = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", s, s, 0, 0, 1, 32, len(data), offset)
        blobs += data
        offset += len(data)
    dst.write_bytes(header + entries + blobs)


def make_favicons(src: str | Path, out_dir: str | Path) -> list[Path]:
    """Komplettes Favicon-Set + site.webmanifest + HTML-Snippet."""
    src, out = Path(src), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    made: list[Path] = []
    for name, size in FAVICON_PNGS.items():
        _square_png(src, size, out / name)
        made.append(out / name)
    with tempfile.TemporaryDirectory() as td:
        pngs = []
        for s in ICO_SIZES:
            p = Path(td) / f"{s}.png"
            _square_png(src, s, p)
            pngs.append((s, p.read_bytes()))
        write_ico(pngs, out / "favicon.ico")
    made.append(out / "favicon.ico")
    manifest = {
        "name": "", "short_name": "",
        "icons": [{"src": "/android-chrome-192x192.png", "sizes": "192x192", "type": "image/png"},
                  {"src": "/android-chrome-512x512.png", "sizes": "512x512", "type": "image/png"}],
        "theme_color": "#ffffff", "background_color": "#ffffff", "display": "standalone"}
    (out / "site.webmanifest").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    made.append(out / "site.webmanifest")
    (out / "favicon-snippet.html").write_text(FAVICON_HTML, encoding="utf-8")
    made.append(out / "favicon-snippet.html")
    return made


FAVICON_HTML = """<link rel="icon" href="/favicon.ico" sizes="48x48">
<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32x32.png">
<link rel="icon" type="image/png" sizes="16x16" href="/favicon-16x16.png">
<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
"""


def make_sprite(src: str | Path, dst: str | Path, cols: int = 5, rows: int = 5,
                width: int = 160) -> Path:
    """Vorschau-Kachelbild (Contact Sheet) aus einem Video – z.B. für Video-Scrubbing."""
    dur = duration_of(src) or 0
    n = cols * rows
    every = max(dur / n, 0.04) if dur else 1
    vf = f"fps=1/{every:.4f},scale={width}:-2:flags=lanczos,tile={cols}x{rows}"
    cmd = [ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
           "-vf", vf, "-frames:v", "1", "-update", "1", str(dst)]
    res = subprocess.run(cmd, capture_output=True, text=True, **_no_window())
    if res.returncode != 0:
        raise MediaBoxError(res.stderr.strip())
    return Path(dst)


def check_environment() -> dict:
    """Systemcheck: Pfade, Version, wichtige Encoder."""
    ff = find_binary("ffmpeg")
    fp = find_binary("ffprobe")
    version = ""
    if ff:
        try:
            version = subprocess.run([ff, "-version"], capture_output=True, text=True,
                                     **_no_window()).stdout.splitlines()[0]
        except (OSError, IndexError):
            pass
    wanted = ["libx264", "libvpx-vp9", "libopus", "libvorbis", "libmp3lame", "aac", "flac",
              "libwebp", "libaom-av1", "libsvtav1", "mjpeg", "png"]
    enc = available_encoders() if ff else set()
    return {"python": sys.version.split()[0], "ffmpeg": ff, "ffprobe": fp,
            "version": version, "encoders": {e: (e in enc) for e in wanted}}
