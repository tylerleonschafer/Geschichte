"""MediaBox Kommandozeile – skriptfähig, mit --json und --dry-run."""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from . import core
from .core import MediaBoxError, Options

EPILOG = """Beispiele:
  mediabox convert video.mov -f mp4
  mediabox convert *.png -f webp -q 80 -o out/
  mediabox convert clip.mp4 -f gif --width 480 --fps 12 --start 2 --end 6
  mediabox convert interview.mp4 -f mp3 --bitrate 128k
  mediabox convert film.mkv -f jpg --frame-time 00:01:30     (Einzelbild)
  mediabox convert film.mp4 -f png -O "frames/%%04d.png"      (alle Frames)
  mediabox convert ordner/ -r --preset web-image -j 4
  mediabox convert a.mp4 -f webm --dry-run                    (nur Befehl zeigen)
  mediabox info video.mp4 --json
  mediabox datauri logo.png --as css
  mediabox favicon logo.png -o public/
  mediabox sprite video.mp4 -o preview.jpg --cols 6 --rows 6
  mediabox formats | presets | doctor
"""


def _opts_from_args(a: argparse.Namespace) -> tuple[str | None, Options]:
    fmt = a.format
    base: dict = {}
    if a.preset:
        if a.preset not in core.PRESETS:
            raise MediaBoxError(f"Unbekanntes Preset '{a.preset}'. Siehe: mediabox presets")
        p = core.PRESETS[a.preset]
        fmt = fmt or p["format"]
        base.update(p["options"])
    if a.config:
        cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
        fmt = fmt or cfg.pop("format", None)
        base.update(cfg)
    for key in ("width", "height", "quality", "fps", "start", "end", "sample_rate",
                "channels", "frame_time", "speed"):
        val = getattr(a, key)
        if val is not None:
            base[key] = val
    if a.bitrate:
        base["audio_bitrate"] = a.bitrate
    if a.mute:
        base["mute"] = True
    if a.no_overwrite:
        base["overwrite"] = False
    if a.ffmpeg_args:
        base["extra_args"] = a.ffmpeg_args.split()
    return fmt, Options.from_dict(base)


def cmd_convert(a: argparse.Namespace) -> int:
    fmt, opts = _opts_from_args(a)
    files = core.collect_inputs(a.inputs, a.recursive)
    if not files:
        raise MediaBoxError("Keine Eingabedateien gefunden.")
    if a.output_file and len(files) > 1:
        raise MediaBoxError("-O/--output-file geht nur mit genau einer Eingabe. Nutze -o für Ordner.")
    if not fmt and not a.output_file:
        raise MediaBoxError("Zielformat fehlt: -f FORMAT, --preset oder -O ziel.ext")

    jobs = []
    for f in files:
        if a.output_file:
            dst = Path(a.output_file)
            ffmt = fmt or dst.suffix.lstrip(".")
        else:
            ffmt = fmt
            dst = core.output_path(f, ffmt, a.output_dir, a.suffix or "")
        jobs.append((f, dst, ffmt))

    if a.dry_run:
        for f, dst, ffmt in jobs:
            try:
                cmd = core.format_command(core.build_command(f, dst, ffmt, opts))
            except MediaBoxError as e:
                cmd = f"# FEHLER {f}: {e}"
            print(cmd)
        return 0

    results: list[core.Result] = []

    def run(job):
        f, dst, ffmt = job
        return core.convert(f, dst, ffmt, opts)

    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as ex:
        futs = {ex.submit(run, j): j for j in jobs}
        for i, fut in enumerate(as_completed(futs), 1):
            r = fut.result()
            results.append(r)
            if not a.json:
                tag = "OK " if r.ok else "ERR"
                line = f"[{i}/{len(jobs)}] {tag} {r.src} -> {r.dst}"
                if r.ok and r.src_bytes:
                    pct = (r.dst_bytes / r.src_bytes - 1) * 100
                    line += f"  ({core.human_size(r.src_bytes)} -> {core.human_size(r.dst_bytes)}, {pct:+.0f}%)"
                print(line, file=sys.stdout)
                if not r.ok:
                    print("      " + r.error.replace("\n", "\n      "), file=sys.stderr)
                if a.verbose:
                    print("      $ " + r.command)
    if a.json:
        print(json.dumps([r.to_dict() for r in results], indent=2, ensure_ascii=False))
    return 0 if all(r.ok for r in results) else 1


def cmd_info(a):
    for f in a.inputs:
        info = core.probe(f)
        if a.json:
            print(json.dumps(info, indent=2, ensure_ascii=False))
        else:
            print(core.summarize(info))
            print()
    return 0


def cmd_datauri(a):
    sn = core.snippets(a.input)
    key = a.as_ or "data-uri"
    if key not in sn:
        raise MediaBoxError(f"Für diese Datei verfügbar: {', '.join(sn)}")
    print(sn[key])
    return 0


def cmd_favicon(a):
    for p in core.make_favicons(a.input, a.output_dir or "favicon"):
        print(p)
    print("\n" + core.FAVICON_HTML)
    return 0


def cmd_sprite(a):
    out = a.output or str(Path(a.input).with_name(Path(a.input).stem + "_sprite.jpg"))
    print(core.make_sprite(a.input, out, a.cols, a.rows, a.width))
    return 0


