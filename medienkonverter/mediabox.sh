#!/usr/bin/env bash
# MediaBox starten: ohne Argumente GUI, sonst CLI (z.B. ./mediabox.sh convert a.mov -f mp4)
cd "$(dirname "$0")" && exec python3 -m mediabox "$@"
