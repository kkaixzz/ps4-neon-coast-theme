'''Entry point the workflow runs. The current build is tools/build_theme_v5.py (Magical Girl Park, release theme-v5).

v5 loads v4, which loads v3, as libraries. This wrapper runs v5, then prints the key results as run annotations
so they can be read without the log. A failure is printed as an error annotation as well.

One fix is applied to the v5 source before it runs: the check that the encoded .at9 carries loop points looked for
"loop" followed by at most 6 characters and "start", but at9 info prints "loop            : start=0 ..." with a wider gap.
'''
import json
import os
import traceback
from pathlib import Path

here = Path(__file__).resolve().parent
V5 = here / 'build_theme_v5.py'


def enc(text):
    return text.replace('%', '%25').replace(chr(13), '%0D').replace(chr(10), '%0A')


def notice(title, payload):
    print('::notice title=' + title + '::' + enc(json.dumps(payload, indent=1, default=str)), flush=True)


OLD = "re.search('loop[^a-z0-9]{0,6}start', info, re.I)"
NEW = "re.search('loop[^a-z0-9]*start', info, re.I)"

try:
    src = V5.read_text(encoding='utf-8')
    if OLD in src:
        src = src.replace(OLD, NEW)
        print('patched the loop-point check of build_theme_v5.py', flush=True)
    g = {'__name__': '__main__', '__file__': str(V5)}
    exec(compile(src, str(V5), 'exec'), g)
except BaseException:
    print('::error title=build failed::' + enc(traceback.format_exc()[-3000:]), flush=True)
    raise

root = Path(os.environ.get('GITHUB_WORKSPACE', '.')).resolve()
info = json.loads((root / 'build' / 'out' / 'build-info.json').read_text())
for key in ('animated', 'animated30', 'still'):
    d = info[key]
    v = d.get('verification', {})
    keep = ('same_file_list', 'missing_in_pkg', 'byte_mismatch', 'credit_in_pkg_param_sfo', 'credit_in_pkg_theme_xml', 'bgm_in_pkg_bytes', 'content_files', 'found_in_pkg', 'error')
    notice('package ' + d['pkg'], {'pkg': d['pkg'], 'bytes': d['pkg_bytes'], 'sha256': d['sha256'], 'title': d['title'], 'content_id': d['content_id'], 'spec': d.get('spec'), 'verification': {k: v.get(k) for k in keep}})
notice('release', info.get('release'))
