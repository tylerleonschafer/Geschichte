"""MediaBox GUI (tkinter, in Python enthalten). Optional Drag & Drop mit tkinterdnd2."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import core
from .core import MediaBoxError, Options

try:  # optional: pip install tkinterdnd2
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
    _DND = True
except Exception:
    _DND = False

SETTINGS = Path.home() / ".mediabox.json"

BG, PANEL, FG, MUTED, ACCENT, OK, ERR = ("#1e1f24", "#26282e", "#e6e6e6", "#8b8f98",
                                         "#4f8cff", "#3ecf8e", "#ff6b6b")
MONO = ("Consolas", 10) if os.name == "nt" else ("Menlo", 11) if sys.platform == "darwin" else ("DejaVu Sans Mono", 10)


def _open_path(p: str) -> None:
    try:
        if os.name == "nt":
            os.startfile(p)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
    except OSError:
        pass


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.files: list[Path] = []
        self.q: queue.Queue = queue.Queue()
        self.cancel_flag = threading.Event()
        self.running = False

        root.title("MediaBox – Medien-Konverter für Entwickler")
        root.geometry("1100x720")
        root.minsize(900, 600)
        root.configure(bg=BG)
        self._style()
        self._build()
        self._load_settings()
        self._refresh_formats()
        root.after(100, self._poll)
        root.after(200, self._check_ffmpeg)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ UI
    def _style(self):
        s = ttk.Style(self.root)
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor="#3a3d45",
                    lightcolor=PANEL, darkcolor=PANEL, troughcolor=PANEL, insertcolor=FG)
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Panel.TLabel", background=PANEL)
        s.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        s.configure("H.TLabel", background=BG, foreground=FG, font=("TkDefaultFont", 13, "bold"))
        s.configure("TLabelframe", background=PANEL, bordercolor="#3a3d45")
        s.configure("TLabelframe.Label", background=PANEL, foreground=MUTED)
        s.configure("TCheckbutton", background=PANEL, foreground=FG)
        s.map("TCheckbutton", background=[("active", PANEL)])
        s.configure("TButton", background="#33363e", foreground=FG, padding=(10, 5), borderwidth=0)
        s.map("TButton", background=[("active", "#3d4049"), ("disabled", "#2a2c32")],
              foreground=[("disabled", MUTED)])
        s.configure("Accent.TButton", background=ACCENT, foreground="white", font=("TkDefaultFont", 10, "bold"))
        s.map("Accent.TButton", background=[("active", "#6a9fff"), ("disabled", "#2a2c32")])
        s.configure("TNotebook", background=BG, borderwidth=0)
        s.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(14, 6))
        s.map("TNotebook.Tab", background=[("selected", "#33363e")], foreground=[("selected", FG)])
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=24,
                    borderwidth=0)
        s.configure("Treeview.Heading", background="#33363e", foreground=MUTED, relief="flat")
        s.map("Treeview", background=[("selected", "#34507f")])
        s.configure("TEntry", fieldbackground="#1a1b20", foreground=FG)
        s.configure("TCombobox", fieldbackground="#1a1b20", foreground=FG, arrowcolor=FG)
        s.map("TCombobox", fieldbackground=[("readonly", "#1a1b20")], foreground=[("readonly", FG)])
        s.configure("Horizontal.TProgressbar", background=ACCENT)
        s.configure("TSpinbox", fieldbackground="#1a1b20", foreground=FG, arrowcolor=FG)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)

    def _build(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=10, pady=10)
        self.nb = nb
        conv = ttk.Frame(nb)
        tools = ttk.Frame(nb)
        nb.add(conv, text="  Konvertieren  ")
        nb.add(tools, text="  Werkzeuge  ")
        self._build_convert(conv)
        self._build_tools(tools)

    def _build_convert(self, parent):
        parent.columnconfigure(0, weight=3)
        parent.columnconfigure(1, weight=2)
        parent.rowconfigure(0, weight=1)

        # ---- links: Dateiliste
        left = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)
        bar = ttk.Frame(left, style="Panel.TFrame")
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Button(bar, text="+ Dateien", command=self.add_files).pack(side="left")
        ttk.Button(bar, text="+ Ordner", command=self.add_folder).pack(side="left", padx=4)
        ttk.Button(bar, text="Entfernen", command=self.remove_selected).pack(side="left")
        ttk.Button(bar, text="Leeren", command=self.clear_files).pack(side="left", padx=4)
        hint = "Dateien hierher ziehen" if _DND else "Drag & Drop: pip install tkinterdnd2"
        ttk.Label(bar, text=hint, style="Muted.TLabel").pack(side="right")

        cols = ("typ", "groesse", "status")
        tv = ttk.Treeview(left, columns=cols, show="tree headings", selectmode="extended")
        tv.heading("#0", text="Datei")
        tv.heading("typ", text="Typ")
        tv.heading("groesse", text="Größe")
        tv.heading("status", text="Status")
        tv.column("#0", width=320)
        tv.column("typ", width=60, anchor="center")
        tv.column("groesse", width=80, anchor="e")
        tv.column("status", width=170)
        tv.tag_configure("ok", foreground=OK)
        tv.tag_configure("err", foreground=ERR)
        tv.grid(row=1, column=0, sticky="nsew")
        sb = ttk.Scrollbar(left, orient="vertical", command=tv.yview)
        sb.grid(row=1, column=1, sticky="ns")
        tv.configure(yscrollcommand=sb.set)
        tv.bind("<<TreeviewSelect>>", lambda e: self.update_command_preview())
        tv.bind("<Double-1>", self._on_double)
        tv.bind("<Delete>", lambda e: self.remove_selected())
        self.tv = tv
        if _DND:
            tv.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
            tv.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]

        # Befehlsvorschau
        cmdf = ttk.LabelFrame(left, text=" FFmpeg-Befehl (ausgewählte Datei) ", padding=6)
        cmdf.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        cmdf.columnconfigure(0, weight=1)
        self.cmd_text = tk.Text(cmdf, height=4, wrap="word", bg="#15161a", fg="#c9d1d9",
                                insertbackground=FG, relief="flat", font=MONO)
        self.cmd_text.grid(row=0, column=0, sticky="ew")
        ttk.Button(cmdf, text="Kopieren", command=self.copy_command).grid(row=0, column=1, sticky="n", padx=(6, 0))

        # ---- rechts: Einstellungen
        right = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)
        r = 0

        def row(label, widget):
            nonlocal r
            ttk.Label(right, text=label, style="Panel.TLabel").grid(row=r, column=0, sticky="w", pady=3, padx=(0, 8))
            widget.grid(row=r, column=1, sticky="ew", pady=3)
            r += 1

        self.v_preset = tk.StringVar(value="(keins)")
        cb = ttk.Combobox(right, textvariable=self.v_preset, state="readonly",
                          values=["(keins)"] + list(core.PRESETS))
        cb.bind("<<ComboboxSelected>>", lambda e: self.apply_preset())
        row("Preset", cb)
        self.preset_desc = ttk.Label(right, text="", style="Muted.TLabel", wraplength=330)
        self.preset_desc.grid(row=r, column=0, columnspan=2, sticky="w")
        r += 1

        self.v_format = tk.StringVar(value="mp4")
        self.cb_format = ttk.Combobox(right, textvariable=self.v_format, state="readonly")
        self.cb_format.bind("<<ComboboxSelected>>", lambda e: self._on_change())
        row("Zielformat", self.cb_format)

        self.v_width, self.v_height = tk.StringVar(), tk.StringVar()
        wh = ttk.Frame(right, style="Panel.TFrame")
        ttk.Entry(wh, textvariable=self.v_width, width=7).pack(side="left")
        ttk.Label(wh, text=" × ", style="Panel.TLabel").pack(side="left")
        ttk.Entry(wh, textvariable=self.v_height, width=7).pack(side="left")
        ttk.Label(wh, text="  px (leer = original)", style="Muted.TLabel").pack(side="left")
        row("Größe", wh)

        self.v_quality = tk.IntVar(value=75)
        qf = ttk.Frame(right, style="Panel.TFrame")
        self.q_label = ttk.Label(qf, text="75", width=4, style="Panel.TLabel")
        sc = ttk.Scale(qf, from_=0, to=100, variable=self.v_quality,
                       command=lambda v: (self.q_label.configure(text=str(int(float(v)))), self._on_change()))
        sc.pack(side="left", fill="x", expand=True)
        self.q_label.pack(side="left", padx=(6, 0))
        row("Qualität", qf)

        self.v_fps = tk.StringVar()
        row("FPS", ttk.Entry(right, textvariable=self.v_fps))
        self.v_start, self.v_end = tk.StringVar(), tk.StringVar()
        se = ttk.Frame(right, style="Panel.TFrame")
        ttk.Entry(se, textvariable=self.v_start, width=10).pack(side="left")
        ttk.Label(se, text=" bis ", style="Panel.TLabel").pack(side="left")
        ttk.Entry(se, textvariable=self.v_end, width=10).pack(side="left")
        ttk.Label(se, text="  (s / hh:mm:ss)", style="Muted.TLabel").pack(side="left")
        row("Schnitt", se)
        self.v_frame = tk.StringVar()
        row("Frame bei", ttk.Entry(right, textvariable=self.v_frame))

        self.v_bitrate = tk.StringVar()
        row("Audio-Bitrate", ttk.Combobox(right, textvariable=self.v_bitrate,
                                          values=["", "64k", "96k", "128k", "160k", "192k", "256k", "320k"]))
        self.v_channels = tk.StringVar(value="original")
        row("Kanäle", ttk.Combobox(right, textvariable=self.v_channels, state="readonly",
                                   values=["original", "mono", "stereo"]))
        self.v_speed = tk.StringVar(value="medium")
        row("Encoder-Tempo", ttk.Combobox(right, textvariable=self.v_speed, state="readonly",
                                          values=["ultrafast", "fast", "medium", "slow", "veryslow"]))
        self.v_mute = tk.BooleanVar()
        ttk.Checkbutton(right, text="Ton entfernen", variable=self.v_mute,
                        command=self._on_change).grid(row=r, column=1, sticky="w")
        r += 1
        self.v_extra = tk.StringVar()
        row("Extra-Args", ttk.Entry(right, textvariable=self.v_extra))

        self.v_outdir = tk.StringVar()
        of = ttk.Frame(right, style="Panel.TFrame")
        of.columnconfigure(0, weight=1)
        ttk.Entry(of, textvariable=self.v_outdir).grid(row=0, column=0, sticky="ew")
        ttk.Button(of, text="…", width=3, command=self.pick_outdir).grid(row=0, column=1, padx=(4, 0))
        row("Ausgabe", of)
        ttk.Label(right, text="leer = neben der Quelldatei", style="Muted.TLabel").grid(row=r, column=1, sticky="w")
        r += 1
        self.v_parallel = tk.IntVar(value=max(1, min(4, (os.cpu_count() or 2) // 2)))
        row("Parallel", ttk.Spinbox(right, from_=1, to=16, textvariable=self.v_parallel, width=5))

        for v in (self.v_width, self.v_height, self.v_fps, self.v_start, self.v_end, self.v_frame,
                  self.v_bitrate, self.v_channels, self.v_speed, self.v_extra, self.v_outdir):
            v.trace_add("write", lambda *_: self._on_change())

        right.rowconfigure(r, weight=1)
        r += 1
        jf = ttk.Frame(right, style="Panel.TFrame")
        jf.grid(row=r, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(jf, text="Als JSON kopieren", command=self.copy_json).pack(side="left")
        ttk.Button(jf, text="Script exportieren", command=self.export_script).pack(side="left", padx=4)
        r += 1

        # ---- unten: Start/Fortschritt
        bottom = ttk.Frame(parent)
        bottom.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        bottom.columnconfigure(1, weight=1)
        self.btn_start = ttk.Button(bottom, text="▶  Konvertieren", style="Accent.TButton", command=self.start)
        self.btn_start.grid(row=0, column=0)
        self.pb = ttk.Progressbar(bottom, mode="determinate", maximum=100)
        self.pb.grid(row=0, column=1, sticky="ew", padx=8)
        self.btn_cancel = ttk.Button(bottom, text="Abbrechen", command=self.cancel, state="disabled")
        self.btn_cancel.grid(row=0, column=2)
        self.status = ttk.Label(bottom, text="Bereit.")
        self.status.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

    def _build_tools(self, parent):
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)
        bar = ttk.Frame(parent, style="Panel.TFrame", padding=10)
        bar.grid(row=0, column=0, sticky="ew")
        tools = [
            ("Datei-Info (ffprobe)", self.tool_info),
            ("Data-URI / Base64", self.tool_datauri),
            ("Favicon-Set", self.tool_favicon),
            ("Video-Sprite", self.tool_sprite),
            ("System-Check", self.tool_doctor),
        ]
        for i, (t, fn) in enumerate(tools):
            ttk.Button(bar, text=t, command=fn).pack(side="left", padx=(0 if i == 0 else 4, 0))
        self.v_snip = tk.StringVar(value="data-uri")
        ttk.Combobox(bar, textvariable=self.v_snip, state="readonly", width=10,
                     values=["data-uri", "base64", "html", "css", "markdown", "json"]).pack(side="right")
        ttk.Label(bar, text="Data-URI als: ", style="Muted.TLabel").pack(side="right")

        outf = ttk.Frame(parent, style="Panel.TFrame", padding=(10, 0, 10, 10))
        outf.grid(row=1, column=0, sticky="nsew")
        outf.rowconfigure(0, weight=1)
        outf.columnconfigure(0, weight=1)
        self.tool_out = tk.Text(outf, wrap="word", bg="#15161a", fg="#c9d1d9", relief="flat",
                                font=MONO, insertbackground=FG)
        self.tool_out.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(outf, command=self.tool_out.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tool_out.configure(yscrollcommand=sb.set)
        b = ttk.Frame(outf, style="Panel.TFrame")
        b.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(b, text="Ausgabe kopieren", command=lambda: self._clip(self.tool_out.get("1.0", "end").strip())).pack(side="left")
        ttk.Button(b, text="Speichern unter…", command=self.save_tool_output).pack(side="left", padx=4)
        self._tool_write("Wähle oben ein Werkzeug. Ergebnisse erscheinen hier und können kopiert werden.\n")

    # ------------------------------------------------------------- Dateien
    def add_paths(self, paths):
        new = core.collect_inputs([str(p) for p in paths], recursive=True)
        known = {str(f.resolve()) for f in self.files}
        for f in new:
            if str(f.resolve()) in known or not f.is_file():
                continue
            self.files.append(f)
            known.add(str(f.resolve()))
            kind = core.kind_of(f)
            self.tv.insert("", "end", iid=str(f), text=f.name,
                           values=(core.KIND_LABEL[kind], core.human_size(f.stat().st_size), "wartet"))
        self._refresh_formats()
        if self.files and not self.tv.selection():
            self.tv.selection_set(str(self.files[0]))
        self.status.configure(text=f"{len(self.files)} Datei(en) in der Liste.")

    def add_files(self):
        ps = filedialog.askopenfilenames(title="Dateien wählen", filetypes=[
            ("Medien", " ".join(f"*.{e}" for e in sorted(core._VIDEO_IN | core._AUDIO_IN | core._IMAGE_IN | {"gif"}))),
            ("Alle Dateien", "*.*")])
        if ps:
            self.add_paths(ps)

    def add_folder(self):
        d = filedialog.askdirectory(title="Ordner wählen")
        if d:
            self.add_paths([d])

    def remove_selected(self):
        for iid in self.tv.selection():
            self.tv.delete(iid)
            self.files = [f for f in self.files if str(f) != iid]
        self._refresh_formats()

    def clear_files(self):
        self.tv.delete(*self.tv.get_children())
        self.files.clear()
        self._refresh_formats()

    def _on_drop(self, event):
        self.add_paths(self.root.tk.splitlist(event.data))

    def _on_double(self, event):
        iid = self.tv.identify_row(event.y)
        if iid:
            _open_path(str(Path(iid).parent))

    # ------------------------------------------------------------ Optionen
    def _refresh_formats(self):
        kinds = {core.kind_of(f) for f in self.files} or {"video", "audio", "image"}
        allowed = None
        for k in kinds:
            s = core.targets_for(k)
            allowed = [x for x in (allowed or s) if x in s]
        if len(kinds) == 3 and not self.files:
            allowed = core.VIDEO_FORMATS + core.AUDIO_FORMATS + core.IMAGE_FORMATS
        allowed = allowed or []
        self.cb_format["values"] = allowed
        if self.v_format.get() not in allowed and allowed:
            self.v_format.set(allowed[0])
        if not allowed and self.files:
            self.status.configure(text="Gemischte Auswahl ohne gemeinsames Zielformat (z.B. Audio + Bild).")
        self.update_command_preview()

    def apply_preset(self):
        name = self.v_preset.get()
        if name not in core.PRESETS:
            self.preset_desc.configure(text="")
            return
        p = core.PRESETS[name]
        self.preset_desc.configure(text=p["desc"])
        o = Options.from_dict(p["options"])
        self._set_options(o)
        if p["format"] in self.cb_format["values"]:
            self.v_format.set(p["format"])
        else:
            self.status.configure(text=f"Preset-Format {p['format']} passt nicht zu den gewählten Dateien.")
        self.update_command_preview()

    def _set_options(self, o: Options):
        self.v_width.set(o.width or "")
        self.v_height.set(o.height or "")
        self.v_quality.set(o.quality)
        self.q_label.configure(text=str(o.quality))
        self.v_fps.set(o.fps or "")
        self.v_start.set(o.start or "")
        self.v_end.set(o.end or "")
        self.v_frame.set(o.frame_time or "")
        self.v_bitrate.set(o.audio_bitrate or "")
        self.v_channels.set({1: "mono", 2: "stereo"}.get(o.channels or 0, "original"))
        self.v_speed.set(o.speed)
        self.v_mute.set(o.mute)
        self.v_extra.set(" ".join(o.extra_args))

    def get_options(self) -> Options:
        def num(v, t=int):
            s = v.get().strip() if isinstance(v.get(), str) else str(v.get())
            if not s:
                return None
            try:
                return t(s)
            except ValueError:
                raise MediaBoxError(f"Ungültige Zahl: {s}")
        return Options(
            width=num(self.v_width), height=num(self.v_height),
            quality=int(self.v_quality.get()), fps=num(self.v_fps, float),
            start=self.v_start.get().strip() or None, end=self.v_end.get().strip() or None,
            frame_time=self.v_frame.get().strip() or None,
            audio_bitrate=self.v_bitrate.get().strip() or None,
            channels={"mono": 1, "stereo": 2}.get(self.v_channels.get()),
            speed=self.v_speed.get(), mute=self.v_mute.get(),
            extra_args=self.v_extra.get().split())

    def _on_change(self):
        self.update_command_preview()

    def _dst_for(self, f: Path) -> Path:
        return core.output_path(f, self.v_format.get(), self.v_outdir.get().strip() or None)

    def update_command_preview(self):
        if not hasattr(self, "cmd_text"):
            return
        sel = self.tv.selection()
        f = Path(sel[0]) if sel else (self.files[0] if self.files else None)
        text = "Füge Dateien hinzu, um den FFmpeg-Befehl zu sehen."
        if f:
            try:
                text = core.format_command(core.build_command(f, self._dst_for(f), self.v_format.get(),
                                                              self.get_options()))
            except MediaBoxError as e:
                text = f"# {e}"
        self.cmd_text.delete("1.0", "end")
        self.cmd_text.insert("1.0", text)

    def pick_outdir(self):
        d = filedialog.askdirectory(title="Ausgabeordner")
        if d:
            self.v_outdir.set(d)

    def _clip(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status.configure(text="In Zwischenablage kopiert.")

    def copy_command(self):
        self._clip(self.cmd_text.get("1.0", "end").strip())

    def copy_json(self):
        try:
            d = {"format": self.v_format.get(), **self.get_options().to_dict()}
        except MediaBoxError as e:
            messagebox.showerror("MediaBox", str(e))
            return
        d = {k: v for k, v in d.items() if v not in (None, [], "")}
        self._clip(json.dumps(d, indent=2))

    def export_script(self):
        if not self.files:
            messagebox.showinfo("MediaBox", "Keine Dateien in der Liste.")
            return
        win = os.name == "nt"
        path = filedialog.asksaveasfilename(
            defaultextension=".bat" if win else ".sh",
            filetypes=[("Batch", "*.bat"), ("Shell", "*.sh"), ("Alle", "*.*")],
            initialfile="convert.bat" if win else "convert.sh")
        if not path:
            return
        bat = path.lower().endswith((".bat", ".cmd"))
        lines = ["@echo off"] if bat else ["#!/usr/bin/env bash", "set -e"]
        o = self.get_options()
        for f in self.files:
            try:
                cmd = core.build_command(f, self._dst_for(f), self.v_format.get(), o)
                cmd[0] = "ffmpeg"
                lines.append(subprocess.list2cmdline(cmd) if bat else __import__("shlex").join(cmd))
            except MediaBoxError as e:
                lines.append(("REM " if bat else "# ") + f"{f.name}: {e}")
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        if not bat:
            os.chmod(path, 0o755)
        self.status.configure(text=f"Script gespeichert: {path}")

    # ------------------------------------------------------------ Ausführen
    def start(self):
        if self.running:
            return
        if not self.files:
            messagebox.showinfo("MediaBox", "Bitte zuerst Dateien hinzufügen.")
            return
        try:
            opts = self.get_options()
            core.ffmpeg_path()
        except MediaBoxError as e:
            messagebox.showerror("MediaBox", str(e))
            return
        fmt = self.v_format.get()
        jobs = [(f, self._dst_for(f)) for f in self.files]
        self.running = True
        self.cancel_flag.clear()
        self.btn_start.configure(state="disabled")
        self.btn_cancel.configure(state="normal")
        self.pb["value"] = 0
        for f, _ in jobs:
            self.tv.set(str(f), "status", "wartet")
            self.tv.item(str(f), tags=())
        self._save_settings()
        threading.Thread(target=self._worker, args=(jobs, fmt, opts, int(self.v_parallel.get() or 1)),
                         daemon=True).start()

    def _worker(self, jobs, fmt, opts, parallel):
        from concurrent.futures import ThreadPoolExecutor
        n = len(jobs)
        prog = {str(f): 0.0 for f, _ in jobs}
        lock = threading.Lock()

        def one(job):
            f, dst = job
            if self.cancel_flag.is_set():
                return core.Result(str(f), str(dst), False, "", "Abgebrochen.")
            self.q.put(("status", str(f), "läuft…", ""))

            def on_p(p):
                with lock:
                    prog[str(f)] = p
                    total = sum(prog.values()) / n
                self.q.put(("progress", total * 100))
                self.q.put(("status", str(f), f"{p * 100:.0f} %", ""))
            r = core.convert(f, dst, fmt, opts, on_progress=on_p, cancel=self.cancel_flag.is_set)
            with lock:
                prog[str(f)] = 1.0
                total = sum(prog.values()) / n
            self.q.put(("progress", total * 100))
            if r.ok:
                diff = (r.dst_bytes / r.src_bytes - 1) * 100 if r.src_bytes else 0
                self.q.put(("status", str(f), f"✓ {core.human_size(r.dst_bytes)} ({diff:+.0f}%)", "ok"))
            else:
                self.q.put(("status", str(f), "✗ " + r.error.splitlines()[-1][:80] if r.error else "✗", "err"))
                self.q.put(("log", f"{f.name}:\n{r.error}\n$ {r.command}\n"))
            return r

        with ThreadPoolExecutor(max_workers=max(1, parallel)) as ex:
            results = list(ex.map(one, jobs))
        self.q.put(("done", results))

    def cancel(self):
        self.cancel_flag.set()
        self.status.configure(text="Breche ab…")

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    self.pb["value"] = msg[1]
                elif kind == "status":
                    _, iid, text, tag = msg
                    if self.tv.exists(iid):
                        self.tv.set(iid, "status", text)
                        self.tv.item(iid, tags=(tag,) if tag else ())
                elif kind == "log":
                    self._tool_write(msg[1])
                elif kind == "done":
                    res = msg[1]
                    ok = sum(r.ok for r in res)
                    self.running = False
                    self.btn_start.configure(state="normal")
                    self.btn_cancel.configure(state="disabled")
                    self.pb["value"] = 100
                    txt = f"Fertig: {ok}/{len(res)} erfolgreich."
                    if ok < len(res):
                        txt += "  Fehlerdetails im Tab 'Werkzeuge'."
                    self.status.configure(text=txt)
                elif kind == "tool":
                    self._tool_write(msg[1], clear=True)
        except queue.Empty:
            pass
        self.root.after(80, self._poll)

    # ------------------------------------------------------------ Werkzeuge
    def _tool_write(self, text, clear=False):
        if clear:
            self.tool_out.delete("1.0", "end")
        self.tool_out.insert("end", text)
        self.tool_out.see("end")

    def _pick_one(self, title, types=None):
        sel = self.tv.selection()
        initial = sel[0] if sel else None
        p = filedialog.askopenfilename(title=title, filetypes=types or [("Alle", "*.*")],
                                       initialdir=str(Path(initial).parent) if initial else None)
        return Path(p) if p else None

    def _bg(self, fn):
        """Werkzeug im Hintergrund ausführen, Ergebnis in Ausgabe schreiben."""
        self.nb.select(1)
        self._tool_write("Arbeite…\n", clear=True)

        def run():
            try:
                out = fn()
            except (MediaBoxError, OSError) as e:
                out = f"Fehler: {e}"
            self.q.put(("tool", out))
        threading.Thread(target=run, daemon=True).start()

    def tool_info(self):
        p = self._pick_one("Datei analysieren")
        if p:
            self._bg(lambda: core.summarize(info := core.probe(p)) + "\n\n--- JSON ---\n"
                     + json.dumps(info, indent=2, ensure_ascii=False))

    def tool_datauri(self):
        p = self._pick_one("Datei für Data-URI")
        if not p:
            return
        if p.stat().st_size > 5 * 1024 * 1024 and not messagebox.askyesno(
                "MediaBox", "Die Datei ist größer als 5 MB. Trotzdem einbetten?"):
            return
        key = self.v_snip.get()
        self._bg(lambda: core.snippets(p).get(key) or f"'{key}' ist für diesen Dateityp nicht verfügbar.")

    def tool_favicon(self):
        p = self._pick_one("Logo/Bild für Favicons (am besten quadratisch, ≥512px)")
        if not p:
            return
        d = filedialog.askdirectory(title="Zielordner für Favicons")
        if not d:
            return
        self._bg(lambda: "Erzeugt:\n" + "\n".join(map(str, core.make_favicons(p, d)))
                 + "\n\nIn <head> einfügen:\n" + core.FAVICON_HTML)

    def tool_sprite(self):
        p = self._pick_one("Video für Vorschau-Sprite")
        if not p:
            return
        out = p.with_name(p.stem + "_sprite.jpg")
        self._bg(lambda: f"Sprite gespeichert: {core.make_sprite(p, out)}\n(5×5 Kacheln, je 160px breit)")

    def tool_doctor(self):
        def run():
            env = core.check_environment()
            lines = [f"Python:  {env['python']}", f"ffmpeg:  {env['ffmpeg'] or 'FEHLT'}",
                     f"ffprobe: {env['ffprobe'] or 'fehlt'}", env["version"], "", "Encoder:"]
            lines += [f"  [{'x' if ok else ' '}] {e}" for e, ok in env["encoders"].items()]
            lines.append(f"\nDrag & Drop: {'aktiv' if _DND else 'aus (pip install tkinterdnd2)'}")
            if not env["ffmpeg"]:
                lines += ["", core.INSTALL_HINT]
            return "\n".join(lines)
        self._bg(run)

    def save_tool_output(self):
        p = filedialog.asksaveasfilename(defaultextension=".txt")
        if p:
            Path(p).write_text(self.tool_out.get("1.0", "end"), encoding="utf-8")

    # ------------------------------------------------------------ Diverses
    def _check_ffmpeg(self):
        if not core.find_binary("ffmpeg"):
            messagebox.showwarning("MediaBox", core.INSTALL_HINT)

    def _load_settings(self):
        try:
            d = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._set_options(Options.from_dict(d.get("options", {})))
        self.v_format.set(d.get("format", "mp4"))
        self.v_outdir.set(d.get("outdir", ""))

    def _save_settings(self):
        try:
            SETTINGS.write_text(json.dumps({"format": self.v_format.get(), "outdir": self.v_outdir.get(),
                                            "options": self.get_options().to_dict()}, indent=2),
                                encoding="utf-8")
        except (OSError, MediaBoxError):
            pass

    def _on_close(self):
        if self.running and not messagebox.askyesno("MediaBox", "Konvertierung läuft. Wirklich beenden?"):
            return
        self.cancel_flag.set()
        self._save_settings()
        self.root.destroy()


def run_gui(files: list[str] | None = None) -> int:
    root = TkinterDnD.Tk() if _DND else tk.Tk()
    app = App(root)
    if files:
        app.add_paths(files)
    root.mainloop()
    return 0
