#!/usr/bin/env python3
"""Build the Neon Coast PS4 DYNAMIC theme package (no music).

Pipeline
  1. ffmpeg/numpy (modules of Imxnxl/PS4-Ultimate-Theme-Creator, MIT) sample the source video into
     DXT1a .dds frames and write the RAF scene  (scene/background.raf/{NN.dds, plane.mdx, index.xml}).
  2. theme.xml, texture/preview.png (740x416), sce_sys/icon0.png (512x512), sce_sys/pic1.png (1920x1080).
  3. sce_sys/param.sfo  (CATEGORY=ac, IRO_TAG=2, FORMAT=obs, ...) created with LibOrbisPkg PkgTool.Core.
  4. GP4 project with volume type pkg_ps4_theme, then `pkg_build` -> fake-signed .pkg.

No audio is produced or packaged: homebgm-enable is False and sound/ does not exist.
"""
import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

ROOT = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
VIDEO = ROOT / os.environ.get("THEME_VIDEO", "Neon Coast Loop.mp4")
UTC_DIR = Path(os.environ["UTC_DIR"])
PKGTOOL = shlex.split(os.environ["PKGTOOL"])
TITLE = os.environ.get("THEME_TITLE", "Neon Coast")
TITLE_ID = os.environ.get("THEME_TITLE_ID", "CUSA00000")
CONTENT_ID = os.environ.get("THEME_CONTENT_ID", f"UP9000-{TITLE_ID}_00-NEONCOAST0000001")
PASSCODE = "0" * 32
FRAMES = int(os.environ.get("THEME_FRAMES") or 24)
SIZE = tuple(int(v) for v in (os.environ.get("THEME_SIZE") or "960x540").lower().split("x"))
THEME_COLOR = int(os.environ.get("THEME_COLOR", "7"))  # 7 = purple (theme.xml colour list)
PKG_NAME = os.environ.get("THEME_PKG_NAME", "Neon-Coast-Theme.pkg")

BUILD = ROOT / "build"
CONTENT = BUILD / "content"
OUT = BUILD / "out"

sys.path.insert(0, str(UTC_DIR))
from app import mdx, media, raf, theme, theme_xml  # noqa: E402
from app.config import RAF_SIZE_LIMIT, dds_bytes_for  # noqa: E402
from app.dds import encode_sequence  # noqa: E402


def run(cmd, check_text=None):
    cmd = [str(c) for c in cmd]
    print("+", " ".join(shlex.quote(c) for c in cmd), flush=True)
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    print(proc.stdout, flush=True)
    if proc.returncode != 0:
        raise SystemExit(f"command failed with exit code {proc.returncode}: {cmd[0]}")
    if check_text and any(t in proc.stdout for t in check_text):
        raise SystemExit(f"tool reported an error: {cmd}")
    return proc.stdout


def pkgtool(*args):
    return run([*PKGTOOL, *args], check_text=("Error:", "FATAL ERROR", "Command line error"))


def still(dest: Path, vf: str, pix_fmt: str, at_seconds: float):
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at_seconds:.2f}", "-i", VIDEO,
         "-frames:v", "1", "-vf", vf, "-pix_fmt", pix_fmt, dest])
    if not dest.is_file() or dest.stat().st_size == 0:
        raise SystemExit(f"ffmpeg produced no image for {dest}")


def build_scene():
    info = media.probe(VIDEO)
    print(f"source: {VIDEO.name} duration={info.duration:.3f}s {info.width}x{info.height} codec={info.codec}")
    frames = FRAMES
    total = frames * dds_bytes_for(*SIZE)
    print(f"scene: {frames} frames @ {SIZE[0]}x{SIZE[1]} = {total} bytes (limit {RAF_SIZE_LIMIT})")
    theme.check_frame_count(frames)
    theme.check_budget(total)
    wait = max(0.02, min(5.0, info.duration / frames))
    raf_dir = CONTENT / "scene" / "background.raf"
    raf_dir.mkdir(parents=True, exist_ok=True)
    names, size_sum = [], 0
    for index, blob in encode_sequence(media.iter_raw_frames(VIDEO, frames, SIZE, info.duration)):
        name = theme.frame_name(index)
        (raf_dir / name).write_bytes(blob)
        names.append(name)
        size_sum += len(blob)
    if len(names) != frames:
        raise SystemExit(f"expected {frames} frames, wrote {len(names)}")
    half_w, half_h = raf.plane_half_size()
    plane = mdx.quad_model(node_name=raf.MODEL_ID, half_w=half_w, half_h=half_h)
    (raf_dir / raf.MODEL_REAL_FILE).write_bytes(plane)
    theme.write_index_xml(raf_dir / "index.xml", raf.build_scene(names, wait))
    print(f"wrote {len(names)} dds ({size_sum} bytes) + plane.mdx ({len(plane)} bytes); wait={wait:.4f}s per frame")
    return {"frames": frames, "size": f"{SIZE[0]}x{SIZE[1]}", "wait_seconds": round(wait, 4),
            "raf_bytes": size_sum + len(plane), "source_duration": round(info.duration, 3),
            "source_resolution": f"{info.width}x{info.height}"}


