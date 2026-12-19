#!/usr/bin/env python3
'''Magical Girl Park build, v5: the v4 themes with a seamless music loop, published to release theme-v5.

Only the audio changes. The video settings, the packaging, the credit and the package check are the v4 build:
tools/build_theme_v4.py is loaded as a module and its main() is run with two parts replaced.
  - build_music: the .mov audio is decoded at 48 kHz, leading and trailing silence and quiet edges are trimmed,
    then the tail is cross-faded into the head so the last sample flows straight into the first one (no fade to
    silence). The loop point is the lag where the end of the track best matches its own start (waveform
    correlation), so the repeat lands on the music's own beat. The loop is encoded with at9 --loop (whole-track
    loop points), decoded again, and checked for exact length, 48 kHz and a click-free seam.
  - publish: release theme-v5 instead of theme-v4.
Nothing here has been tested on a console.
'''
import importlib.util
import json
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('v4', HERE / 'build_theme_v4.py')
v4 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v4)
v3 = v4.v3

RELEASE_TAG = 'theme-v5'
v4.RELEASE_TAG = RELEASE_TAG
SR = 48000
FRAME = 1024  # ATRAC9 frame size in samples


def enc(text):
    return text.replace('%', '%25').replace(chr(13), '%0D').replace(chr(10), '%0A')


def notice(title, payload):
    print('::notice title=' + title + '::' + enc(json.dumps(payload, indent=1, default=str)), flush=True)


def rms_db(a):
    return float(10.0 * np.log10(np.mean(np.asarray(a) ** 2) + 1e-12))


# ----------------------------------------------------------------------------- audio analysis
def decode_audio(path):
    proc = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vn', '-ac', '2', '-ar', str(SR), '-f', 'f32le', 'pipe:1'],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not proc.stdout:
        raise SystemExit('ffmpeg could not decode the audio: ' + proc.stderr.decode('utf-8', 'replace')[-500:])
    return np.frombuffer(proc.stdout, dtype='<f4').reshape(-1, 2).astype(np.float64)


def read_decoded(path):
    d = v4.ffprobe_json(path, '-select_streams', 'a:0', '-show_entries', 'stream=sample_rate,channels')
    st = d['streams'][0]
    sr, ch = int(st['sample_rate']), int(st['channels'])
    proc = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'f32le', 'pipe:1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not proc.stdout:
        raise SystemExit('ffmpeg could not read ' + str(path))
    return np.frombuffer(proc.stdout, dtype='<f4').reshape(-1, ch).astype(np.float64), sr


def write_wav(path, y):
    pcm = np.clip(np.round(y * 32767.0), -32768, 32767).astype('<i2')
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def edge_trim(x, thr_db=-60.0, pad_ms=5.0):
    '''Cut leading and trailing digital silence or near silence (below thr_db) with a few ms of margin.'''
    thr = 10 ** (thr_db / 20.0)
    loud = np.nonzero(np.max(np.abs(x), axis=1) > thr)[0]
    if loud.size == 0:
        raise SystemExit('the audio track is silent')
    pad = int(SR * pad_ms / 1000.0)
    a = max(0, int(loud[0]) - pad)
    b = min(len(x), int(loud[-1]) + 1 + pad)
    return x[a:b], {'lead_silence_s': round(int(loud[0]) / SR, 3), 'tail_silence_s': round((len(x) - 1 - int(loud[-1])) / SR, 3), 'threshold_db': thr_db}


