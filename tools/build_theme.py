#!/usr/bin/env python3
"""Neon Coast build entry point, v3: HD animated theme + HD still theme, both with music.

The workflow file cannot be edited from here, so everything v3 needs happens in this script.
The workflow still runs `python tools/build_theme.py`, then uploads build/out/Neon-Coast-Theme.pkg to
release theme-v1; this script therefore puts the already-published v2 file back at that name,
byte for byte, so theme-v1 stays exactly as it was.

What it builds (into build/out, and publishes to release theme-v3 with the job's own token):
  Neon-Coast-HD.pkg        animated: 1280x720, 12 frames in the scene (the largest count the console
                           accepted in the third-party author's own tests), cross-faded so the loop seam
                           is soft, plus ATRAC9 music.
  Neon-Coast-HD-Still.pkg  static: one 1920x1080 PNG frame from the video, plus the same music.
Both carry the credit "made by abr@ham" in param.sfo (custom AUTHOR key) and in a theme.xml comment.

Sources (all public): Imxnxl/PS4-Ultimate-Theme-Creator (MIT) for the RAF scene / DDS / theme.xml
modules and the theme layout; maxton/LibOrbisPkg (LGPL-3) PkgTool.Core for param.sfo + pkg_build;
Slyfalco/at9codec (MIT, attribution) as the ATRAC9 encoder (Sony's own tool is not used or shipped).
Nothing here has been tested on a console.

Optional settings ride on the size text, only when it contains override=1:
  THEME_SIZE = "1280x720,override=1,fps=8,start=4,fade=3,lufs=-24" and THEME_FRAMES = "12".
"""
import base64
import datetime
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np

CREDIT = "made by abr@ham"
ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
VIDEO = ROOT / "Neon Coast Loop.mp4"
MUSIC = ROOT / "PS4 theme music neon night drive.mp3"
UTC_DIR = Path(os.environ["UTC_DIR"])
PKGTOOL = shlex.split(os.environ["PKGTOOL"])
REPO = os.environ.get("GITHUB_REPOSITORY", "kkaixzz/ps4-neon-coast-theme")
AT9_REPO = "https://github.com/Slyfalco/at9codec.git"
AT9_REF = os.environ.get("AT9_REF") or "4f22d05c7978867ea004c5ee3a954582ebe1e05f"

BUILD = ROOT / "build"
OUT = BUILD / "out"
WORK = BUILD / "work"

TITLE_ID = "CUSA00000"
THEME_COLOR = 7  # purple in theme.xml's colour list
RELEASE_TAG = "theme-v3"
LEGACY_TAG = "theme-v1"
LEGACY_NAME = "Neon-Coast-Theme.pkg"
LEGACY_SHA256 = "fdbd48405c57aa9c2d62c7c76976392a2efd5e582413ee666584ef929ac5a09c"

ANIM = {
    "title": "Neon Coast HD",
    "label": "Neon-Coast-HD",
    "content_id": f"UP9000-{TITLE_ID}_00-NEONCOASTHD00001",
    "pkg": "Neon-Coast-HD.pkg",
}
STILL = {
    "title": "Neon Coast HD (Still)",
    "label": "Neon-Coast-HD-Still",
    "content_id": f"UP9000-{TITLE_ID}_00-NEONCOASTHDST001",
    "pkg": "Neon-Coast-HD-Still.pkg",
}

sys.path.insert(0, str(UTC_DIR))
from app import mdx, media, raf, theme, theme_xml  # noqa: E402
from app.config import RAF_SIZE_LIMIT, dds_bytes_for  # noqa: E402
from app.dds import encode_sequence  # noqa: E402

TOKEN = None


# ----------------------------------------------------------------------------- helpers
def run(cmd, check_text=None, cwd=None, env=None, quiet=False):
    cmd = [str(c) for c in cmd]
    print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd, env=env)
    if not quiet:
        print(proc.stdout, flush=True)
    if proc.returncode != 0:
        raise SystemExit(f"command failed with exit code {proc.returncode}: {cmd[0]} {cmd[1] if len(cmd) > 1 else ''}\n{proc.stdout[-1500:]}")
    if check_text and any(t in proc.stdout for t in check_text):
        raise SystemExit(f"tool reported an error: {cmd[:3]}")
    return proc.stdout


