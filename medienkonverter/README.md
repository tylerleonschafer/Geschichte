# MediaBox – Medien-Konverter-Toolbox für Entwickler

Konvertiert **Video**, **Audio** und **Bilder** lokal auf deinem PC, mit grafischer Oberfläche
und einer skriptfähigen Kommandozeile. Unter der Haube arbeitet FFmpeg. MediaBox zeigt dir
jeden FFmpeg-Befehl an, damit du ihn kopieren und in eigenen Skripten, CI-Pipelines oder
Build-Tools weiterverwenden kannst.

| Quelle | Mögliche Ziele |
|---|---|
| Video (mp4, mov, mkv, webm, avi, wmv, flv, ts, …) | **Video:** mp4, webm, mkv, mov, avi, gif · **Audio:** Tonspur · **Bild:** Einzelbild oder alle Frames |
| Audio (mp3, wav, flac, ogg, opus, m4a, aac, wma, aiff, …) | mp3, wav, flac, ogg, opus, m4a, aac |
| Bild (png, jpg, webp, avif, bmp, tiff, ico, tga, …) | png, jpg, webp, avif, bmp, tiff, ico, gif |

## Installation

1. **Python 3.9+** installieren: <https://python.org>. Unter Windows beim Setup „Add to PATH“ anhaken.
2. **FFmpeg** installieren:
   - Windows: `winget install Gyan.FFmpeg`, danach das Terminal neu öffnen
   - macOS: `brew install ffmpeg`
   - Linux: `sudo apt install ffmpeg`
   - Alternativ `ffmpeg.exe` und `ffprobe.exe` in den Ordner `mediabox/bin/` legen.
3. Optional: `pip install tkinterdnd2` aktiviert Drag & Drop in der Oberfläche.

Prüfen, ob alles da ist:

```
python -m mediabox doctor
```

## Starten

- **Windows:** Doppelklick auf `MediaBox.bat`
- **macOS/Linux:** `./mediabox.sh`
- Oder im Ordner `medienkonverter`: `python -m mediabox`
- Als Befehl installieren: `pip install .` (in diesem Ordner). Danach stehen `mediabox` (CLI) und `mediabox-gui` überall zur Verfügung.

## Oberfläche

**Tab „Konvertieren“**
- Dateien oder ganze Ordner hinzufügen (mit `tkinterdnd2` auch per Drag & Drop)
- Presets wählen oder alles selbst einstellen: Größe, Qualität, FPS, Schnitt (Start/Ende),
  Einzelbild-Zeitpunkt, Audio-Bitrate, Mono/Stereo, Encoder-Tempo, Ton entfernen, eigene FFmpeg-Argumente
- **Live-Vorschau des FFmpeg-Befehls** für die ausgewählte Datei, mit Kopier-Button
- **Als JSON kopieren:** speichert die aktuellen Einstellungen als Config für `--config`
- **Script exportieren:** schreibt alle Befehle der Liste als `.bat` oder `.sh`
- Mehrere Dateien parallel umwandeln, mit Fortschrittsbalken und Abbrechen-Button
- Doppelklick auf eine Datei öffnet ihren Ordner

**Tab „Werkzeuge“**
- **Datei-Info:** Kurzfassung plus komplettes ffprobe-JSON
- **Data-URI / Base64:** als Data-URI, Base64, `<img>`/`<audio>`/`<video>`, CSS, Markdown oder JSON
- **Favicon-Set:** `favicon.ico` (16/32/48), Apple-Touch-Icon, Android-Icons, `site.webmanifest` und HTML-Snippet
- **Video-Sprite:** Vorschau-Kachelbild (5×5) für Video-Scrubbing
- **System-Check:** FFmpeg-Pfad, Version und verfügbare Encoder

## Kommandozeile

```bash
mediabox convert video.mov -f mp4
mediabox convert *.png -f webp -q 80 -o out/
mediabox convert clip.mp4 -f gif --width 480 --fps 12 --start 2 --end 6
mediabox convert interview.mp4 -f mp3 --bitrate 128k
mediabox convert film.mkv -f jpg --frame-time 00:01:30          # Einzelbild
mediabox convert film.mp4 -O "frames/%04d.png" --fps 1          # 1 Frame pro Sekunde
mediabox convert assets/ -r --preset web-image -j 4             # ganzer Ordner, 4 parallel
mediabox convert a.mp4 -f webm --dry-run                        # nur Befehl ausgeben
mediabox convert a.mp4 -f mp4 --ffmpeg-args "-tune film"        # eigene FFmpeg-Argumente
mediabox convert a.mp4 --config web.json --json                 # Config-Datei, Ergebnis als JSON

mediabox info video.mp4 [--json]
mediabox datauri logo.svg --as css
mediabox favicon logo.png -o public/
mediabox sprite video.mp4 -o preview.jpg --cols 6 --rows 6
mediabox formats | presets | doctor
```

Statt `mediabox` geht ohne Installation immer auch `python -m mediabox`.

**Exit-Codes:** `0` = alles ok, `1` = mindestens eine Datei fehlgeschlagen, `2` = Benutzungsfehler.
Damit lässt sich MediaBox in Skripten und CI einsetzen.

### Presets

| Name | Ziel | Zweck |
|---|---|---|
| `web-video` | mp4 | H.264, max. 1280 px, Faststart |
| `web-video-small` | webm | VP9, 854 px, sehr klein |
| `gif-preview` | gif | 480 px, 12 fps, optimierte Palette |
| `extract-audio` | mp3 | Tonspur, 192 kbit/s |
| `podcast` | mp3 | Mono, 96 kbit/s, 44,1 kHz |
| `lossless-audio` | flac | verlustfrei |
| `web-image` | webp | max. 1920 px, Qualität 80 |
| `thumbnail` | jpg | 320 px |
| `png-icon-512` | png | 512 × 512 |

### Qualität (0–100)

Ein einheitlicher Regler, den MediaBox je Codec umrechnet: x264-CRF 35…17, VP9-CRF 50…20,
JPEG `-q:v` 31…2, WebP-Qualität direkt (100 = verlustfrei), AVIF-CRF 50…15.
Bilder und Videos werden nie hochskaliert, wenn nur die Breite angegeben ist.

## Als Python-Bibliothek

```python
from mediabox import core

opts = core.Options(width=1280, quality=70)
print(core.format_command(core.build_command("in.mov", "out.mp4", opts=opts)))
result = core.convert("in.mov", "out.mp4", opts=opts, on_progress=lambda p: print(f"{p:.0%}"))
print(result.ok, result.dst_bytes)
```

## Projektaufbau

```
medienkonverter/
├── MediaBox.bat        Start unter Windows
├── mediabox.sh         Start unter macOS/Linux
├── pyproject.toml      pip install .
└── mediabox/
    ├── core.py         Formate, Befehlsbau, Konvertierung, Extras (nur Standardbibliothek)
    ├── cli.py          Kommandozeile
    └── gui.py          Oberfläche (tkinter)
```

Einstellungen der Oberfläche werden in `~/.mediabox.json` gespeichert.