def build_images(duration):
    t = max(0.0, duration * 0.3)
    still(CONTENT / "texture" / "preview.png", "scale=740:416:flags=lanczos", "rgba", t)
    still(CONTENT / "sce_sys" / "icon0.png", "crop=min(iw\\,ih):min(iw\\,ih),scale=512:512:flags=lanczos", "rgb24", t)
    still(CONTENT / "sce_sys" / "pic1.png", "scale=1920:1080:flags=lanczos", "rgb24", t)


def build_theme_xml():
    # no music: homebgm_enable=False and no sound/ folder in the package
    xml = theme_xml.build_theme_xml(label=TITLE, themecolor=THEME_COLOR, homebgm_enable=False)
    theme.write_index_xml(CONTENT / "theme.xml", xml)
    print("theme.xml:\n" + xml)


def build_sfo():
    sfo = CONTENT / "sce_sys" / "param.sfo"
    pkgtool("sfo_new", sfo)
    for key, value, maxsize in [
        ("CATEGORY", "ac", 4), ("CONTENT_ID", CONTENT_ID, 48), ("FORMAT", "obs", 4),
        ("TITLE", TITLE, 128), ("TITLE_ID", TITLE_ID, 12), ("VERSION", "01.00", 8),
        ("CONTENT_VER", "01.00", 8),
    ]:
        pkgtool("sfo_setentry", sfo, key, "--type", "utf8", "--maxsize", str(maxsize), "--value", value)
    pkgtool("sfo_setentry", sfo, "ATTRIBUTE", "--type", "integer", "--value", "0")
    pkgtool("sfo_setentry", sfo, "IRO_TAG", "--type", "integer", "--value", "2")
    pkgtool("sfo_listentries", sfo)


def write_gp4(path: Path):
    files = sorted(p.relative_to(CONTENT).as_posix() for p in CONTENT.rglob("*") if p.is_file())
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
        f"    <package content_id={quoteattr(CONTENT_ID)} passcode={quoteattr(PASSCODE)} />",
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
    print(path.read_text())
    return files


def main():
    if not VIDEO.is_file():
        raise SystemExit(f"source video not found: {VIDEO}")
    if BUILD.exists():
        shutil.rmtree(BUILD)
    CONTENT.mkdir(parents=True)
    OUT.mkdir(parents=True)

    meta = build_scene()
    build_images(meta["source_duration"])
    build_theme_xml()
    build_sfo()

    gp4 = BUILD / "theme.gp4"
    files = write_gp4(gp4)
    pkgtool("pkg_build", gp4, OUT)
    built = OUT / f"{CONTENT_ID}.pkg"
    if not built.is_file():
        raise SystemExit(f"pkg_build did not produce {built}")
    final = OUT / PKG_NAME
    built.rename(final)
    print(f"built {final} ({final.stat().st_size} bytes)")

    meta.update({"title": TITLE, "title_id": TITLE_ID, "content_id": CONTENT_ID, "files": files,
                 "pkg": PKG_NAME, "pkg_bytes": final.stat().st_size})
    (OUT / "build-info.json").write_text(json.dumps(meta, indent=2))

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {TITLE} theme package\n\n")
            fh.write(f"- package: `{PKG_NAME}` ({final.stat().st_size / 1048576:.2f} MiB)\n")
            fh.write(f"- content id: `{CONTENT_ID}`\n")
            fh.write(f"- animated background: {meta['frames']} frames @ {meta['size']}, "
                     f"{meta['wait_seconds']} s per frame, scene data {meta['raf_bytes'] / 1048576:.2f} MiB\n")
            fh.write("- no music\n")


if __name__ == "__main__":
    main()