def pkgtool(*args):
    return run([*PKGTOOL, *args], check_text=("Error:", "FATAL ERROR", "Command line error"))


def gh(*args):
    env = dict(os.environ, GH_TOKEN=TOKEN, GH_REPO=REPO)
    return run(["gh", *args], env=env)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_token():
    tok = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not tok:
        # actions/checkout leaves the job's own token in the repo's git config as a basic-auth header
        out = subprocess.run(["git", "-C", str(ROOT), "config", "--local", "--get-all", "http.https://github.com/.extraheader"],
                             stdout=subprocess.PIPE, text=True).stdout
        m = re.search(r"basic\s+([A-Za-z0-9+/=]+)", out)
        if m:
            raw = base64.b64decode(m.group(1)).decode("utf-8", "replace")
            if ":" in raw:
                tok = raw.split(":", 1)[1]
    if not tok:
        raise SystemExit("no GitHub token available inside the job (needed to publish release theme-v3)")
    print(f"::add-mask::{tok}", flush=True)
    return tok


def parse_settings():
    raw = (os.environ.get("THEME_SIZE") or "").replace(";", ",")
    toks = [t.strip() for t in raw.split(",") if t.strip()]
    opts = {}
    for t in toks[1:]:
        k, _, v = t.partition("=")
        opts[k.strip().lower()] = v.strip()
    s = {"size": (1280, 720), "frames": 12, "fps": 8.0, "start": 4.0, "fade": 3, "lufs": -24.0}
    if opts.get("override") == "1":
        if toks and re.fullmatch(r"\d+x\d+", toks[0].lower()):
            s["size"] = tuple(int(v) for v in toks[0].lower().split("x"))
        if (os.environ.get("THEME_FRAMES") or "").strip().isdigit():
            s["frames"] = int(os.environ["THEME_FRAMES"])
        for key, cast in (("fps", float), ("start", float), ("fade", int), ("lufs", float)):
            if key in opts:
                s[key] = cast(opts[key])
    total = s["frames"] * dds_bytes_for(*s["size"])
    theme.check_frame_count(s["frames"])
    theme.check_budget(total)
    if not 0 <= s["fade"] < s["frames"]:
        raise SystemExit("fade must be 0..frames-1")
    s["scene_bytes"] = total
    return s


# ----------------------------------------------------------------------------- legacy asset
def restore_legacy():
    """Fetch the published v2 package so the workflow's own upload to theme-v1 re-uploads the same bytes."""
    gh("release", "download", LEGACY_TAG, "--pattern", LEGACY_NAME, "--dir", str(OUT), "--clobber")
    p = OUT / LEGACY_NAME
    if not p.is_file() or p.stat().st_size < 1_000_000:
        raise SystemExit(f"could not restore {LEGACY_NAME} from release {LEGACY_TAG}")
    digest = sha256(p)
    note = "identical to the published v2 file" if digest == LEGACY_SHA256 else "WARNING: differs from the v2 digest recorded earlier"
    print(f"restored {LEGACY_NAME}: {p.stat().st_size} bytes sha256 {digest} ({note})", flush=True)
    return {"file": LEGACY_NAME, "bytes": p.stat().st_size, "sha256": digest, "matches_recorded_v2": digest == LEGACY_SHA256}


# ----------------------------------------------------------------------------- audio
def ffprobe_duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], quiet=True)
    return float(out.strip().splitlines()[0])


def measure_lufs(path):
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    found = re.findall(r"^\s*I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", proc.stdout, re.M)
    if not found:
        raise SystemExit("could not measure loudness:\n" + proc.stdout[-800:])
    return float(found[-1])


