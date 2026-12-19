#!/usr/bin/env python3
"""Magical Girl Park build, v4: three PS4 theme packages from assets/magical-girl-park/, published to release theme-v4.

Inputs (exact paths, the uploaded names are kept):
  assets/magical-girl-park/IMG_8175.jpeg                          the artwork (still theme)
  assets/magical-girl-park/Pastel anime loop v1.mp4               the animated loop (animated themes)
  assets/magical-girl-park/v1c044g50000d87g4i7og65i18e2f5b0.mov   only its AUDIO is used, as looping menu music

Outputs:
  Magical-Girl-Park.pkg        animated, 960x540, 24 frames at 12 fps
  Pastel-Anime-30fps.pkg       animated, 672x376, 48 frames at 30 fps (1.6 s loop)
  Magical-Girl-Park-Still.pkg  still, 1920x1080 from the artwork
All three carry the .mov audio as ATRAC9 looping music and the credit "made by abr@ham"
(param.sfo AUTHOR entry + a comment in theme.xml).

The helpers of tools/build_theme_v3.py are reused (it is loaded as a module; its main() is not run).
The workflow's own last step uploads to release theme-v1; this script puts a no-op `gh` on the PATH of the
later steps so theme-v1 is NOT touched (it publishes theme-v4 itself, with the real gh, before that).
Nothing here has been tested on a console.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("v3", HERE / "build_theme_v3.py")
v3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v3)

ROOT = v3.ROOT
ASSETS = ROOT / "assets" / "magical-girl-park"
PICTURE = ASSETS / "IMG_8175.jpeg"
VIDEO = ASSETS / "Pastel anime loop v1.mp4"
AUDIO = ASSETS / "v1c044g50000d87g4i7og65i18e2f5b0.mov"
CREDIT = v3.CREDIT
RELEASE_TAG = "theme-v4"
BUILD, OUT, WORK = v3.BUILD, v3.OUT, v3.WORK
TITLE_ID = v3.TITLE_ID

ANIM = {"title": "Magical Girl Park", "label": "Magical-Girl-Park",
        "content_id": f"UP9000-{TITLE_ID}_00-MAGICALGIRLPK001", "pkg": "Magical-Girl-Park.pkg"}
ANIM30 = {"title": "Magical Girl Park 30fps", "label": "Pastel-Anime-30fps",
          "content_id": f"UP9000-{TITLE_ID}_00-PASTELANIME30FPS", "pkg": "Pastel-Anime-30fps.pkg"}
STILL = {"title": "Magical Girl Park Still", "label": "Magical-Girl-Park-Still",
         "content_id": f"UP9000-{TITLE_ID}_00-MAGICALGIRLST001", "pkg": "Magical-Girl-Park-Still.pkg"}

# Animated limits (measured on a console by PS4-Ultimate-Theme-Creator, see its app/config.py):
# about 6 MiB of DXT1 frames AND at most 48 frames. 24 x 960x540 = 6 223 872 B is a size verified to apply.
HD = {"size": (960, 540), "frames": 24, "fps": 12.0, "start": 0.0, "fade": 4, "lufs": -24.0}
# 30 fps: 48 frames (the cap), largest 16:9 size whose total stays under the 6 223 872 B verified to apply.
FPS30 = {"size": (672, 376), "frames": 48, "fps": 30.0, "start": 0.0, "fade": 8, "lufs": -24.0}

v3.VIDEO = VIDEO   # used by v3.animated_frames / v3.side_images
v3.MUSIC = AUDIO   # v3.build_music runs ffmpeg -vn on it, so only the audio track is used
run = v3.run
pkgtool = v3.pkgtool


def neutralise_legacy_publish():
    """Later workflow steps would re-upload build/out/Neon-Coast-Theme.pkg to theme-v1: make their `gh` a no-op."""
    shim_dir = Path(os.environ.get("RUNNER_TEMP") or str(WORK)) / "gh-noop"
    shim_dir.mkdir(parents=True, exist_ok=True)
    shim = shim_dir / "gh"
    shim.write_text("#!/usr/bin/env bash\necho \"skipped: gh $1 $2 $3 (v4 build: release theme-v1 is left untouched; packages are on theme-v4)\"\nexit 0\n")
    shim.chmod(0o755)
    if os.environ.get("GITHUB_PATH"):
        with open(os.environ["GITHUB_PATH"], "a") as fh:
            fh.write(str(shim_dir) + "\n")
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a") as fh:
            fh.write(f"PKG_NAME={ANIM['pkg']}\n")


def check_settings(s):
    w, h = s["size"]
    total = s["frames"] * v3.dds_bytes_for(w, h)
    v3.theme.check_frame_count(s["frames"])
    v3.theme.check_budget(total)
    if not 0 <= s["fade"] < s["frames"]:
        raise SystemExit("fade must be 0..frames-1")
    s["scene_bytes"] = total
    print(f"settings ok: {s} (limit {v3.RAF_SIZE_LIMIT} B)", flush=True)
    return s


def ffprobe_json(path, *args):
    out = subprocess.run(["ffprobe", "-v", "error", *args, "-of", "json", str(path)], stdout=subprocess.PIPE, text=True).stdout
    return json.loads(out or "{}")


def probe_audio():
    d = ffprobe_json(AUDIO, "-select_streams", "a", "-show_entries", "stream=index,codec_name,sample_rate,channels,duration")
    streams = d.get("streams", [])
    if not streams:
        raise SystemExit(f"{AUDIO.name} has no audio track")
    print("mov audio streams:", streams, flush=True)
    return streams


def probe_picture():
    d = ffprobe_json(PICTURE, "-select_streams", "v:0", "-show_entries", "stream=width,height")
    st = d["streams"][0]
    return int(st["width"]), int(st["height"])


def pic_image(dest, vf):
    dest.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", PICTURE, "-frames:v", "1", "-vf", vf, "-pix_fmt", "rgb24", dest])
    if not dest.is_file() or dest.stat().st_size == 0:
        raise SystemExit(f"ffmpeg produced no image for {dest}")


def cover(w, h, sharpen=False):
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos+accurate_rnd+full_chroma_int,crop={w}:{h}"
    if sharpen:
        vf += ",unsharp=5:5:0.35:5:5:0"
    return vf + ",setsar=1"


# ----------------------------------------------------------------------------- verification (fixed)
SCE_ENTRY = {"sce_sys/param.sfo": "PARAM_SFO", "sce_sys/icon0.png": "ICON0_PNG", "sce_sys/pic1.png": "PIC1_PNG"}


def verify(pkg, content, spec):
    """Re-open the finished pkg. v3 compared the extract folder's top level with the content tree and so reported
    every file missing; here each content file is looked up wherever the extractor put it (any sub-folder),
    compared byte for byte (sha256), and sce_sys files may instead be pkg entries (PARAM_SFO, ICON0_PNG, PIC1_PNG)."""
    result = {}
    try:
        listing = pkgtool("pkg_listentries", pkg)
        ex = WORK / f"extract-{spec['label']}"
        shutil.rmtree(ex, ignore_errors=True)
        pkgtool("pkg_extract", "--verbose", "--passcode", "fake", pkg, ex)
        theirs = sorted(p.relative_to(ex).as_posix() for p in ex.rglob("*") if p.is_file())
        mine = sorted(p.relative_to(content).as_posix() for p in content.rglob("*") if p.is_file())
        present, missing, mismatched, roots = [], [], [], set()
        for f in mine:
            hits = [t for t in theirs if t == f or t.endswith("/" + f)]
            if hits:
                t = min(hits, key=len)
                roots.add(t[: len(t) - len(f)].rstrip("/") or ".")
                present.append(f)
                if v3.sha256(ex / t) != v3.sha256(content / f):
                    mismatched.append(f)
            elif f in SCE_ENTRY and SCE_ENTRY[f] in listing:
                present.append(f"{f} (as pkg entry {SCE_ENTRY[f]})")
            else:
                missing.append(f)
        result.update({"content_files": len(mine), "found_in_pkg": len(present), "missing_in_pkg": missing,
                       "byte_mismatch": mismatched, "extract_root": sorted(roots), "extracted_count": len(theirs),
                       "extracted_sample": theirs[:8]})
        result["same_file_list"] = not missing and not mismatched
        sfo = next((ex / t for t in theirs if t.endswith("sce_sys/param.sfo")), None)
        if sfo is None:
            for eid in ("PARAM_SFO", "0x1000", "4096"):
                dst = WORK / f"{spec['label']}-param.sfo"
                try:
                    pkgtool("pkg_extractentry", "--passcode", "fake", pkg, eid, dst)
                except SystemExit:
                    continue
                if dst.is_file() and dst.stat().st_size > 0:
                    sfo = dst
                    break
        if sfo is not None:
            txt = pkgtool("sfo_listentries", sfo).strip()
            result["param_sfo_after_extract"] = txt
            result["credit_in_pkg_param_sfo"] = CREDIT in txt
        tx = next((ex / t for t in theirs if t == "theme.xml" or t.endswith("/theme.xml")), None)
        result["credit_in_pkg_theme_xml"] = bool(tx and CREDIT in tx.read_text(errors="replace"))
        bgm = next((ex / t for t in theirs if t.endswith("sound/bgm_home.at9")), None)
        result["bgm_in_pkg_bytes"] = bgm.stat().st_size if bgm else None
        print("verify:", json.dumps({k: v for k, v in result.items() if k != "param_sfo_after_extract"}, indent=1), flush=True)
    except SystemExit as exc:
        result["error"] = str(exc)[:500]
        print("verify step failed (non-fatal):", result["error"], flush=True)
    return result


v3.verify = verify  # v3.package() calls verify() from its module globals


# ----------------------------------------------------------------------------- builds
def build_animated(spec, s, music, dirname):
    content = BUILD / dirname / "content"
    content.mkdir(parents=True)
    scene = v3.write_scene(content, s)
    v3.side_images(content, 1.0)
    v3.write_theme_xml(content, spec["label"])
    v3.write_sound(content, music)
    scene.update({"kind": "animated", "resolution": scene["size"], "source": VIDEO.name})
    return v3.package(spec, content, music, {"spec": scene})


def build_still(pic_wh, music):
    content = BUILD / "mgp-still" / "content"
    content.mkdir(parents=True)
    bg = content / "texture" / "background" / "homescreen.png"
    pic_image(bg, cover(1920, 1080, sharpen=True))
    shutil.copy(bg, content / "texture" / "background" / "functionscreen.png")
    pic_image(content / "texture" / "preview.png", cover(740, 416))
    pic_image(content / "sce_sys" / "icon0.png", cover(512, 512))
    pic_image(content / "sce_sys" / "pic1.png", cover(1920, 1080, sharpen=True))
    v3.write_theme_xml(content, STILL["label"])
    v3.write_sound(content, music)
    w, h = pic_wh
    k = max(1920 / w, 1080 / h)
    sw, sh = round(w * k), round(h * k)
    spec = {"kind": "still", "resolution": "1920x1080", "frame_rate": "still", "source": PICTURE.name,
            "source_size": f"{w}x{h}", "upscale": f"lanczos x{k:.3f} to {sw}x{sh}, centre-cropped to 1920x1080 (no stretching), light unsharp",
            "background_png_bytes": bg.stat().st_size}
    return v3.package(STILL, content, music, {"spec": spec})


# ----------------------------------------------------------------------------- publish
def release_notes(pk, music):
    def mib(d):
        return f"{d['pkg_bytes'] / 1048576:.1f} MiB"
    rows = []
    for d in (pk["animated"], pk["animated30"]):
        a = d["spec"]
        rows.append(f"| `{d['pkg']}` ({mib(d)}) | animated, {a['size']}, {a['frames']} frames at {a['fps']:g} fps, {a['loop_seconds']} s seamless loop ({a['crossfade_frames']}-frame cross-fade at the seam) | `{d['content_id']}` |")
    st = pk["still"]
    rows.append(f"| `{st['pkg']}` ({mib(st)}) | still, 1920x1080 PNG from `{PICTURE.name}` ({st['spec']['source_size']}, upscaled, aspect kept, no stretching) | `{st['content_id']}` |")
    table = "\n".join(rows)
    return f"""Three PS4 theme packages made from the Magical Girl Park artwork in `assets/magical-girl-park/`.
