#!/usr/bin/env python3
"""Neon Coast build entry point, v2 (smooth-motion settings, still no music).

Why this exists
  v1 (tools/build_theme_v1.py) sampled the WHOLE 20 s video into 24 frames and set the scene's
  per-frame wait to duration/frames = 0.83 s, i.e. a 1.2 fps slideshow.
  A PS4 animated background is a frame-flipping scene (scene/background.raf), and the console
  limits it to 6 MiB of DXT1a .dds AND 48 frames (measured on a console by the
  Imxnxl/PS4-Ultimate-Theme-Creator author). So the frame budget cannot cover 20 s smoothly:
  48 frames over 20 s would still be 2.4 fps. v2 spends the budget on a short window instead.

What v2 does (v1 does the actual packaging; this file only changes the frames and the timing)
  * decodes FRAMES + FADE frames at FPS starting at START seconds of the source video
  * the last FADE output frames are cross-dissolved into the first FADE frames so the loop seam
    is not a hard jump
  * tells v1 the scene lasts FRAMES / FPS seconds, so wait = 1 / FPS seconds per frame

Settings (all optional). The workflow passes the dispatch inputs `frames` and `size`; extra
settings ride on the size text, e.g.  size = "640x360,fps=12,fade=8,start=0,id=NEONCOASTFAST001"
  frames  number of frames in the scene          default 48 (max 48)
  size    WxH of every frame                      default 640x360 (48 x 640x360 = 5.3 MiB)
  fps     playback rate = 1 / wait                default 12
  start   first source second used                default 0
  fade    loop cross-dissolve length in frames    default 8
  id      last 16 chars of the content id         default NEONCOASTFAST001
  title   theme title shown on the PS4            default Neon Coast
"""
import dataclasses
import os
import re
import runpy
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
VIDEO = ROOT / os.environ.get("THEME_VIDEO", "Neon Coast Loop.mp4")
UTC_DIR = Path(os.environ["UTC_DIR"])

tokens = [t.strip() for t in (os.environ.get("THEME_SIZE") or "640x360").replace(";", ",").split(",") if t.strip()]
size_txt = tokens[0].lower()
opts = {}
for tok in tokens[1:]:
    key, _, val = tok.partition("=")
    opts[key.strip().lower()] = val.strip()

SIZE = tuple(int(v) for v in size_txt.split("x"))
FRAMES = int(os.environ.get("THEME_FRAMES") or 48)
FPS = float(opts.get("fps", 12))
START = float(opts.get("start", 0))
FADE = int(opts.get("fade", 8))
CID_TAIL = opts.get("id", "NEONCOASTFAST001")

if not 1 <= FRAMES <= 48:
    raise SystemExit(f"frames must be 1..48 (console limit), got {FRAMES}")
if not 1 <= FPS <= 50:
    raise SystemExit(f"fps must be 1..50, got {FPS}")
if not 0 <= FADE < FRAMES:
    raise SystemExit(f"fade must be 0..frames-1, got {FADE}")
if not re.fullmatch(r"[A-Z0-9]{16}", CID_TAIL):
    raise SystemExit(f"id must be 16 chars A-Z0-9, got {CID_TAIL!r}")

# What v1 will read from the environment.
os.environ["THEME_SIZE"] = size_txt
os.environ["THEME_FRAMES"] = str(FRAMES)
os.environ["THEME_TITLE"] = opts.get("title", "Neon Coast")
os.environ["THEME_CONTENT_ID"] = f"UP9000-CUSA00000_00-{CID_TAIL}"

sys.path.insert(0, str(UTC_DIR))
from app import media  # noqa: E402

_orig_probe = media.probe


def probe(path):
    info = _orig_probe(path)
    need = START + (FRAMES + FADE) / FPS
    print(f"source: {info.width}x{info.height} {info.duration:.2f}s codec={info.codec}", flush=True)
    print(f"v2: {FRAMES} frames @ {size_txt}, {FPS:g} fps (wait {1 / FPS:.4f}s), source window "
          f"{START:g}s..{need:g}s, loop cross-dissolve {FADE} frames, title={os.environ['THEME_TITLE']!r}, "
          f"content id={os.environ['THEME_CONTENT_ID']}", flush=True)
    if need > info.duration + 0.05:
        raise SystemExit(f"window ends at {need:.2f}s but the video is only {info.duration:.2f}s long")
    # v1 computes wait = duration / frames, so report the duration of the scene we build.
    return dataclasses.replace(info, duration=FRAMES / FPS)


def iter_raw_frames(src, count, size, duration):
    width, height = size
    total = count + FADE
    fb = width * height * 4
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{START:g}", "-i", str(src),
           "-vf", f"fps={FPS:.6f},{media.scale_crop_filter(width, height)}",
           "-frames:v", str(total), "-f", "rawvideo", "-pix_fmt", "rgba", "-"]
    print("+", " ".join(cmd), flush=True)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise SystemExit("ffmpeg failed: " + proc.stderr.decode("utf-8", "replace")[-600:])
    got = len(proc.stdout) // fb
    if got < total:
        raise SystemExit(f"ffmpeg returned {got} frames, expected {total}")
    src_frames = [np.frombuffer(proc.stdout, dtype=np.uint8, count=fb, offset=i * fb).reshape(height, width, 4)
                  for i in range(total)]
    for i in range(count):
        if i < FADE:
            # blend the frame that follows the last output frame into the first frames
            a = (i + 1) / (FADE + 1)
            mix = src_frames[count + i].astype(np.float32) * (1 - a) + src_frames[i].astype(np.float32) * a
            yield np.clip(mix + 0.5, 0, 255).astype(np.uint8)
        else:
            yield src_frames[i]


media.probe = probe
media.iter_raw_frames = iter_raw_frames

runpy.run_path(str(HERE / "build_theme_v1.py"), run_name="__main__")