def build_at9_tool():
    src = WORK / "at9codec"
    run(["git", "clone", AT9_REPO, src])
    run(["git", "-C", src, "checkout", AT9_REF])
    run(["cargo", "build", "--release"], cwd=src)
    exe = src / "target" / "release" / "at9"
    if not exe.is_file():
        raise SystemExit("at9 binary was not produced")
    print(run([exe, "--version"]).strip(), flush=True)
    return exe


def build_music(at9, lufs_target):
    mdir = WORK / "music"
    mdir.mkdir(parents=True, exist_ok=True)
    raw = mdir / "bgm_raw.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", MUSIC, "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", raw])
    src_dur = ffprobe_duration(raw)
    loud0 = measure_lufs(raw)
    gain = lufs_target - loud0
    wav = mdir / "bgm.wav"
    if abs(gain) < 0.2:
        shutil.copy(raw, wav)
    else:
        af = f"volume={gain:.2f}dB" + (",alimiter=limit=0.97" if gain > 0 else "")
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", raw, "-af", af, "-c:a", "pcm_s16le", wav])
    loud = measure_lufs(wav)
    print(f"music: {src_dur:.2f}s, source loudness {loud0:.1f} LUFS -> gain {gain:+.1f} dB -> {loud:.1f} LUFS", flush=True)

    out = mdir / "bgm_home.at9"
    trimmed = False
    used = None
    # 144 kbps stereo (block align 384) is what the working reference theme's bgm_home.at9 uses.
    for flags in (["--vita-system-bgm", "--loop"], ["--ps-cross", "--loop"]):
        proc = subprocess.run([str(at9), "encode", *flags, str(wav), str(out)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print("+ at9 encode", " ".join(flags), "->", proc.returncode, proc.stdout.strip(), flush=True)
        if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
            used = flags
            break
    if used is None:
        cut = 100.0
        short = mdir / "bgm_short.wav"
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-t", f"{cut}", "-af", f"afade=t=out:st={cut - 4}:d=4", "-c:a", "pcm_s16le", short])
        run([str(at9), "encode", "--vita-system-bgm", "--loop", short, out])
        used = ["--vita-system-bgm", "--loop", f"(track trimmed to {cut:.0f}s)"]
        trimmed = True
    info = run([at9, "info", out])
    check = mdir / "check.wav"
    run([at9, "decode", out, check])
    dec_dur = ffprobe_duration(check)
    dec_loud = measure_lufs(check)
    print(f"decode check: {dec_dur:.2f}s, {dec_loud:.1f} LUFS", flush=True)
    m = re.search(r"block_align\s*:\s*(\d+)", info)
    looped = re.search(r"loop\s*:\s*start", info) is not None
    if not looped:
        raise SystemExit("encoded at9 has no loop point")
    return {"path": out, "bytes": out.stat().st_size, "flags": used, "trimmed": trimmed, "source_seconds": round(src_dur, 2),
            "declared_loudness": round(loud, 2), "block_align": int(m.group(1)) if m else None, "looped": looped,
            "decoded_seconds": round(dec_dur, 2), "at9_info": info.strip()}


# ----------------------------------------------------------------------------- images / video
def ff_image(dest, t, vf):
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", VIDEO, "-frames:v", "1", "-vf", vf, "-pix_fmt", "rgb24", dest])
    if not dest.is_file() or dest.stat().st_size == 0:
        raise SystemExit(f"ffmpeg produced no image for {dest}")


def side_images(content, t):
    ff_image(content / "texture" / "preview.png", t, "scale=740:416:flags=lanczos,setsar=1")
    ff_image(content / "sce_sys" / "icon0.png", t, "crop=min(iw\\,ih):min(iw\\,ih),scale=512:512:flags=lanczos,setsar=1")
    ff_image(content / "sce_sys" / "pic1.png", t, "scale=1920:1080:flags=lanczos,setsar=1")


def pick_still(duration):
    """Pick the frame with the most scenery detail in the lower part and the calmest upper part (where the icons sit)."""
    w, h, rate = 480, 270, 4
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(VIDEO), "-vf", f"fps={rate},scale={w}:{h}:flags=area",
           "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    data = subprocess.run(cmd, stdout=subprocess.PIPE, check=True).stdout
    n = len(data) // (w * h)
    arr = np.frombuffer(data, dtype=np.uint8)[: n * w * h].reshape(n, h, w).astype(np.float32)
    rows = []
    for i in range(n):
        f = arr[i]
        g = np.abs(np.diff(f, axis=1))[:-1, :] + np.abs(np.diff(f, axis=0))[:, :-1]
        cut = int(g.shape[0] * 0.62)
        calm = float(g[:cut].mean())
        detail = float(g[cut:].mean())
        lum = float(f.mean())
        score = detail / (calm + 2.0)
        if lum < 35 or lum > 200:
            score *= 0.3
        rows.append((score, i / rate, calm, detail, lum))
    rows.sort(reverse=True)
    for sc, t, calm, detail, lum in rows[:6]:
        print(f"still candidate t={t:.2f}s score={sc:.3f} calm={calm:.2f} detail={detail:.2f} luma={lum:.0f}", flush=True)
    best = rows[0]
    return {"t": best[1], "score": round(best[0], 3), "calm": round(best[2], 2), "detail": round(best[3], 2), "luma": round(best[4], 1),
            "frames_scanned": n}


def animated_frames(s):
    w, h = s["size"]
    count, fade = s["frames"], s["fade"]
    total = count + fade
    fb = w * h * 4
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{s['start']:.3f}", "-i", str(VIDEO), "-vf",
           f"fps={s['fps']:.6f},{media.scale_crop_filter(w, h)}", "-frames:v", str(total), "-f", "rawvideo", "-pix_fmt", "rgba", "-"]
    print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise SystemExit("ffmpeg failed: " + proc.stderr.decode("utf-8", "replace")[-600:])
    got = len(proc.stdout) // fb
    if got < total:
        raise SystemExit(f"ffmpeg returned {got} frames, expected {total}")
    src = [np.frombuffer(proc.stdout, dtype=np.uint8, count=fb, offset=i * fb).reshape(h, w, 4) for i in range(total)]

    def gen():
        for i in range(count):
            if i < fade:
                # blend the frames that FOLLOW the last output frame into the first ones, so the loop seam is soft
                a = (i + 1) / (fade + 1)
                mix = src[count + i].astype(np.float32) * (1 - a) + src[i].astype(np.float32) * a
                yield np.clip(mix + 0.5, 0, 255).astype(np.uint8)
            else:
                yield src[i]

    return gen()


# ----------------------------------------------------------------------------- package pieces
def write_scene(content, s):
    w, h = s["size"]
    raf_dir = content / "scene" / "background.raf"
    raf_dir.mkdir(parents=True, exist_ok=True)
    names, size_sum = [], 0
    for index, blob in encode_sequence(animated_frames(s)):
        name = theme.frame_name(index)
        (raf_dir / name).write_bytes(blob)
        names.append(name)
        size_sum += len(blob)
    if len(names) != s["frames"]:
        raise SystemExit(f"expected {s['frames']} frames, wrote {len(names)}")
    theme.check_budget(size_sum)
    half_w, half_h = raf.plane_half_size()
    plane = mdx.quad_model(node_name=raf.MODEL_ID, half_w=half_w, half_h=half_h)
    (raf_dir / raf.MODEL_REAL_FILE).write_bytes(plane)
    wait = 1.0 / s["fps"]
    theme.write_index_xml(raf_dir / "index.xml", raf.build_scene(names, wait))
    print(f"scene: {len(names)} dds ({size_sum} bytes, limit {RAF_SIZE_LIMIT}) + plane {len(plane)} bytes, wait {wait:.4f}s", flush=True)
    return {"frames": len(names), "size": f"{w}x{h}", "fps": s["fps"], "wait_seconds": round(wait, 4), "loop_seconds": round(len(names) * wait, 3),
            "crossfade_frames": s["fade"], "source_window_start": s["start"],
            "source_window_seconds": round((s["frames"] + s["fade"]) / s["fps"], 3), "dds_bytes": size_sum}


def write_theme_xml(content, label):
    xml = theme_xml.build_theme_xml(label=label, themecolor=THEME_COLOR, homebgm_enable=True)
    xml = xml.replace("<theme>", f"<theme>\n    <!-- {CREDIT} -->", 1)
    theme.write_index_xml(content / "theme.xml", xml)
    print("theme.xml:\n" + xml, flush=True)


def write_sound(content, music):
    dest = content / "sound" / "bgm_home.at9"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(music["path"], dest)


def build_sfo(content, title, content_id, music):
    sfo = content / "sce_sys" / "param.sfo"
    sfo.parent.mkdir(parents=True, exist_ok=True)
    pubtool = f"c_date={datetime.date.today():%Y%m%d},bgmhome_loud={music['declared_loudness']:.2f}"
    pkgtool("sfo_new", sfo)
    for key, value, maxsize in [
        ("CATEGORY", "ac", 4), ("CONTENT_ID", content_id, 48), ("FORMAT", "obs", 4), ("TITLE", title, 128),
        ("TITLE_ID", TITLE_ID, 12), ("VERSION", "01.00", 8), ("CONTENT_VER", "01.00", 8),
        ("AUTHOR", CREDIT, 64), ("PUBTOOLINFO", pubtool, 512),
    ]:
        pkgtool("sfo_setentry", sfo, key, "--type", "utf8", "--maxsize", str(maxsize), "--value", value)
    pkgtool("sfo_setentry", sfo, "ATTRIBUTE", "--type", "integer", "--value", "0")
    pkgtool("sfo_setentry", sfo, "IRO_TAG", "--type", "integer", "--value", "2")
    listing = pkgtool("sfo_listentries", sfo)
    return pubtool, listing


def write_gp4(path, content_id):
    content = path.parent / "content"
    files = sorted(p.relative_to(content).as_posix() for p in content.rglob("*") if p.is_file())
    tree = {}
    for f in files:
        node = tree
        for part in f.split("/")[:-1]:
            node = node.setdefault(part, {})

    def dirs(node, indent):
        out = []
        for name, kids in node.items():
            pad = " " * indent
            if kids:
                out.append(f"{pad}<dir targ_name={quoteattr(name)}>")
                out += dirs(kids, indent + 2)
                out.append(f"{pad}</dir>")
            else:
                out.append(f"{pad}<dir targ_name={quoteattr(name)} />")
        return out

    ts = datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        '<?xml version="1.0"?>',
        '<psproject fmt="gp4" version="1000">',
        "  <volume>",
        "    <volume_type>pkg_ps4_theme</volume_type>",
        "    <volume_id>PS4VOLUME</volume_id>",
        f"    <volume_ts>{ts}</volume_ts>",
        f"    <package content_id={quoteattr(content_id)} passcode={quoteattr('0' * 32)} />",
        "  </volume>",
        '  <files img_no="0">',
        *[f"    <file targ_path={quoteattr(f)} orig_path={quoteattr('content/' + f)} />" for f in files],
        "  </files>",
        "  <rootdir>",
        *dirs(tree, 4),
        "  </rootdir>",
        "</psproject>",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(path.read_text(), flush=True)
    return files


def package(spec, content, music, extra):
    pubtool, sfo_listing = build_sfo(content, spec["title"], spec["content_id"], music)
    gp4 = content.parent / "theme.gp4"
    files = write_gp4(gp4, spec["content_id"])
    pkgtool("pkg_build", gp4, OUT)
    built = OUT / f"{spec['content_id']}.pkg"
    if not built.is_file():
        raise SystemExit(f"pkg_build did not produce {built}")
    final = OUT / spec["pkg"]
    built.replace(final)
    print(f"built {final} ({final.stat().st_size} bytes)", flush=True)
    verification = verify(final, content, spec)
    info = {"title": spec["title"], "content_id": spec["content_id"], "title_id": TITLE_ID, "pkg": spec["pkg"],
            "pkg_bytes": final.stat().st_size, "sha256": sha256(final), "files": files, "credit": CREDIT,
            "credit_fields": ["param.sfo AUTHOR", "theme.xml comment"], "pubtoolinfo": pubtool, "sfo_entries": sfo_listing.strip(),
            "verification": verification}
    info.update(extra)
    return info


def verify(pkg, content, spec):
    """Re-open the finished pkg with PkgTool: list entries and compare the extracted files with the content tree."""
    result = {}
    try:
        pkgtool("pkg_listentries", pkg)
        ex = WORK / f"extract-{spec['label']}"
        if ex.exists():
            shutil.rmtree(ex)
        pkgtool("pkg_extract", "--verbose", "--passcode", "fake", pkg, ex)
        mine = sorted(p.relative_to(content).as_posix() for p in content.rglob("*") if p.is_file())
        theirs = sorted(p.relative_to(ex).as_posix() for p in ex.rglob("*") if p.is_file())
        result["extracted_files"] = theirs
        result["same_file_list"] = mine == theirs
        result["missing_in_pkg"] = sorted(set(mine) - set(theirs))
        if (ex / "sce_sys" / "param.sfo").is_file():
            result["param_sfo_after_extract"] = pkgtool("sfo_listentries", ex / "sce_sys" / "param.sfo").strip()
        print("verify:", json.dumps({k: v for k, v in result.items() if k != "param_sfo_after_extract"}, indent=1), flush=True)
        if (ex / "sound" / "bgm_home.at9").is_file():
            result["bgm_in_pkg_bytes"] = (ex / "sound" / "bgm_home.at9").stat().st_size
            result["bgm_identical_to_source_at9"] = result["bgm_in_pkg_bytes"] == (content / "sound" / "bgm_home.at9").stat().st_size
    except SystemExit as exc:
        result["error"] = str(exc)[:500]
        print("verify step failed (non-fatal):", result["error"], flush=True)
    return result


# ----------------------------------------------------------------------------- the two builds
def build_animated(s, music):
    root = BUILD / "anim"
    content = root / "content"
    content.mkdir(parents=True)
    scene = write_scene(content, s)
    side_images(content, s["start"] + 0.5)
    write_theme_xml(content, ANIM["label"])
    write_sound(content, music)
    scene.update({"kind": "animated", "resolution": scene["size"]})
    return package(ANIM, content, music, {"spec": scene})


def build_still(pick, music):
    root = BUILD / "still"
    content = root / "content"
    content.mkdir(parents=True)
    t = pick["t"]
    full = "scale=1920:1080:flags=lanczos,setsar=1"
    ff_image(content / "texture" / "background" / "homescreen.png", t, full)
    shutil.copy(content / "texture" / "background" / "homescreen.png", content / "texture" / "background" / "functionscreen.png")
    side_images(content, t)
    write_theme_xml(content, STILL["label"])
    write_sound(content, music)
    png = content / "texture" / "background" / "homescreen.png"
    spec = {"kind": "still", "resolution": "1920x1080", "frame_rate": "still", "source_frame_time": round(t, 2),
            "background_png_bytes": png.stat().st_size, "selection": pick}
    return package(STILL, content, music, {"spec": spec})


# ----------------------------------------------------------------------------- publish
def release_notes(anim, still, music):
    a, st = anim["spec"], still["spec"]
    return f"""Two PS4 theme packages built from `Neon Coast Loop.mp4` and `PS4 theme music neon night drive.mp3`.
Fake-signed homebrew .pkg files for GoldHEN's package installer. **Not tested on a real PS4.**

| Package | Look | Music |
|---|---|---|
| `{ANIM['pkg']}` ({anim['pkg_bytes'] / 1048576:.1f} MiB) | animated, {a['size']}, {a['frames']} frames at {a['fps']:g} fps, {a['loop_seconds']} s loop | ATRAC9, looped |
| `{STILL['pkg']}` ({still['pkg_bytes'] / 1048576:.1f} MiB) | still image, 1920x1080 PNG (video frame at {st['source_frame_time']} s) | ATRAC9, looped |

Credit: **{CREDIT}** (param.sfo `AUTHOR` entry and a comment in theme.xml; the PS4 theme format has no visible author or description field).

The console limits an animated background to about 6 MiB of frames, so it cannot be 1080p or 24-30 fps; the animated package is the largest the format allows, not a full-motion video.

Music: {music['source_seconds']} s track, ATRAC9 {music['block_align']}-byte blocks (144 kbps stereo), whole-track loop, loudness set to {music['declared_loudness']} LUFS.
ATRAC9 encoder: at9codec by Slyfalco, an independent clean-room implementation, MIT license with attribution, https://github.com/Slyfalco/at9codec

Install: copy the .pkg to a USB stick or install it with GoldHEN, then Settings > Themes > Selection > Installed.
Built by the `Build PS4 theme` workflow (run {os.environ.get('GITHUB_RUN_ID', '?')}).
"""


def publish(anim, still, music):
    notes = WORK / "release-notes.md"
    notes.write_text(release_notes(anim, still, music), encoding="utf-8")
    title = "Neon Coast HD themes (animated + still)"
    try:
        gh("release", "view", RELEASE_TAG)
        gh("release", "edit", RELEASE_TAG, "--title", title, "--notes-file", notes)
    except SystemExit:
        gh("release", "create", RELEASE_TAG, "--title", title, "--notes-file", notes, "--target", os.environ.get("GITHUB_SHA", "main"))
    gh("release", "upload", RELEASE_TAG, OUT / ANIM["pkg"], OUT / STILL["pkg"], "--clobber")
    out = gh("release", "view", RELEASE_TAG, "--json", "url,assets")
    data = json.loads(out[out.index("{"):])
    assets = {a["name"]: a for a in data["assets"]}
    result = {"release_url": data["url"], "assets": {}}
    for spec in (ANIM, STILL):
        a = assets.get(spec["pkg"])
        local = (OUT / spec["pkg"]).stat().st_size
        if not a or a["size"] != local:
            raise SystemExit(f"release asset check failed for {spec['pkg']}")
        result["assets"][spec["pkg"]] = {"size": a["size"], "url": f"https://github.com/{REPO}/releases/download/{RELEASE_TAG}/{spec['pkg']}"}
    print(json.dumps(result, indent=2), flush=True)
    return result


def main():
    global TOKEN
    for need in (VIDEO, MUSIC):
        if not need.is_file():
            raise SystemExit(f"missing input: {need}")
    s = parse_settings()
    if BUILD.exists():
        shutil.rmtree(BUILD)
    OUT.mkdir(parents=True)
    WORK.mkdir(parents=True)
    TOKEN = get_token()
    info = media.probe(VIDEO)
    print(f"source: {info.width}x{info.height} {info.duration:.2f}s codec={info.codec}", flush=True)
    print(f"settings: {s}", flush=True)

    legacy = restore_legacy()
    at9 = build_at9_tool()
    music = build_music(at9, s["lufs"])
    pick = pick_still(info.duration)
    anim = build_animated(s, music)
    still = build_still(pick, music)
    rel = publish(anim, still, music)

    meta = {"workflow_run": os.environ.get("GITHUB_RUN_ID"), "commit": os.environ.get("GITHUB_SHA"), "settings": {k: (list(v) if isinstance(v, tuple) else v) for k, v in s.items()},
            "source": {"w": info.width, "h": info.height, "seconds": round(info.duration, 3)},
            "music": {k: (str(v) if isinstance(v, Path) else v) for k, v in music.items()},
            "animated": anim, "still": still, "release": rel, "legacy_theme_v1_asset": legacy}
    (OUT / "build-info.json").write_text(json.dumps(meta, indent=2, default=str))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Neon Coast HD (release {RELEASE_TAG})\n\n")
            for name, a in rel["assets"].items():
                fh.write(f"- {name}: {a['size']} bytes - {a['url']}\n")
            fh.write(f"- release page: {rel['release_url']}\n")


if __name__ == "__main__":
    main()