Fake-signed homebrew .pkg files for GoldHEN's package installer. **Not tested on a real PS4.**

| Package | Background | Content ID |
|---|---|---|
{table}

All three play the audio track of `{AUDIO.name}` as looping menu music ({music['source_seconds']} s, ATRAC9 {music['block_align']}-byte blocks, whole-track loop, {music['declared_loudness']} LUFS).

Credit: **{CREDIT}** (param.sfo `AUTHOR` entry and a comment in theme.xml; the PS4 theme format has no visible author or description field).

Why these sizes: an animated PS4 background is limited to about 6 MiB of frames and at most 48 frames (limits measured on a console by PS4-Ultimate-Theme-Creator). 960x540 fits 24 frames; the 30 fps version uses the full 48 frames, which only fit at 672x376 (1.6 s loop).

ATRAC9 encoder: at9codec by Slyfalco (MIT, attribution), https://github.com/Slyfalco/at9codec

Install: install the .pkg with GoldHEN's package installer, then Settings > Themes > Selection > Installed.
Built by the `Build PS4 theme` workflow (run {os.environ.get('GITHUB_RUN_ID', '?')}).
"""


def publish(pk, music):
    notes = WORK / "release-notes-v4.md"
    notes.write_text(release_notes(pk, music), encoding="utf-8")
    title = "Magical Girl Park themes (theme-v4)"
    try:
        v3.gh("release", "view", RELEASE_TAG)
    except SystemExit:
        v3.gh("release", "create", RELEASE_TAG, "--draft", "--title", title, "--notes-file", notes,
              "--target", os.environ.get("GITHUB_SHA", "main"))
    files = [OUT / d["pkg"] for d in pk.values()]
    v3.gh("release", "upload", RELEASE_TAG, *files, "--clobber")
    v3.gh("release", "edit", RELEASE_TAG, "--draft=false", "--title", title, "--notes-file", notes,
          "--target", os.environ.get("GITHUB_SHA", "main"))
    out = v3.gh("release", "view", RELEASE_TAG, "--json", "url,assets,isDraft,tagName")
    data = json.loads(out[out.index("{"):])
    assets = {a["name"]: a for a in data["assets"]}
    result = {"release_url": data["url"], "is_draft": data.get("isDraft"), "assets": {}}
    for d in pk.values():
        a = assets.get(d["pkg"])
        local = (OUT / d["pkg"]).stat().st_size
        if not a or a["size"] != local:
            raise SystemExit(f"release asset check failed for {d['pkg']}")
        result["assets"][d["pkg"]] = {"size": a["size"], "url": f"https://github.com/{v3.REPO}/releases/download/{RELEASE_TAG}/{d['pkg']}"}
    print(json.dumps(result, indent=2), flush=True)
    return result


def main():
    for need in (PICTURE, VIDEO, AUDIO):
        if not need.is_file():
            raise SystemExit(f"missing input: {need}")
    neutralise_legacy_publish()
    hd, f30 = check_settings(dict(HD)), check_settings(dict(FPS30))
    if BUILD.exists():
        shutil.rmtree(BUILD)
    OUT.mkdir(parents=True)
    WORK.mkdir(parents=True)
    v3.TOKEN = v3.get_token()
    vinfo = v3.media.probe(VIDEO)
    print(f"video: {vinfo.width}x{vinfo.height} {vinfo.duration:.2f}s codec={vinfo.codec}", flush=True)
    for s in (hd, f30):
        need = s["start"] + (s["frames"] + s["fade"]) / s["fps"]
        if vinfo.duration + 0.01 < need:
            raise SystemExit(f"video is {vinfo.duration:.2f}s, {need:.2f}s needed for {s}")
    audio = probe_audio()
    pic = probe_picture()
    print(f"picture: {pic[0]}x{pic[1]}", flush=True)
    at9 = v3.build_at9_tool()
    music = v3.build_music(at9, -24.0)
    pk = {"animated": build_animated(ANIM, hd, music, "mgp-anim"),
          "animated30": build_animated(ANIM30, f30, music, "mgp-anim30"),
          "still": build_still(pic, music)}
    rel = publish(pk, music)
    meta = {"workflow_run": os.environ.get("GITHUB_RUN_ID"), "commit": os.environ.get("GITHUB_SHA"),
            "inputs": {"picture": str(PICTURE.relative_to(ROOT)), "video": str(VIDEO.relative_to(ROOT)), "audio": str(AUDIO.relative_to(ROOT))},
            "video": {"w": vinfo.width, "h": vinfo.height, "seconds": round(vinfo.duration, 3)}, "picture": list(pic), "mov_audio": audio,
            "music": {k: (str(v) if isinstance(v, Path) else v) for k, v in music.items()},
            **pk, "release": rel}
    (OUT / "build-info.json").write_text(json.dumps(meta, indent=2, default=str))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### Magical Girl Park (release {RELEASE_TAG})\n\n")
            for name, a in rel["assets"].items():
                fh.write(f"- {name}: {a['size']} bytes - {a['url']}\n")
            fh.write(f"- release page: {rel['release_url']}\n")


if __name__ == "__main__":
    main()
