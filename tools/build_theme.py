#!/usr/bin/env python3
"""Entry point the workflow runs. The real v3 build is tools/build_theme_v3.py; this wrapper runs it and
then prints the key results of the build as run annotations (so they can be read without the log)."""
import json
import os
import runpy
from pathlib import Path

here = Path(__file__).resolve().parent
runpy.run_path(str(here / "build_theme_v3.py"), run_name="__main__")

root = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()
info = json.loads((root / "build" / "out" / "build-info.json").read_text())


def enc(text):
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


for key in ("animated", "still"):
    d = info[key]
    v = d.get("verification", {})
    msg = {
        "pkg": d["pkg"], "bytes": d["pkg_bytes"], "sha256": d["sha256"], "title": d["title"], "content_id": d["content_id"],
        "spec": d["spec"], "files_in_gp4": d["files"], "credit_fields": d["credit_fields"],
        "verify_same_file_list": v.get("same_file_list"), "verify_missing": v.get("missing_in_pkg"),
        "verify_bgm_bytes": v.get("bgm_in_pkg_bytes"), "verify_error": v.get("error"),
        "sfo_set": d["sfo_entries"], "sfo_after_extract": v.get("param_sfo_after_extract"),
    }
    print("::notice title=" + key + " package::" + enc(json.dumps(msg, indent=1)))
m = info["music"]
print("::notice title=music::" + enc(json.dumps({k: m[k] for k in m if k != "path"}, indent=1)))
print("::notice title=release and legacy::" + enc(json.dumps({"release": info["release"], "legacy": info["legacy_theme_v1_asset"]}, indent=1)))