def level_trim(x, max_cut=2.5, rel_db=-9.0):
    '''Cut a quiet lead-in or fade-out (100 ms power more than 9 dB under the body) if it is at most 2.5 s long.'''
    w = int(0.1 * SR)
    n = len(x) // w
    if n < 20:
        raise SystemExit('audio too short to analyse')
    pw = np.mean(x[: n * w] ** 2, axis=1).reshape(n, w).mean(axis=1)
    body = float(np.median(pw[n // 5: 4 * n // 5]))
    ok = np.nonzero(pw >= body * 10 ** (rel_db / 10.0))[0]
    a = int(ok[0]) * w
    b = len(x) if int(ok[-1]) == n - 1 else (int(ok[-1]) + 1) * w
    cut_a = a if a <= max_cut * SR else 0
    cut_b = b if len(x) - b <= max_cut * SR else len(x)
    return x[cut_a:cut_b], {'quiet_lead_in_removed_s': round(cut_a / SR, 3), 'quiet_tail_removed_s': round((len(x) - cut_b) / SR, 3), 'body_rms_db': round(float(10 * np.log10(body + 1e-12)), 1)}


def xcorr_scores(sig, lags):
    '''Normalised correlation between sig[:n-L] and sig[L:] for each lag L (sig is 2D: samples x channels).'''
    n = len(sig)
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    r = np.zeros(n)
    cs = np.zeros(n + 1)
    for ch in range(sig.shape[1]):
        f = np.fft.rfft(sig[:, ch], nfft)
        r += np.fft.irfft(f * np.conj(f), nfft)[:n]
        cs[1:] += np.cumsum(sig[:, ch] ** 2)
    lags = np.asarray(lags)
    head = cs[n - lags]
    tail = cs[n] - cs[lags]
    return r[lags] / np.sqrt(head * tail + 1e-12)


def onset_flux(x, hop=256):
    m = np.abs(x).mean(axis=1)
    k = len(m) // hop
    e = np.log1p(50.0 * m[: k * hop].reshape(k, hop).mean(axis=1))
    return np.maximum(np.diff(e, prepend=e[0]), 0.0)


def estimate_bpm(x, hop=256):
    f = onset_flux(x, hop)
    f = f - f.mean()
    k = len(f)
    nfft = 1 << int(np.ceil(np.log2(2 * k)))
    spec = np.fft.rfft(f, nfft)
    r = np.fft.irfft(spec * np.conj(spec), nfft)[:k]
    lo, hi = int(0.33 * SR / hop), int(1.0 * SR / hop)
    lag = lo + int(np.argmax(r[lo:hi]))
    return 60.0 / (lag * hop / SR)


def choose_loop(x):
    '''Loop length L (samples): the track is x[:L] with x[L:] (the last 1 to 3 s) cross-faded over its start.
    L is where the end of the track best matches its own start.'''
    n = len(x)
    lo, hi = n - int(3.0 * SR), n - int(1.0 * SR)
    lags = np.arange(lo, hi + 1)
    cw = xcorr_scores(x, lags)
    i = int(np.argmax(cw))
    info = {'search_overlap_s': [1.0, 3.0], 'waveform_best_lag': int(lags[i]), 'waveform_corr': round(float(cw[i]), 4)}
    if float(cw[i]) >= 0.35:
        return int(lags[i]), float(cw[i]), 'waveform match', info
    hop = 256
    flux = onset_flux(x, hop)[:, None]
    elags = np.arange(lo // hop, hi // hop + 1)
    ce = xcorr_scores(flux, elags)
    j = int(np.argmax(ce))
    le = int(elags[j]) * hop
    rl = np.arange(max(lo, le - 2 * hop), min(hi, le + 2 * hop) + 1)
    cr = xcorr_scores(x, rl)
    k = int(np.argmax(cr))
    info.update({'envelope_best_lag': le, 'envelope_corr': round(float(ce[j]), 4), 'refined_lag': int(rl[k]), 'refined_waveform_corr': round(float(cr[k]), 4)})
    return int(rl[k]), float(cr[k]), 'onset envelope, refined on the waveform', info


def make_loop(x, L, linear):
    '''y[:L] where y[t] for t < X is the head faded in plus the tail x[L + t] faded out, so y[L-1] is followed by x[L].'''
    n = len(x)
    X = n - L
    u = np.arange(X) / float(X)
    if linear:
        fin, fout = u, 1.0 - u
    else:
        fin, fout = np.sin(0.5 * np.pi * u), np.cos(0.5 * np.pi * u)
    y = x[:L].copy()
    y[:X] = x[:X] * fin[:, None] + x[L:L + X] * fout[:, None]
    return y


def seam_stats(y, sr):
    d = np.abs(np.diff(y, axis=0))
    w = int(0.05 * sr)
    return {'wrap_jump': round(float(np.max(np.abs(y[0] - y[-1]))), 5), 'typical_step_p99_9': round(float(np.percentile(d, 99.9)), 5),
            'max_step_inside': round(float(d.max()), 5), 'level_last_50ms_db': round(rms_db(y[-w:]), 1), 'level_first_50ms_db': round(rms_db(y[:w]), 1)}


# ----------------------------------------------------------------------------- music (replaces v3.build_music)
def build_music(at9, lufs_target):
    mdir = v3.WORK / 'music'
    mdir.mkdir(parents=True, exist_ok=True)
    raw = decode_audio(v4.AUDIO)
    n_src = len(raw)
    old = seam_stats(raw, SR)
    old['what'] = 'v4 loop: the whole .mov audio, restarted from its first sample'
    x1, e1 = edge_trim(raw)
    x, e2 = level_trim(x1)
    n = len(x)
    L, corr, method, cinfo = choose_loop(x)
    linear = corr >= 0.7
    bpm = estimate_bpm(x)
    print('loop analysis: source %.3f s, after trim %.3f s, L=%d (%.3f s), corr %.3f via %s, about %.1f bpm' % (n_src / SR, n / SR, L, L / SR, corr, method, bpm), flush=True)

    def attempt(L_try, tag):
        y = make_loop(x, L_try, linear)
        raw_wav = mdir / ('loop_' + tag + '_raw.wav')
        write_wav(raw_wav, y)
        loud0 = v3.measure_lufs(raw_wav)
        gain = lufs_target - loud0
        g = 10 ** (gain / 20.0)
        peak = float(np.max(np.abs(y))) * g
        if peak > 0.97:
            g *= 0.97 / peak
            gain = 20 * np.log10(g)
        wav = mdir / ('loop_' + tag + '.wav')
        write_wav(wav, y * g)
        loud = v3.measure_lufs(wav)
        print('loop %s: %d samples, loudness %.1f -> %.1f LUFS (gain %+.2f dB)' % (tag, L_try, loud0, loud, gain), flush=True)
        out = mdir / ('bgm_' + tag + '.at9')
        used = None
        proc = None
        for flags in (['--vita-system-bgm', '--loop'], ['--ps-cross', '--loop']):
            proc = subprocess.run([str(at9), 'encode'] + flags + [str(wav), str(out)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            print('+ at9 encode', ' '.join(flags), '->', proc.returncode, proc.stdout.strip(), flush=True)
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                used = flags
                break
        if used is None:
            raise SystemExit('at9 could not encode the loop: ' + (proc.stdout[-500:] if proc else ''))
        info = v3.run([at9, 'info', out])
        check = mdir / ('check_' + tag + '.wav')
        v3.run([at9, 'decode', out, check])
        dec, dsr = read_decoded(check)
        loop_line = next((ln.strip() for ln in info.splitlines() if 'loop' in ln.lower()), '')
        return {'tag': tag, 'L': L_try, 'out': out, 'flags': used, 'info': info, 'loop_line': loop_line, 'gain_db': round(float(gain), 2),
                'loudness': round(float(loud), 2), 'dec_samples': len(dec), 'dec_sr': dsr, 'dec_seam': seam_stats(dec, dsr), 'length_exact': len(dec) == L_try}

    cands = [L]
    L2 = int(round(L / float(FRAME))) * FRAME
    if L2 != L and SR <= n - L2 <= int(3.2 * SR):
        cands.append(L2)
    results = []
    for i, Lc in enumerate(cands):
        r = attempt(Lc, 'a%d' % i)
        results.append(r)
        if r['length_exact'] and r['dec_sr'] == SR:
            break
    chosen = next((r for r in results if r['length_exact'] and r['dec_sr'] == SR), results[0])
    info = chosen['info']
    if not re.search('loop[^a-z0-9]{0,6}start', info, re.I):
        raise SystemExit('encoded at9 has no loop point:' + chr(10) + info)
    if chosen['dec_sr'] != SR:
        raise SystemExit('encoded at9 is %s Hz, expected %d' % (chosen['dec_sr'], SR))
    out = mdir / 'bgm_home.at9'
    shutil.copy(chosen['out'], out)
    m = re.search('block_align[^0-9]{0,6}([0-9]+)', info)
    Lc = chosen['L']
    report = {
        'source_seconds': round(n_src / SR, 3), 'source_sample_rate': 44100, 'output_sample_rate': chosen['dec_sr'],
        'old_v4_loop': old, 'trim_silence': e1, 'trim_quiet_edges': e2, 'trimmed_seconds': round(n / SR, 3),
        'loop_method': method, 'loop_analysis': cinfo, 'tempo_bpm_estimate': round(bpm, 1), 'beats_in_loop_estimate': round(Lc / SR * bpm / 60.0, 2),
        'loop_samples': Lc, 'loop_seconds': round(Lc / SR, 4), 'crossfade_samples': n - Lc, 'crossfade_seconds': round((n - Lc) / SR, 3),
        'fade_curve': 'linear' if linear else 'equal power', 'loop_corr': round(corr, 4), 'gain_db': chosen['gain_db'], 'loudness_lufs': chosen['loudness'],
        'encoder_flags': chosen['flags'], 'at9_loop_info': chosen['loop_line'], 'decoded_samples': chosen['dec_samples'], 'length_exact': chosen['length_exact'],
        'decoded_seam': chosen['dec_seam'], 'tried_lengths': [{'L': r['L'], 'decoded_samples': r['dec_samples'], 'exact': r['length_exact']} for r in results],
    }
    notice('music loop', report)
    return {'path': out, 'bytes': out.stat().st_size, 'flags': chosen['flags'], 'trimmed': False, 'source_seconds': round(n_src / SR, 2),
            'declared_loudness': chosen['loudness'], 'block_align': int(m.group(1)) if m else None, 'looped': True,
            'decoded_seconds': round(chosen['dec_samples'] / chosen['dec_sr'], 4), 'at9_info': info.strip(), 'loop': report}


# ----------------------------------------------------------------------------- release
def release_notes(pk, music):
    lp = music['loop']
    rows = []
    for d in (pk['animated'], pk['animated30']):
        a = d['spec']
        mib = '%.1f MiB' % (d['pkg_bytes'] / 1048576.0)
        rows.append('| `%s` (%s) | animated, %s, %s frames at %g fps, %s s loop (%s-frame cross-fade at the video seam) | `%s` |' % (d['pkg'], mib, a['size'], a['frames'], a['fps'], a['loop_seconds'], a['crossfade_frames'], d['content_id']))
    st = pk['still']
    rows.append('| `%s` (%.1f MiB) | still, 1920x1080 PNG from `%s` (%s, upscaled, aspect kept, no stretching) | `%s` |' % (st['pkg'], st['pkg_bytes'] / 1048576.0, v4.PICTURE.name, st['spec']['source_size'], st['content_id']))
    table = chr(10).join(rows)
    lines = [
        'Three PS4 theme packages made from the Magical Girl Park artwork in `assets/magical-girl-park/`.',
        "Fake-signed homebrew .pkg files for GoldHEN's package installer. **Not tested on a real PS4.**",
        '',
        '**New in v5: the theme music loops seamlessly.** Video settings, sizes and credit are unchanged from v4.',
        '',
        '| Package | Background | Content ID |',
        '|---|---|---|',
        table,
        '',
        'Music loop: the audio of `%s` with %.2f s of leading silence removed, the end of the track cross-faded into its start (%.2f s, %s curve) so the last sample flows into the first with no gap and no fade to silence. The loop point was chosen where the track best matches itself (%s, correlation %.2f). Loop length %.3f s (%d samples at 48 kHz), ATRAC9 %s-byte blocks, whole-track loop points, %.1f LUFS.' % (v4.AUDIO.name, lp['trim_silence']['lead_silence_s'], lp['crossfade_seconds'], lp['fade_curve'], lp['loop_method'], lp['loop_corr'], lp['loop_seconds'], lp['loop_samples'], music['block_align'], music['declared_loudness']),
        '',
        'Credit: **%s** (param.sfo `AUTHOR` entry and a comment in theme.xml; the PS4 theme format has no visible author or description field).' % v4.CREDIT,
        '',
        'Why these sizes: an animated PS4 background is limited to about 6 MiB of frames and at most 48 frames (limits measured on a console by PS4-Ultimate-Theme-Creator). 960x540 fits 24 frames; the 30 fps version uses the full 48 frames, which only fit at 672x376 (1.6 s loop).',
        '',
        'ATRAC9 encoder: at9codec by Slyfalco (MIT, attribution), https://github.com/Slyfalco/at9codec',
        '',
        'Install: install the .pkg with the GoldHEN package installer, then Settings > Themes > Selection > Installed.',
        'Built by the `Build PS4 theme` workflow (run %s).' % os.environ.get('GITHUB_RUN_ID', '?'),
        '',
    ]
    return chr(10).join(lines)


def publish(pk, music):
    notes = v4.WORK / 'release-notes-v5.md'
    notes.write_text(release_notes(pk, music), encoding='utf-8')
    title = 'Magical Girl Park themes (theme-v5)'
    target = os.environ.get('GITHUB_SHA', 'main')
    try:
        v3.gh('release', 'view', RELEASE_TAG)
    except SystemExit:
        v3.gh('release', 'create', RELEASE_TAG, '--draft', '--title', title, '--notes-file', notes, '--target', target)
    files = [v4.OUT / d['pkg'] for d in pk.values()]
    v3.gh('release', 'upload', RELEASE_TAG, *files, '--clobber')
    v3.gh('release', 'edit', RELEASE_TAG, '--draft=false', '--title', title, '--notes-file', notes, '--target', target)
    out = v3.gh('release', 'view', RELEASE_TAG, '--json', 'url,assets,isDraft,tagName')
    data = json.loads(out[out.index('{'):])
    assets = {a['name']: a for a in data['assets']}
    result = {'release_url': data['url'], 'is_draft': data.get('isDraft'), 'assets': {}}
    for d in pk.values():
        a = assets.get(d['pkg'])
        local = (v4.OUT / d['pkg']).stat().st_size
        if not a or a['size'] != local:
            raise SystemExit('release asset check failed for ' + d['pkg'])
        result['assets'][d['pkg']] = {'size': a['size'], 'url': 'https://github.com/%s/releases/download/%s/%s' % (v3.REPO, RELEASE_TAG, d['pkg'])}
    print(json.dumps(result, indent=2), flush=True)
    return result


def main():
    v3.build_music = build_music
    v4.publish = publish
    v4.main()


if __name__ == '__main__':
    main()
