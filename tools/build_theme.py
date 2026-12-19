'''Entry point the workflow runs. The current build is tools/build_theme_v5.py (Magical Girl Park, release theme-v5).

v5 loads v4, which loads v3, as libraries. This wrapper runs v5, then prints the key results as run annotations
so they can be read without the log. A failure is printed as an error annotation as well.
'''
import json
import os
import runpy
import traceback
from pathlib import Path

here = Path(__file__).resolve().parent


def enc(text):
    return text.replace('%', '%25').replace(chr(13), '%0D').replace(chr(10), '%0A')


try:
    runpy.run_path(str(here / 'build_theme_v5.py'), run_name='__main__')
except BaseException:
    print('::error title=build failed::' + enc(traceback.format_exc()[-3000:]), flush=True)
    raise

root = Path(os.environ.get('GITHUB_WORKSPACE', '.')).resolve()
info = json.loads((root / 'build' / 'out' / 'build-info.json').read_text())
for key in ('animated', 'animated30', 'still'):
    d = info[key]
    v = d.get('verification', {})
    msg = {
        'pkg': d['pkg'], 'bytes': d['pkg_bytes'], 'sha256': d['sha256'], 'title': d['title'], 'content_id': d['content_id'],
        'spec': d['spec'], 'files_in_gp4': d['files'], 'credit_fields': d['credit_fields'],
        'verification': {k: val for k, val in v.items() if k != 'param_sfo_after_extract'},
        'sfo_after_extract': v.get('param_sfo_after_extract'),
    }
    print('::notice title=' + key + ' package::' + enc(json.dumps(msg, indent=1, default=str)))
m = info['music']
print('::notice title=music::' + enc(json.dumps({k: m[k] for k in m if k != 'path'}, indent=1, default=str)))
print('::notice title=release::' + enc(json.dumps({'release': info['release'], 'inputs': info['inputs'], 'video': info['video']}, indent=1, default=str)))
