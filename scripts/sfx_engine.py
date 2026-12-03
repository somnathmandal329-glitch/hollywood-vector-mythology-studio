#!/usr/bin/env python3
"""
Hollywood Vector Mythology Studio - Procedural SFX Engine
==========================================================
Pure-code sound design with numpy + scipy.signal. ZERO background music:
every generator is a one-shot effect meant to be placed on a timeline
synced to scene events (whoosh on camera cut, splash on impact, ...).

CLI
---
  python sfx_engine.py demo out/                      # renders demo_mix.wav
  python sfx_engine.py plan sfx_plan.json out/        # renders sfx_mix.wav
  python sfx_engine.py test                           # runs self-tests

sfx_plan.json format:
  {"duration": 8.0,
   "events": [{"t": 2.9, "name": "whoosh", "params": {"dur": 0.5}}, ...]}
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np
from scipy import signal as sig
from scipy.io import wavfile

SR = 48000


# ----------------------------------------------------------------------------
# Core DSP helpers
# ----------------------------------------------------------------------------
def _t(dur):
    return np.arange(int(SR * dur)) / SR


def _norm(x, peak=0.89):
    m = np.max(np.abs(x)) + 1e-12
    return x * (peak / m)


def _fade(x, fin=0.005, fout=0.01):
    n = len(x)
    fi, fo = max(1, int(SR * fin)), max(1, int(SR * fout))
    env = np.ones(n)
    env[:fi] = np.linspace(0, 1, fi)
    env[-fo:] = np.linspace(1, 0, fo)
    return x * env


def _bandpass(x, lo, hi, order=4):
    sos = sig.butter(order, [lo, hi], btype="band", fs=SR, output="sos")
    return sig.sosfilt(sos, x)


def _lowpass(x, fc, order=4):
    sos = sig.butter(order, fc, btype="low", fs=SR, output="sos")
    return sig.sosfilt(sos, x)


def _noise(dur, seed=0):
    rng = np.random.default_rng(seed)
    return rng.standard_normal(int(SR * dur))


def _echo(x, delay=0.18, taps=4, decay=0.42):
    """Well echo: progressively decaying repeats (for roars/impacts)."""
    out = np.zeros(len(x) + int(SR * delay * taps))
    out[:len(x)] += x
    for i in range(1, taps + 1):
        off = int(SR * delay * i)
        out[off:off + len(x)] += x * (decay ** i)
    return out


def _env_adsr(n, a=0.01, d=0.1, s=0.6, r=0.2):
    a_n, d_n, r_n = int(SR * a), int(SR * d), int(SR * r)
    s_n = max(0, n - a_n - d_n - r_n)
    env = np.concatenate([
        np.linspace(0, 1, max(1, a_n)),
        np.linspace(1, s, max(1, d_n)),
        np.full(max(0, s_n), s),
        np.linspace(s, 0, max(1, r_n)),
    ])
    return env[:n] if len(env) >= n else np.pad(env, (0, n - len(env)))


def _pitch_sweep(f0, f1, dur, wave="saw"):
    t = _t(dur)
    f = f0 * (f1 / f0) ** (t / max(1e-6, dur))
    phase = 2 * np.pi * np.cumsum(f) / SR
    if wave == "saw":
        return 2 * ((phase / (2 * np.pi)) % 1.0) - 1
    if wave == "square":
        return np.sign(np.sin(phase))
    return np.sin(phase)


# ----------------------------------------------------------------------------
# SFX generators  (each returns float32 mono at SR)
# ----------------------------------------------------------------------------
def sfx_whoosh(dur=0.5, seed=1):
    """Airy doppler sweep: filtered noise with rising-falling band center."""
    x = _noise(dur, seed)
    t = _t(dur)
    center = 400 + 2600 * np.sin(np.pi * t / max(1e-6, dur))  # up then down
    out = np.zeros_like(x)
    hop = 512
    for i in range(0, len(x) - hop, hop):
        fc = float(np.mean(center[i:i + hop]))
        seg = x[i:i + hop]
        out[i:i + hop] = _bandpass(seg, max(80, fc * 0.5), min(9000, fc * 2))
    env = np.sin(np.pi * t / max(1e-6, dur)) ** 1.5
    return _norm(out * env, 0.5)


def sfx_roar(dur=1.6, seed=2, pitch=90):
    """Layered beast roar through a cavern well echo."""
    t = _t(dur)
    growl = _pitch_sweep(pitch * 1.3, pitch * 0.7, dur, "saw")
    growl = _lowpass(growl, 500)
    grit = _bandpass(_noise(dur, seed), 300, 2400) * 0.5
    formant = _bandpass(growl, 600, 1200)
    body = growl * 0.9 + grit * 0.4 + formant * 0.5
    env = _env_adsr(len(t), a=0.08, d=0.3, s=0.7, r=0.5)
    out = _echo(_norm(body * env, 0.8), delay=0.16, taps=5, decay=0.4)
    return _norm(out, 0.85)


def sfx_footstep(dur=0.22, seed=3, heavy=False):
    """Thump + dirt scatter; heavy=True for crocodile steps."""
    n = int(SR * dur)
    thump_f = 90 if heavy else 150
    t = _t(dur)
    thump = np.sin(2 * np.pi * thump_f * t * (1 + 3 * t)) * np.exp(-t * 30)
    scatter = _bandpass(_noise(dur, seed), 1200, 6500) * np.exp(-t * 45) * 0.4
    return _norm(thump + scatter, 0.55 if heavy else 0.4)


def sfx_splash(dur=0.9, seed=4):
    """Broadband burst + droplet patter tail."""
    burst = _noise(dur, seed)
    t = _t(dur)
    burst_env = np.exp(-t * 9)
    low = _lowpass(burst, 900) * burst_env
    hiss = _bandpass(burst, 2000, 9000) * np.exp(-t * 5) * 0.5
    drops = np.zeros_like(t)
    rng = np.random.default_rng(seed + 9)
    for _ in range(24):
        st = rng.uniform(0.1, dur * 0.8)
        idx = int(st * SR)
        dl = int(0.02 * SR)
        if idx + dl < len(drops):
            drops[idx:idx + dl] += np.sin(
                2 * np.pi * rng.uniform(800, 2400) * np.arange(dl) / SR
            ) * np.linspace(0.3, 0, dl)
    return _norm(low + hiss + drops, 0.7)


def sfx_rope_creak(dur=0.8, seed=5):
    """Sticky-slip friction creak (sawtooth chirps with jitter)."""
    rng = np.random.default_rng(seed)
    out = np.zeros(int(SR * dur))
    pos = 0
    while pos < len(out) - 64:
        slip = rng.uniform(0.03, 0.09)
        n = int(SR * slip)
        f = rng.uniform(180, 420)
        tt = np.arange(n) / SR
        seg = sig.sawtooth(2 * np.pi * f * (1 + 0.4 * rng.uniform(-1, 1)) * tt)
        seg *= np.hanning(n) * 0.6
        end = min(len(out), pos + n)
        out[pos:end] += seg[:end - pos]
        pos += n + int(SR * rng.uniform(0.01, 0.05))
    return _norm(_bandpass(out, 150, 2500), 0.45)


def sfx_fire_crackle(dur=3.0, seed=6):
    """Continuous campfire: brown-noise bed + random crackle pops."""
    rng = np.random.default_rng(seed)
    n = int(SR * dur)
    white = rng.standard_normal(n)
    brown = np.cumsum(white)
    brown -= np.linspace(brown[0], brown[-1], n)
    bed = _lowpass(brown, 700) / (np.max(np.abs(brown)) + 1e-9) * 0.4
    out = bed.copy()
    for _ in range(int(dur * 14)):
        st = rng.uniform(0, dur - 0.05)
        idx = int(st * SR)
        dl = int(SR * rng.uniform(0.004, 0.02))
        if idx + dl < n:
            pop = rng.standard_normal(dl) * np.exp(-np.arange(dl) / (SR * 0.004))
            out[idx:idx + dl] += pop * rng.uniform(0.2, 0.8)
    return _norm(out, 0.5)


def sfx_crickets(dur=3.0, seed=7):
    """Night crickets: 4.2 kHz chirp trains, phased pairs."""
    t = _t(dur)
    carrier = np.sin(2 * np.pi * 4200 * t)
    chirp_rate = 18
    gate = (np.sin(2 * np.pi * chirp_rate * t) > 0.4).astype(float)
    pulse = (np.sin(2 * np.pi * (chirp_rate * 24) * t) > 0).astype(float)
    out = carrier * gate * pulse
    t2 = _t(dur)
    out += np.sin(2 * np.pi * 3800 * t2) * \
        (np.sin(2 * np.pi * 15 * t2 + 1.3) > 0.5).astype(float) * 0.6
    return _norm(_bandpass(out, 2500, 6000), 0.28)


def sfx_bass_impact(dur=1.2, seed=8):
    """Cinematic sub drop + well echo (roar/collision/splash punctuation)."""
    t = _t(dur)
    f = 120 * np.exp(-t * 6) + 30
    phase = 2 * np.pi * np.cumsum(f) / SR
    body = np.sin(phase) * np.exp(-t * 4)
    crack = _bandpass(_noise(dur, seed), 1000, 5000) * np.exp(-t * 25) * 0.35
    out = _echo(_norm(body + crack, 0.8), delay=0.2, taps=4, decay=0.45)
    return _norm(out, 0.85)


def sfx_diya_breath(dur=0.6, seed=9):
    """Tiny flame flutter puff (for diya close-ups)."""
    x = _lowpass(_noise(dur, seed), 500)
    t = _t(dur)
    return _norm(x * np.sin(np.pi * t / dur), 0.18)


GENERATORS = {
    "whoosh": sfx_whoosh,
    "roar": sfx_roar,
    "footstep": sfx_footstep,
    "splash": sfx_splash,
    "rope_creak": sfx_rope_creak,
    "fire_crackle": sfx_fire_crackle,
    "crickets": sfx_crickets,
    "bass_impact": sfx_bass_impact,
    "diya_breath": sfx_diya_breath,
}


# ----------------------------------------------------------------------------
# Timeline mixing
# ----------------------------------------------------------------------------
def mix_timeline(events, duration, beds=None):
    """Place events on a zero BGM timeline. beds = [(name, t, dur)]."""
    n = int(SR * duration) + SR
    mix = np.zeros(n, dtype=np.float64)
    placed = []
    all_events = list(events)
    for (name, t0, dur) in (beds or []):
        all_events.append(dict(t=t0, name=name, params=dict(dur=dur)))
    for ev in all_events:
        name = ev["name"]
        if name not in GENERATORS:
            raise KeyError("unknown sfx: %s (have %s)" % (name, sorted(GENERATORS)))
        params = dict(ev.get("params", {}))
        gen = GENERATORS[name]
        dur = params.pop("dur", None)
        if dur is None:
            dur = dict(whoosh=0.5, roar=1.6, footstep=0.22, splash=0.9,
                       rope_creak=0.8, fire_crackle=3.0, crickets=3.0,
                       bass_impact=1.2, diya_breath=0.6)[name]
        seed = params.pop("seed", int(abs(hash((name, ev["t"]))) % 10000))
        clip = gen(dur=dur, seed=seed, **params) if _accepts_params(gen, params) \
            else gen(dur=dur, seed=seed)
        start = int(ev["t"] * SR)
        end = min(n, start + len(clip))
        if end > start:
            mix[start:end] += clip[:end - start]
        placed.append((ev["t"], name))
    mix = np.tanh(mix * 1.1) * 0.92           # soft clip bus, no BGM fade
    return mix.astype(np.float32), placed


def _accepts_params(gen, params):
    import inspect
    return all(p in inspect.signature(gen).parameters for p in params)


def write_wav(path, x):
    wavfile.write(path, SR, (np.clip(x, -1, 1) * 32767).astype(np.int16))


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def demo_plan():
    return dict(duration=8.0, events=[
        dict(t=0.6, name="crickets", params=dict(dur=3.0)),
        dict(t=2.9, name="whoosh", params=dict(dur=0.5)),
        dict(t=3.0, name="bass_impact", params=dict()),
        dict(t=3.05, name="splash", params=dict()),
        dict(t=4.4, name="footstep", params=dict()),
        dict(t=5.4, name="whoosh", params=dict(dur=0.4)),
        dict(t=6.0, name="roar", params=dict(dur=1.4)),
    ])


def main():
    ap = argparse.ArgumentParser(description="Procedural SFX (zero BGM)")
    ap.add_argument("cmd", choices=["demo", "plan", "test"])
    ap.add_argument("arg", nargs="?", default=None)
    ap.add_argument("out", nargs="?", default="out")
    args = ap.parse_args()

    if args.cmd == "demo":
        os.makedirs(args.out, exist_ok=True)
        plan = demo_plan()
        mix, placed = mix_timeline(plan["events"], plan["duration"])
        write_wav(os.path.join(args.out, "sfx_mix.wav"), mix)
        print("[sfx] demo mix -> %s/sfx_mix.wav  events: %s"
              % (args.out, placed))
    elif args.cmd == "plan":
        with open(args.arg) as f:
            plan = json.load(f)
        os.makedirs(args.out, exist_ok=True)
        mix, placed = mix_timeline(plan["events"], plan.get("duration", 10.0))
        write_wav(os.path.join(args.out, "sfx_mix.wav"), mix)
        print("[sfx] %d events -> %s/sfx_mix.wav" % (len(placed), args.out))
    else:
        ok = True
        for name, gen in GENERATORS.items():
            x = gen(dur=0.5, seed=1)
            peak = float(np.max(np.abs(x)))
            good = 0.05 < peak <= 1.0 and np.all(np.isfinite(x))
            ok &= good
            print("  %-13s dur=%.2fs peak=%.3f %s" %
                  (name, len(x) / SR, peak, "OK" if good else "FAIL"))
        x1 = sfx_whoosh(0.5, seed=1)
        x2 = sfx_whoosh(0.5, seed=1)
        det = bool(np.array_equal(x1, x2))
        ok &= det
        print("  determinism: %s" % ("OK" if det else "FAIL"))
        sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