def cmd_formats(a):
    for k, fmts in core.ALL_OUTPUT_FORMATS.items():
        print(f"{core.KIND_LABEL[k]:6} -> {', '.join(fmts)}")
    print("\nVideo kann zu Video, Audio (Tonspur) oder Bild (Einzelbild/Frames) werden.")
    print("Audio -> Audio. Bild -> Bild oder GIF.")
    return 0


def cmd_presets(a):
    w = max(map(len, core.PRESETS))
    for name, p in core.PRESETS.items():
        print(f"{name:<{w}}  {p['format']:<5} {p['desc']}")
    return 0


def cmd_doctor(a):
    env = core.check_environment()
    if a.json:
        print(json.dumps(env, indent=2))
        return 0 if env["ffmpeg"] else 1
    print(f"Python:  {env['python']}")
    print(f"ffmpeg:  {env['ffmpeg'] or 'FEHLT'}")
    print(f"ffprobe: {env['ffprobe'] or 'fehlt (Info eingeschränkt)'}")
    if env["version"]:
        print(f"Version: {env['version']}")
    for e, ok in env["encoders"].items():
        print(f"  [{'x' if ok else ' '}] {e}")
    if not env["ffmpeg"]:
        print("\n" + core.INSTALL_HINT)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mediabox", description="MediaBox – Medien-Konverter-Toolbox",
                                epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")

    c = sub.add_parser("convert", aliases=["c"], help="Dateien konvertieren",
                       formatter_class=argparse.RawDescriptionHelpFormatter, epilog=EPILOG)
    c.add_argument("inputs", nargs="+", help="Dateien, Ordner oder Glob-Muster")
    c.add_argument("-f", "--format", help="Zielformat (mp4, webp, mp3, ...)")
    c.add_argument("-o", "--output-dir", help="Ausgabeordner (Standard: neben der Quelle)")
    c.add_argument("-O", "--output-file", help="Exakte Zieldatei (nur bei einer Eingabe)")
    c.add_argument("-p", "--preset", help="Preset-Name (siehe 'presets')")
    c.add_argument("--config", help="JSON-Datei mit Optionen")
    c.add_argument("-r", "--recursive", action="store_true", help="Ordner rekursiv")
    c.add_argument("-j", "--jobs", type=int, default=1, help="Parallele Jobs")
    c.add_argument("-W", "--width", type=int)
    c.add_argument("-H", "--height", type=int)
    c.add_argument("-q", "--quality", type=int, help="0-100 (Standard 75)")
    c.add_argument("--fps", type=float)
    c.add_argument("--start", help="Startzeit, z.B. 5 oder 00:01:05")
    c.add_argument("--end", help="Endzeit")
    c.add_argument("--frame-time", help="Zeitpunkt für Einzelbild aus Video")
    c.add_argument("--bitrate", help="Audio-Bitrate, z.B. 192k")
    c.add_argument("--sample-rate", type=int)
    c.add_argument("--channels", type=int, choices=[1, 2])
    c.add_argument("--mute", action="store_true", help="Ton entfernen")
    c.add_argument("--speed", choices=["ultrafast", "fast", "medium", "slow", "veryslow"])
    c.add_argument("--suffix", help="Anhang an Dateinamen, z.B. _web")
    c.add_argument("--ffmpeg-args", help="Zusätzliche FFmpeg-Argumente (in Anführungszeichen)")
    c.add_argument("--no-overwrite", action="store_true")
    c.add_argument("-n", "--dry-run", action="store_true", help="Nur FFmpeg-Befehle ausgeben")
    c.add_argument("--json", action="store_true", help="Ergebnis als JSON")
    c.add_argument("-v", "--verbose", action="store_true", help="Befehle mit ausgeben")
    c.set_defaults(func=cmd_convert)

    i = sub.add_parser("info", help="Mediendatei analysieren (ffprobe)")
    i.add_argument("inputs", nargs="+")
    i.add_argument("--json", action="store_true")
    i.set_defaults(func=cmd_info)

    d = sub.add_parser("datauri", help="Datei als Base64/Data-URI/HTML/CSS ausgeben")
    d.add_argument("input")
    d.add_argument("--as", dest="as_",
                   choices=["data-uri", "base64", "html", "css", "markdown", "json"])
    d.set_defaults(func=cmd_datauri)

    fv = sub.add_parser("favicon", help="Favicon-Set (ICO + PNGs + Manifest) erzeugen")
    fv.add_argument("input")
    fv.add_argument("-o", "--output-dir")
    fv.set_defaults(func=cmd_favicon)

    sp = sub.add_parser("sprite", help="Vorschau-Kachelbild aus Video")
    sp.add_argument("input")
    sp.add_argument("-o", "--output")
    sp.add_argument("--cols", type=int, default=5)
    sp.add_argument("--rows", type=int, default=5)
    sp.add_argument("--width", type=int, default=160, help="Breite je Kachel")
    sp.set_defaults(func=cmd_sprite)

    sub.add_parser("formats", help="Unterstützte Formate").set_defaults(func=cmd_formats)
    sub.add_parser("presets", help="Presets anzeigen").set_defaults(func=cmd_presets)
    dr = sub.add_parser("doctor", help="FFmpeg & Encoder prüfen")
    dr.add_argument("--json", action="store_true")
    dr.set_defaults(func=cmd_doctor)
    sub.add_parser("gui", help="Grafische Oberfläche starten").set_defaults(func=None)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    a = parser.parse_args(argv)
    if not a.cmd or a.cmd == "gui":
        from .gui import run_gui
        return run_gui()
    try:
        return a.func(a)
    except MediaBoxError as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
