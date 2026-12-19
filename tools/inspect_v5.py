import subprocess
import os
from pathlib import Path

root = Path(os.environ.get("GITHUB_WORKSPACE", ".")).resolve()


def enc(t):
    return t.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def note(title, text):
    print("::notice title=" + title + "::" + enc(text), flush=True)


def sh(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return p.stdout


t = (root / "tools/build_theme_v3.py").read_text()
n = 9000
for i in range(0, len(t), n):
    note("v3 part %d" % (i // n), t[i:i + n])
t4 = (root / "tools/build_theme_v4.py").read_text()
note("v4 tail", t4[11000:])
mov = str(root / "assets/magical-girl-park/v1c044g50000d87g4i7og65i18e2f5b0.mov")
note("probe", sh(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-select_streams", "a", mov])[:8000])
note("silence", sh(["ffmpeg", "-hide_banner", "-nostats", "-i", mov, "-vn", "-af", "silencedetect=noise=-55dB:d=0.02", "-f", "null", "-"])[-6000:])
note("astats", sh(["ffmpeg", "-hide_banner", "-nostats", "-i", mov, "-vn", "-af", "astats=metadata=0:reset=0", "-f", "null", "-"])[-4000:])
