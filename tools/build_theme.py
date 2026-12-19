#!/usr/bin/env python3
"""Entry point the workflow runs. The current build is tools/build_theme_v4.py (Magical Girl Park, release theme-v4;
the v3 build stays in tools/build_theme_v3.py and is reused as a library). This wrapper runs it and then prints the
key results as run annotations (so they can be read without the log)."""
import json
import os
import runpy
from pathlib import Path

here = Path(__file__).resolve().parent
runpy.run_path(str(here / "build_theme_v4.py"), run_name="__main__")

root = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
info = json.loads((root / "build" / "out" / "build-info.json").read_text())


def enc(text):
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


for key in ("animated", "animated30", "still"):
    d = info[key]
    v = d.get("verification", {})
    msg = {
        "pkg": d["pkg"], "bytes": d["pkg_bytes"], "sha256": d["sha256"], "title": d["title"], "content_id": d["content_id"],
        "spec": d["spec"], "files_in_gp4": d["files"], "credit_fields": d["credit_fields"],
        "verification": {k: val for k, val in v.items() if k != "param_sfo_after_extract"},
        "sfo_set": d["sfo_entries"], "sfo_after_extract": v.get("param_sfo_after_extract"),
    }
    print("::notice title=" + key + " package::" + enc(json.dumps(msg, indent=1)))
m = info["music"]
print("::notice title=music::" + enc(json.dumps({k: m[k] for k in m if k != "path"}, indent=1)))
print("::notice title=release::" + enc(json.dumps({"release": info["release"], "inputs": info["inputs"], "video": info["video"], "picture": info["picture"], "mov_audio": info["mov_audio"]}, indent=1)))
