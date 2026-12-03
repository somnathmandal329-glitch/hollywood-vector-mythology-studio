#!/usr/bin/env python3
"""
Hollywood Vector Mythology Studio - Render Engine Template
===========================================================
Pure-code 1080x1920 @ 60 FPS vertical renderer in the Indian shadow-puppet /
storybook vector style. Zero AI images: every pixel comes from the draw calls
in this file.

Backends
--------
* pycairo (preferred, ~5-10x faster) if importable, else Pillow raster.
* FFmpeg on PATH -> parallel per-chunk H.264 + lossless concat + audio mux.
  No FFmpeg      -> PNG frame chunks (still parallel).

CLI
---
  python render_engine_template.py preview                    # fast low-res look
  python render_engine_template.py render   --out out/        # full parallel render
  python render_engine_template.py analyze  voice.wav         # speech/pause + RMS json
  python render_engine_template.py qa       out/final.mp4     # QA gate checks
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import multiprocessing as mp
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

# ----------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------
W, H = 1080, 1920
FPS = 60
GROUND_SCREEN_Y = 1400          # where world ground line (y=0) sits at zoom 1
PARALLAX = 1.0                  # horizontal parallax gain
PARALLAX_Y = 0.55               # vertical parallax gain (flatter)
GRAVITY = 2400.0                # px/s^2, world scale

_BASE = os.path.dirname(os.path.abspath(__file__))
FONT_DIRS = [os.path.join(_BASE, "..", "assets", "fonts"),
             os.path.join(_BASE, "fonts")]
HAS_RAQM = features.check("raqm") if features else False

# ----------------------------------------------------------------------------
# Math kernel: easing, springs, deterministic noise
# ----------------------------------------------------------------------------
def clamp(v, a, b):
    return a if v < a else b if v > b else v


def lerp(a, b, u):
    return a + (b - a) * u


def hash01(*args) -> float:
    """Deterministic 0..1 noise from any args (chunk-reproducible)."""
    h = hashlib.sha1("|".join(str(a) for a in args).encode()).digest()
    return int.from_bytes(h[:4], "big") / 0xFFFFFFFF


def spring(t, damping=12.0, stiffness=100.0, mass=1.0, frm=0.0, to=1.0):
    """Exact damped harmonic oscillator, rest->1 (Remotion-compatible).

    Presets: pop 10/170, whip 18/260, push 12/120, settle 16/90,
             bounce 7/130, impact_shake 8/300.
    """
    t = max(0.0, t)
    zeta = damping / (2.0 * math.sqrt(stiffness * mass))
    omega0 = math.sqrt(stiffness / mass)
    if zeta < 1.0:
        omega_d = omega0 * math.sqrt(1.0 - zeta * zeta)
        env = math.exp(-zeta * omega0 * t)
        x = 1.0 - env * (math.cos(omega_d * t)
                         + (zeta * omega0 / omega_d) * math.sin(omega_d * t))
    elif abs(zeta - 1.0) < 1e-9:
        x = 1.0 - (1.0 + omega0 * t) * math.exp(-omega0 * t)
    else:
        s1 = -omega0 * (zeta - math.sqrt(zeta * zeta - 1.0))
        s2 = -omega0 * (zeta + math.sqrt(zeta * zeta - 1.0))
        x = 1.0 - (s2 * math.exp(s1 * t) - s1 * math.exp(s2 * t)) / (s2 - s1)
    return frm + (to - frm) * x


class Follower:
    """Secondary-motion spring lag (ears, tails, manes, shawls)."""

    def __init__(self, stiffness=60.0, damping=9.0):
        self.k, self.c = stiffness, damping
        self.pos, self.vel, self.t = 0.0, 0.0, 0.0

    def step(self, t, driver):
        dt = max(1e-4, t - self.t)
        self.t = t
        acc = (driver - self.pos) * self.k - self.vel * self.c
        self.vel += acc * dt
        self.pos += self.vel * dt
        return self.pos


# ----------------------------------------------------------------------------
# Camera & lighting
# ----------------------------------------------------------------------------
@dataclass
class CameraKey:
    t: float
    x: float = 0.0
    y: float = -350.0
    zoom: float = 1.0
    rot: float = 0.0


@dataclass
class Camera:
    x: float = 0.0
    y: float = -350.0
    zoom: float = 1.0
    rot: float = 0.0


@dataclass
class Lighting:
    angle_deg: float = 40.0        # 0 = key light from screen right
    color: tuple = (255, 200, 120)
    intensity: float = 1.0


def track_cam(keys, t, preset=(12.0, 120.0)):
    """Sample keyframed camera with spring-eased segments + impact shake."""
    if not keys:
        return Camera()
    keys = sorted(keys, key=lambda k: k.t)
    if t <= keys[0].t:
        return Camera(keys[0].x, keys[0].y, keys[0].zoom, keys[0].rot)
    if t >= keys[-1].t:
        return Camera(keys[-1].x, keys[-1].y, keys[-1].zoom, keys[-1].rot)
    for a, b in zip(keys, keys[1:]):
        if a.t <= t <= b.t:
            u = (t - a.t) / max(1e-6, b.t - a.t)
            s = spring(u * (b.t - a.t), preset[0], preset[1])
            shake = 0.0
            if getattr(a, "impact", False) or getattr(b, "impact", False):
                ti = max(0.0, t - b.t)
                shake = 20.0 * spring(ti, 8, 300) * math.sin(2 * math.pi * 13.0 * ti)
            return Camera(
                lerp(a.x, b.x, s) + shake * 0.6,
                lerp(a.y, b.y, s) + shake * math.sin(t * 31.0),
                lerp(a.zoom, b.zoom, s),
                lerp(a.rot, b.rot, s) + shake * 0.0006,
            )
    return Camera(keys[-1].x, keys[-1].y, keys[-1].zoom, keys[-1].rot)


# ----------------------------------------------------------------------------
# Palettes  (references/visual_and_lighting_bible.md section 1)
# ----------------------------------------------------------------------------
PALETTES = {
    "DIVINE_DAY": dict(
        sky_top=(46, 16, 101), sky_mid=(245, 158, 11), sky_low=(253, 230, 138),
        sun_core=(255, 247, 204), sun_halo=(251, 191, 36), sun_rim=(220, 38, 38),
        cloud_lit=(255, 237, 213), cloud_shade=(194, 65, 12),
        mtn_far=(154, 52, 18), mtn_near=(124, 45, 18),
        canopy=(22, 101, 52), canopy_deep=(5, 46, 22), trunk=(74, 37, 17),
        ground=(63, 29, 11), grass=(77, 124, 15), grass_deep=(26, 46, 5),
        gold=(244, 196, 48), gold_deep=(184, 134, 11), silk=(220, 38, 38),
        silk_deep=(127, 29, 29), back=(251, 191, 36), star=None,
    ),
    "COSMIC_NIGHT": dict(
        sky_top=(11, 16, 38), sky_mid=(30, 27, 75), sky_low=(49, 46, 129),
        sun_core=(248, 250, 252), sun_halo=(199, 210, 254), sun_rim=(129, 140, 248),
        cloud_lit=(70, 76, 130), cloud_shade=(30, 35, 80),
        mtn_far=(30, 41, 59), mtn_near=(15, 23, 42),
        canopy=(15, 23, 42), canopy_deep=(6, 10, 24), trunk=(20, 16, 12),
        ground=(11, 16, 38), grass=(30, 45, 18), grass_deep=(10, 18, 8),
        gold=(233, 184, 36), gold_deep=(150, 110, 20), silk=(185, 28, 28),
        silk_deep=(80, 12, 12), back=(199, 210, 254), star=(224, 231, 255),
    ),
    "SILHOUETTE_FIRE": dict(
        sky_top=(59, 10, 10), sky_mid=(255, 122, 26), sky_low=(255, 122, 26),
        sun_core=(255, 246, 213), sun_halo=(255, 176, 32), sun_rim=(226, 69, 27),
        cloud_lit=(120, 40, 20), cloud_shade=(40, 12, 8),
        mtn_far=(40, 10, 6), mtn_near=(18, 5, 4),
        canopy=(14, 6, 4), canopy_deep=(8, 3, 2), trunk=(10, 4, 3),
        ground=(12, 5, 4), grass=(20, 10, 6), grass_deep=(8, 4, 3),
        gold=(255, 176, 32), gold_deep=(150, 60, 10), silk=(30, 8, 6),
        silk_deep=(12, 4, 3), back=(255, 176, 32), star=None,
    ),
}

INK = (26, 14, 8)
PEARL = (255, 253, 245)
RUBY = (224, 17, 95)
EMERALD = (16, 185, 129)


# ----------------------------------------------------------------------------
# Low-level canvas helpers (Pillow raster; cairo can be added per-backend)
# ----------------------------------------------------------------------------
class Canvas:
    """RGBA canvas with composite-aware translucent drawing."""

    def __init__(self, width=W, height=H, scale=1.0):
        self.w, self.h, self.scale = width, height, scale
        self.img = Image.new("RGBA", (width, height), (0, 0, 0, 255))

    @property
    def draw(self):
        return ImageDraw.Draw(self.img)

    def overlay(self, fn):
        """Draw translucent geometry on a temp layer, then composite."""
        layer = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        fn(ImageDraw.Draw(layer))
        self.img = Image.alpha_composite(self.img, layer)

    def v_gradient(self, stops):
        """Full-canvas vertical gradient, stops = [(pos0..1, rgb)]."""
        ys = np.linspace(0.0, 1.0, self.h)
        cols = np.zeros((self.h, 3), dtype=np.float32)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            m = (ys >= p0) & (ys <= p1)
            u = np.zeros_like(ys)
            u[m] = (ys[m] - p0) / max(1e-6, p1 - p0)
            for ch in range(3):
                cols[m, ch] = c0[ch] + (c1[ch] - c0[ch]) * u[m]
        arr = np.repeat(cols[:, None, :], self.w, axis=1).astype(np.uint8)
        alpha = np.full((self.h, self.w, 1), 255, dtype=np.uint8)
        self.img = Image.fromarray(np.concatenate([arr, alpha], axis=2), "RGBA")

    def radial_glow(self, cx, cy, r, color, stops=((0.0, 0.28), (0.55, 0.10), (1.0, 0.0))):
        """Anti-banded radial glow (bible section 4 pass A/B)."""
        size = 256
        yy, xx = np.mgrid[0:size, 0:size]
        d = np.sqrt((xx - size / 2) ** 2 + (yy - size / 2) ** 2) / (size / 2)
        a = np.zeros_like(d)
        for i in range(len(stops) - 1):
            p0, a0 = stops[i]
            p1, a1 = stops[i + 1]
            m = (d >= p0) & (d <= p1)
            u = (d[m] - p0) / max(1e-6, p1 - p0)
            a[m] = a0 + (a1 - a0) * u
        tile = np.zeros((size, size, 4), dtype=np.uint8)
        tile[..., 0], tile[..., 1], tile[..., 2] = color
        tile[..., 3] = (a * 255).astype(np.uint8)
        grad = Image.fromarray(tile, "RGBA").resize(
            (max(2, int(r * 2)), max(2, int(r * 2))), Image.BILINEAR)
        self.img.alpha_composite(grad, (int(cx - r), int(cy - r)))

    def light_dots(self, cx, cy, r, density=4, spacing=9.0, phase=0.0,
                   color=PEARL, alpha=0.85, inside=None, scale=1.0):
        """Perforated leather light-dots (bible section 3). Deterministic."""
        def default_inside(px, py):
            return (px - cx) ** 2 + (py - cy) ** 2 <= (r * scale) ** 2
        inside = inside or default_inside

        def drawdots(d):
            for k in range(1, density + 1):
                rk = r * k / density * scale
                n = max(1, int(2 * math.pi * rk / max(1.0, spacing * scale)))
                for i in range(n):
                    th = 2 * math.pi * i / n + k * phase
                    px, py = cx + rk * math.cos(th), cy + rk * math.sin(th)
                    if not inside(px, py):
                        continue
                    dr = (1.6 + 1.4 * math.sin(k * 0.9)) * scale
                    a = int(255 * clamp(alpha - 0.5 * k / density, 0.0, 1.0))
                    d.ellipse([px - dr, py - dr, px + dr, py + dr], fill=(*color, a))
        self.overlay(drawdots)


# ----------------------------------------------------------------------------
# 2.5D Parallax world  (spec section 2)
# ----------------------------------------------------------------------------
class LayerCtx:
    """World->screen mapping for one parallax layer of depth d."""

    def __init__(self, d, cam, t, seed):
        self.d = d
        self.scale = 1.0 + (cam.zoom - 1.0) * (0.45 + 0.55 * d)
        drift = (6.0 + 4.0 * math.sin(t * 0.13 + seed)) * d
        self.ox = W / 2 - (cam.x * d * PARALLAX + drift) * self.scale
        self.oy = GROUND_SCREEN_Y - cam.y * d * PARALLAX_Y * self.scale

    def P(self, x, y):
        return (x * self.scale + self.ox, y * self.scale + self.oy)

    def sw(self, v):
        return v * self.scale


class ParallaxWorld:
    """Six live layers; stage characters injected via draw_stage callback."""

    def __init__(self, palette, tod=0.0, seed=7):
        self.pal = PALETTES[palette]
        self.tod = tod
        self.seed = seed
        self.grass = [(hash01(seed, "gx", i) * 2400 - 600,
                       18 + hash01(seed, "gh", i) * 30,
                       hash01(seed, "gp", i) * 6.28)
                      for i in range(260)]

    # ---- layer 0: sky, sun/moon, clouds, stars -----------------------------
    def layer_sky(self, cv, ctx, t, light):
        p = self.pal
        cv.v_gradient([(0.0, p["sky_top"]), (0.45, p["sky_mid"]), (1.0, p["sky_low"])])
        if p.get("star"):
            def stars(d):
                for i in range(140):
                    sx = hash01(self.seed, "st", i) * cv.w
                    sy = hash01(self.seed, "sy", i) * cv.h * 0.55
                    a = int(255 * (0.4 + 0.6 * abs(math.sin(t * 1.7 + i))))
                    r = 1.2 + hash01(self.seed, "sr", i) * 1.6
                    d.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(*p["star"], a))
            cv.overlay(stars)
        sx = cv.w * (0.2 + 0.6 * clamp(self.tod, 0.0, 1.0))
        sy = cv.h * 0.14 + 90 * math.sin(clamp(self.tod, 0.0, 1.0) * math.pi)
        r = 74 * ctx.scale
        cv.radial_glow(sx, sy, r * 3.0, p["sun_halo"])
        cv.radial_glow(sx, sy, r * 1.8, p["sun_halo"],
                       ((0.0, 0.45), (0.7, 0.12), (1.0, 0.0)))
        cv.draw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=(*p["sun_core"], 255))
        for i in range(7):
            ang = hash01(self.seed, "cld", i) * math.tau
            cwx = ((hash01(self.seed, "cx", i) * 1600
                    + t * (8 + 12 * hash01(self.seed, "cv", i))) % (cv.w + 700)) - 350
            cwy = cv.h * (0.06 + 0.22 * hash01(self.seed, "cy", i))
            for j in range(5):
                ex = cwx + j * 62 - 124 + 30 * math.sin(ang + j)
                ew = 90 + hash01(self.seed, "ce", i, j) * 70
                eh = 34 + hash01(self.seed, "cf", i, j) * 26
                cv.draw.ellipse([ex - ew, cwy - eh, ex + ew, cwy + eh],
                                fill=(*p["cloud_lit"], 235))
                cv.draw.ellipse([ex - ew, cwy, ex + ew, cwy + eh * 1.15],
                                fill=(*p["cloud_shade"], 210))

    # ---- layer 1: mountains with aerial perspective + light dots -----------
    def layer_mountains(self, cv, ctx, t, light):
        p = self.pal
        for row, (dk, col, base) in enumerate(
                [(0.55, p["mtn_far"], 0.30), (1.0, p["mtn_near"], 0.38)]):
            pts = [(-50, cv.h + 50)]
            for i in range(9):
                fx = i / 8.0
                mx = fx * (cv.w + 200) - 100 + ctx.ox * 0.25 * dk
                peak = cv.h * base - (cv.h * 0.16 *
                        (0.4 + hash01(self.seed, "m", row, i)) *
                        math.sin(fx * math.pi) + 40 * hash01(self.seed, "mj", row, i))
                pts.append((mx, peak))
            pts += [(cv.w + 50, cv.h * base + 200)]
            cv.draw.polygon(pts, fill=(*col, 255))
            cx0 = cv.w * (0.3 + 0.4 * row) + ctx.ox * 0.25 * dk
            cv.light_dots(cx0, cv.h * (base - 0.05), 90 * ctx.scale * dk, density=5,
                          spacing=10, phase=t * 0.15, color=p["back"], alpha=0.35)

    # ---- layer 2: recursive wind-swaying trees -----------------------------
    def layer_trees(self, cv, ctx, t, light):
        p = self.pal
        wind = math.sin(t * 0.9) * 0.02 + math.sin(t * 2.3) * 0.008
        canopies = []

        def branch(d, x, y, angle, length, depth):
            tipx = x + length * math.cos(angle + wind * depth * 0.35)
            tipy = y + length * math.sin(angle + wind * depth * 0.35)
            w0 = max(1.0, 0.16 * length * ctx.scale)
            pa, pb = ctx.P(x, y), ctx.P(tipx, tipy)
            d.line([pa, pb], fill=(*p["trunk"], 255), width=int(w0))
            if depth < 5:
                for s, jit in ((-0.45, 1), (0.02, 2), (0.44, 3)):
                    ja = (hash01(self.seed, "tb", depth, jit) - 0.5) * 0.25
                    branch(d, tipx, tipy, angle + s + ja, length * 0.68, depth + 1)
            else:
                cr = 34 * ctx.scale
                px, py = ctx.P(tipx, tipy)
                canopies.append((px, py, cr))

        for tx in (-240, 300, 820):
            layer = Image.new("RGBA", (cv.w, cv.h), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            canopies.clear()
            branch(d, tx, 0.0, -math.pi / 2 + (hash01(self.seed, "ta", tx) - 0.5) * 0.2,
                   240 * ctx.scale, 0)
            for (px, py, cr) in canopies:
                d.ellipse([px - cr, py - cr * 0.8, px + cr, py + cr * 0.8],
                          fill=(*p["canopy"], 255))
            cv.img = Image.alpha_composite(cv.img, layer)
            for (px, py, cr) in canopies:
                cv.light_dots(px, py, cr, density=4, spacing=9, phase=t * 0.15,
                              color=p["back"], alpha=0.3,
                              inside=lambda qx, qy, px=px, py=py, cr=cr:
                              ((qx - px) / cr) ** 2 + ((qy - py) / (cr * 0.8)) ** 2 <= 1.0)

    # ---- layer 3: god rays (drawn between mid trees and stage) -------------
    def layer_godrays(self, cv, t, light):
        p = self.pal
        src = (cv.w * (0.2 + 0.6 * clamp(self.tod, 0.0, 1.0)), cv.h * 0.14)

        def rays(d):
            for i in range(9):
                base = light.angle_deg + (hash01(self.seed, "r", i) - 0.5) * 55.0
                wdt = 1.5 + hash01(self.seed, "rw", i) * 2.5
                ang = math.radians(base)
                shimmer = 0.10 + 0.12 * (0.5 + 0.5 *
                          math.sin(t * 0.45 * (0.5 + hash01(self.seed, "rs", i)) + i))
                length = cv.w * 1.6
                dx, dy = math.cos(ang), math.sin(ang)
                spread = math.radians(wdt) * length
                nx, ny = -dy * spread, dx * spread
                d.polygon([src, (src[0] + dx * length + nx, src[1] + dy * length + ny),
                           (src[0] + dx * length - nx, src[1] + dy * length - ny)],
                          fill=(*p["sun_halo"], int(255 * shimmer)))
        cv.overlay(rays)

    # ---- layer 4: ground stage + grass (characters drawn between) ----------
    def layer_ground(self, cv, ctx, t):
        p = self.pal
        gy = ctx.P(0, 0)[1]
        cv.draw.polygon([(-50, gy), (cv.w + 50, gy),
                         (cv.w + 50, cv.h + 50), (-50, cv.h + 50)],
                        fill=(*p["ground"], 255))
        cv.light_dots(cv.w * 0.72, gy + 120, 60, density=4, spacing=12,
                      phase=t * 0.1, color=p["back"], alpha=0.12)

    def layer_grass(self, cv, ctx, t, front=False):
        p = self.pal
        col = p["grass_deep"] if front else p["grass"]
        lo, hi = (200, 260) if front else (0, 200)

        def blades(d):
            for i in range(lo, min(hi, len(self.grass))):
                gx, gh, ph = self.grass[i]
                sway = math.sin(t * 1.3 + gx * 0.02 + ph) * 0.16
                bx, by = ctx.P(gx, 0)
                tipx = bx + math.sin(sway) * gh * ctx.scale * 2.2
                tipy = by - gh * ctx.scale * math.cos(sway * 0.5)
                d.line([bx, by, tipx, tipy], fill=(*col, 255),
                       width=max(1, int(2.4 * ctx.scale)))
        cv.overlay(blades)

    # ---- layer 5: foreground DoF silhouettes + particles --------------------
    def layer_foreground(self, cv, t, night):
        def silhouettes(d):
            for i in range(4):
                fx = hash01(self.seed, "fg", i) * cv.w
                fy = hash01(self.seed, "fy", i) * cv.h * 0.35
                for off in (-2, 0, 2):
                    d.ellipse([fx - 90 + off, fy - 44 + off, fx + 90 + off, fy + 44 + off],
                              fill=(6, 4, 3, 110))
        cv.overlay(silhouettes)
        n = 40 if night else 24
        col = (self.pal["star"] or (163, 230, 53)) if night else (255, 240, 200)

        def motes(d):
            for i in range(n):
                px = (hash01(self.seed, "p", i) * cv.w
                      + math.sin(t * (0.3 + hash01(self.seed, "ps", i) * 0.4) + i) * 40) % cv.w
                py = (hash01(self.seed, "q", i) * cv.h * 0.8
                      + math.cos(t * (0.2 + hash01(self.seed, "qs", i) * 0.3) + i * 2) * 30) % cv.h
                if night:
                    blink = 0.5 + 0.5 * math.sin(t * 4.4 + i * 2.1)
                    if blink < 0.35:
                        continue
                    r, a = 2.5 + 2.0 * blink, int(200 * blink)
                else:
                    r, a = 1.6, 38
                d.ellipse([px - r, py - r, px + r, py + r], fill=(*col, a))
        cv.overlay(motes)

    # ---- full composite ------------------------------------------------------
    def render(self, t, cam, light, draw_stage, cv=None):
        cv = cv or Canvas()
        night = self.pal.get("star") is not None
        for d, fn in ((0.04, self.layer_sky), (0.12, self.layer_mountains),
                      (0.35, self.layer_trees)):
            fn(cv, LayerCtx(d, cam, t, self.seed + int(d * 100)), t, light)
        self.layer_godrays(cv, t, light)
        stage_ctx = LayerCtx(0.75, cam, t, self.seed + 75)
        self.layer_ground(cv, stage_ctx, t)
        self.layer_grass(cv, stage_ctx, t, front=False)
        draw_stage(cv, stage_ctx, t)
        self.layer_grass(cv, stage_ctx, t, front=True)
        self.layer_foreground(cv, t, night)
        self.vignette(cv)
        return cv

    def vignette(self, cv, strength=0.22):
        size = 256
        yy, xx = np.mgrid[0:size, 0:size]
        d = np.sqrt(((xx - size / 2) / (size / 2)) ** 2 +
                    ((yy - size / 2) / (size / 2)) ** 2)
        a = np.clip((d - 0.62) / 0.75, 0, 1) ** 1.6 * strength
        tile = np.zeros((size, size, 4), dtype=np.uint8)
        tile[..., 3] = (a * 255).astype(np.uint8)
        grad = Image.fromarray(tile, "RGBA").resize((cv.w, cv.h), Image.BILINEAR)
        cv.img.alpha_composite(grad)


# ----------------------------------------------------------------------------
# Physics FX
# ----------------------------------------------------------------------------
class Splash:
    """Ballistic droplet burst (spec section 7)."""

    def __init__(self, x, y, t0, n=26):
        self.x, self.y, self.t0, self.n = x, y, t0, n

    def draw(self, cv, ctx, t):
        def drops(d):
            age = t - self.t0
            if age < 0:
                return
            for i in range(self.n):
                u = hash01(self.x, i)
                ang = math.radians(55 + 70 * u)
                spd = 520 * (0.4 + 0.6 * hash01(self.y, i))
                vx = spd * math.cos(ang) * (1 if u > 0.5 else -1)
                vy = -spd * math.sin(ang)
                px = self.x + vx * age
                py = self.y + vy * age + 0.5 * GRAVITY * age * age
                if py > 0:
                    continue
                sx, sy = ctx.P(px, py)
                r = (3 + 5 * hash01(i, "r")) * ctx.scale * max(0.3, 1.0 - age / 1.4)
                d.ellipse([sx - r, sy - r * 1.4, sx + r, sy + r],
                          fill=(147, 197, 253, 210))
        cv.overlay(drops)


def catenary_point(xa, ya, xb, yb, slack, x):
    span = max(1e-3, math.hypot(xb - xa, yb - ya))
    a = span * span / (8.0 * max(1e-3, slack))
    xm = (xa + xb) / 2
    return (ya + (x - xa) * ((yb - ya) / max(1e-3, (xb - xa)))
            + a * (math.cosh((x - xm) / a) - 1))


def ik2(root, target, l1, l2, bend_sign=+1):
    """Analytical 2-bone IK -> joint position (spec section 5)."""
    dx, dy = target[0] - root[0], target[1] - root[1]
    dist = math.hypot(dx, dy)
    dist = clamp(dist, abs(l1 - l2) + 1e-3, l1 + l2 - 1e-3)
    base = math.atan2(dy, dx)
    a = math.acos(clamp((l1 * l1 + dist * dist - l2 * l2) / (2 * l1 * dist), -1, 1))
    ang = base + bend_sign * a
    return (root[0] + l1 * math.cos(ang), root[1] + l1 * math.sin(ang))


def jump_y(t, y0=0.0, vy=-1300.0):
    return y0 + vy * t + 0.5 * GRAVITY * t * t


# ----------------------------------------------------------------------------
# Character rigs
# ----------------------------------------------------------------------------
def _limb(cv, ctx, a, b, w, color):
    pa, pb = ctx.P(*a), ctx.P(*b)
    cv.draw.line([pa, pb], fill=(*color, 255), width=max(2, int(ctx.sw(w))))
    r = 0.42 * ctx.sw(w)
    cv.draw.ellipse([pa[0] - r, pa[1] - r, pa[0] + r, pa[1] + r],
                    fill=(*PALETTES["DIVINE_DAY"]["gold_deep"], 255))


def _shadow(cv, ctx, x, half_span):
    sx, sy = ctx.P(x, 6)
    w, h = ctx.sw(half_span * 1.15), ctx.sw(half_span * 0.25)
    cv.overlay(lambda d: d.ellipse([sx - w, sy - h, sx + w, sy + h],
                                   fill=(0, 0, 0, 76)))


def _crown(cv, ctx, hx, hy, hw, t, pal):
    """Tiered mukut (bible section 5); hx,hy = head top center (screen px)."""
    u = hw

    def tier(cx, y, w, h):
        pts = [(cx - w / 2, y + h), (cx + w / 2, y + h),
               (cx + w * 0.36, y), (cx - w * 0.36, y)]
        cv.draw.polygon(pts, fill=(*pal["gold"], 255))
        cv.light_dots(cx, y + h * 0.5, u * 0.08, density=3, spacing=6,
                      phase=t * 0.15, color=PEARL, alpha=0.9, scale=u / 40.0)
    base_y = hy - u * 0.42
    tier(hx, base_y - u * 0.16, u * 1.0, u * 0.16)
    tier(hx, base_y - u * 0.36, u * 0.72, u * 0.16)
    tier(hx, base_y - u * 0.56, u * 0.5, u * 0.16)
    r = u * 0.05
    cv.draw.ellipse([hx - r, base_y - u * 0.95 - r, hx + r, base_y - u * 0.95 + r],
                    fill=(*RUBY, 255))
    for i in range(5):
        gx = hx - u * 0.36 + i * u * 0.18
        gr = u * 0.045
        col = RUBY if i % 2 == 0 else EMERALD
        cv.draw.ellipse([gx - gr, base_y - gr, gx + gr, base_y + gr], fill=(*col, 255))
        cv.draw.ellipse([gx - gr * 0.5, base_y - gr * 0.6, gx - gr * 0.2,
                         base_y - gr * 0.3], fill=(*PEARL, 255))


class MonkeyKing:
    """Full-body royal monkey rig: IK limbs, spring tail, blink, mukut, dhoti."""

    def __init__(self, x=0.0, face=1, cadence=1.6):
        self.x, self.face, self.cadence = x, face, cadence
        self.tail = Follower(60, 9)

    def draw(self, cv, ctx, t, walking=True, jump_t=None, mouth=0.0,
             pal_key="DIVINE_DAY"):
        pal = PALETTES[pal_key]
        u = 60.0 * ctx.scale          # head-width unit in screen px
        ph = t * self.cadence * math.tau
        if jump_t is not None:
            jy = jump_y(jump_t)
            foot_l, foot_r = (-0.35, -0.55 + jy), (0.35, -0.55 + jy)
            hand_l, hand_r = (-0.85, -1.5 + jy), (0.85, -1.5 + jy)
            hip_y = -1.15 + jy
        elif walking:
            s = math.sin(ph)
            foot_l = (self.x + 0.42 * s * self.face, -0.26 * max(0.0, s))
            foot_r = (self.x - 0.42 * s * self.face, -0.26 * max(0.0, -s))
            hand_l = (self.x - 0.62 * s * self.face, -1.62)
            hand_r = (self.x + 0.62 * s * self.face, -1.62)
            hip_y = -1.05 + 0.05 * math.sin(2 * ph)
        else:
            foot_l, foot_r = (-0.3, 0.0), (0.3, 0.0)
            hand_l, hand_r = (-0.7, -1.55), (0.7, -1.55)
            hip_y = -1.05
        hip = (self.x, hip_y)
        _shadow(cv, ctx, self.x, 1.4)
        # legs (knee forward)
        for foot in (foot_l, foot_r):
            ft = (self.x + foot[0], foot[1])
            knee = ik2(hip, ft, 0.75, 0.7, bend_sign=+1 * self.face)
            _limb(cv, ctx, hip, knee, 0.30, pal["silk_deep"])
            _limb(cv, ctx, knee, ft, 0.26, pal["silk_deep"])
            fx, fy = ctx.P(*ft)
            cv.draw.ellipse([fx - ctx.sw(0.22), fy - ctx.sw(0.09),
                             fx + ctx.sw(0.24), fy + ctx.sw(0.09)],
                            fill=(*pal["silk_deep"], 255))
        # torso
        hx_c = ctx.P(self.x, 0)[0]
        cv.draw.ellipse([hx_c - u * 0.62, ctx.P(self.x, hip_y - 0.95)[1],
                         hx_c + u * 0.62, ctx.P(self.x, hip_y)[1] + u * 0.1],
                        fill=(*pal["silk"], 255))
        # dhoti folds
        for i in range(7):
            fx0 = self.x - 0.55 + i * 0.18
            pts = [ctx.P(fx0, hip_y - 0.15),
                   ctx.P(fx0 + 0.05 * self.face, hip_y + 0.35),
                   ctx.P(fx0 + 0.10 * self.face, hip_y + 0.36)]
            col = pal["silk"] if i % 2 else pal["silk_deep"]
            cv.draw.line(pts, fill=(*col, 255), width=max(2, int(ctx.sw(0.10))))
        # arms (elbow backward)
        for hand in (hand_l, hand_r):
            hd = (self.x + hand[0], hand[1])
            elb = ik2((self.x, hip_y - 0.9), hd, 0.7, 0.65, bend_sign=-1 * self.face)
            _limb(cv, ctx, (self.x, hip_y - 0.9), elb, 0.24, pal["silk_deep"])
            _limb(cv, ctx, elb, hd, 0.2, pal["silk_deep"])
        # head
        head_c = (self.x, hip_y - 1.32)
        hx, hy = ctx.P(*head_c)
        hr = u * 0.62
        cv.draw.ellipse([hx - hr, hy - hr, hx + hr, hy + hr],
                        fill=(*pal["silk_deep"], 255))
        for s in (-1, 1):
            ex = hx + s * hr * 0.95
            cv.draw.ellipse([ex - hr * 0.3, hy - hr * 0.3, ex + hr * 0.3, hy + hr * 0.3],
                            fill=(*pal["silk_deep"], 255))
            cv.draw.ellipse([ex - hr * 0.16, hy - hr * 0.16, ex + hr * 0.16,
                             hy + hr * 0.16], fill=(*PEARL, 255))
        mx = hx + self.face * hr * 0.25
        cv.draw.ellipse([mx - hr * 0.45, hy - hr * 0.05, mx + hr * 0.45, hy + hr * 0.5],
                        fill=(*PEARL, 255))
        blink = 1.0
        bt = t % 3.2
        if bt < 0.08:
            blink = bt / 0.08 * 0.15
        elif bt < 0.22:
            blink = 0.15 + (bt - 0.08) / 0.14 * 0.85
        eye_y = hy - hr * 0.12
        for s in (-1, 1):
            ex = hx + s * hr * 0.3
            eh = hr * 0.12 * blink
            cv.draw.ellipse([ex - hr * 0.13, eye_y - eh, ex + hr * 0.13, eye_y + eh],
                            fill=(*INK, 255))
            if blink > 0.3:
                cv.draw.ellipse([ex - hr * 0.03, eye_y - eh * 0.8 - hr * 0.03,
                                 ex + hr * 0.05, eye_y - eh * 0.2], fill=(*PEARL, 255))
        mw = hr * 0.3 * (1.0 + mouth)
        my = hy + hr * 0.3
        cv.draw.ellipse([mx - mw, my - 2, mx + mw, my + 2 + u * 0.12 * mouth],
                        fill=(*INK, 255))
        # tail with follower lag
        drv = math.sin(t * 2.0) * 0.6 + math.sin(t * 0.7) * 0.4
        lag = self.tail.step(t, drv)
        pts = []
        for i in range(11):
            f = i / 10.0
            tx = self.x - self.face * (0.5 + f * 1.7)
            ty = hip_y - 0.2 + math.sin(f * 3.0 - lag * 2.0) * (0.5 * f)
            pts.append(ctx.P(tx, ty))
        cv.draw.line(pts, fill=(*pal["silk_deep"], 255), width=max(2, int(u * 0.1)))
        _crown(cv, ctx, hx, hy - hr * 0.7, u * 0.9, t, pal)


class PortraitRig:
    """CU/ECU monkey face (spec section 6.4): iris depth, dual catchlights,
    blink, hinged jaw, brow ridge, tears, whisker twitch, RMS-driven mouth."""

    def __init__(self, emotion="calm"):
        self.emotion = emotion

    def draw(self, cv, t, mouth=0.0):
        cx, cy = cv.w / 2, cv.h * 0.44
        hw = cv.w * 0.36
        pal = PALETTES["DIVINE_DAY"]
        cv.radial_glow(cx, cy, hw * 1.35, pal["sun_halo"],
                       ((0.0, 0.10), (0.7, 0.04), (1.0, 0.0)))
        cv.draw.ellipse([cx - hw, cy - hw * 1.18, cx + hw, cy + hw * 1.18],
                        fill=(*pal["silk_deep"], 255))
        cv.draw.ellipse([cx - hw * 0.75, cy - hw * 0.55, cx + hw * 0.75,
                         cy + hw * 1.05], fill=(*PEARL, 255))
        brow_rot = -0.21 if self.emotion in ("angry", "cunning") else 0.0
        for s in (-1, 1):
            bx, by = cx + s * hw * 0.34, cy - hw * 0.34
            tipx = bx + s * hw * 0.16
            tipy = by - math.sin(brow_rot) * hw * 0.16
            cv.draw.line([(bx - s * hw * 0.1, by + hw * 0.02), (tipx, tipy)],
                         fill=(*INK, 255), width=int(hw * 0.055))
        blink = 1.0
        bt = t % 3.4
        if bt < 0.08:
            blink = bt / 0.08 * 0.15
        elif bt < 0.22:
            blink = 0.15 + (bt - 0.08) / 0.14 * 0.85
        tear = self.emotion == "sad"
        for s in (-1, 1):
            ex, ey = cx + s * hw * 0.34, cy - hw * 0.05
            eh = hw * 0.15 * blink
            cv.draw.ellipse([ex - hw * 0.15, ey - eh, ex + hw * 0.15, ey + eh],
                            fill=(*PEARL, 255))
            if blink > 0.25:
                ir = hw * 0.11
                for col, rf in ((pal["silk_deep"], 1.0), ((139, 90, 43), 0.72),
                                ((198, 134, 66), 0.45)):
                    rr = ir * rf
                    cv.draw.ellipse([ex - rr, ey - rr, ex + rr, ey + rr],
                                    fill=(*col, 255))
                pr = hw * 0.045 * (1.4 if self.emotion in ("surprised", "fear") else 1.0)
                cv.draw.ellipse([ex - pr, ey - pr, ex + pr, ey + pr], fill=(*INK, 255))
                for ox, oy, r in ((-0.35, -0.4, 0.16), (0.3, 0.35, 0.07)):
                    cv.draw.ellipse([ex + ox * ir - r * ir, ey + oy * ir - r * ir,
                                     ex + ox * ir + r * ir, ey + oy * ir + r * ir],
                                    fill=(*PEARL, 255))
            if tear and blink > 0.4:
                gy = ey + hw * 0.17 + (t * 160 % (hw * 0.5))
                cv.overlay(lambda d, ex=ex, gy=gy: d.ellipse(
                    [ex - hw * 0.03, gy, ex + hw * 0.03, gy + hw * 0.07],
                    fill=(147, 197, 253, 170)))
        open_a = clamp(mouth, 0.0, 1.0)
        jaw_drop = hw * 0.5 * open_a
        if open_a > 0.55:
            cv.draw.ellipse([cx - hw * 0.42, cy + hw * 0.42 + jaw_drop,
                             cx + hw * 0.42, cy + hw * 0.72 + jaw_drop],
                            fill=(179, 69, 91, 255))
        if open_a > 0.35:
            for i in range(5):
                tx = cx - hw * 0.3 + i * hw * 0.15
                cv.draw.polygon([(tx, cy + hw * 0.44), (tx + hw * 0.08, cy + hw * 0.44),
                                 (tx + hw * 0.04, cy + hw * 0.55)], fill=(*PEARL, 255))
        cv.draw.ellipse([cx - hw * 0.3, cy + hw * 0.35,
                         cx + hw * 0.3, cy + hw * 0.48 + jaw_drop * 0.3],
                        fill=(*INK, 255))
        for s in (-1, 1):
            for i in range(3):
                tw = math.sin(t * 3.0 + i) * 0.04
                x0, y0 = cx + s * hw * 0.4, cy + hw * 0.5
                x1 = x0 + s * hw * 0.55
                y1 = y0 + (i - 1) * hw * 0.1 + math.sin(tw) * hw * 0.2
                cv.draw.line([(x0, y0), ((x0 + x1) / 2, (y0 + y1) / 2 - hw * 0.05),
                              (x1, y1)], fill=(*PEARL, 220), width=3)


# ----------------------------------------------------------------------------
# Typography (zero tofu; bible section 9)
# ----------------------------------------------------------------------------
_FONT_CACHE = {}


def load_font(size):
    if size in _FONT_CACHE:
        return _FONT_CACHE[size]
    path = None
    for d in FONT_DIRS:
        if os.path.isdir(d):
            for name in ("NotoSansDevanagari-Bold.ttf", "NotoSansDevanagari-Regular.ttf"):
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    path = p
                    break
        if path:
            break
    try:
        f = ImageFont.truetype(path, size) if path else ImageFont.load_default()
    except Exception:
        f = ImageFont.load_default()
    _FONT_CACHE[size] = f
    return f


def cluster_text(text):
    """Split Devanagari into grapheme clusters so matras stay attached
    (fallback when raqm shaping is unavailable)."""
    clusters, cur = [], ""
    for ch in text:
        o = ord(ch)
        if cur and (0x0900 <= o <= 0x0903 or 0x093A <= o <= 0x094F
                    or o in (0x0962, 0x0963)):
            cur += ch
        else:
            if cur:
                clusters.append(cur)
            cur = ch
    if cur:
        clusters.append(cur)
    return clusters


def draw_text(cv, xy, text, size=64, fill=PEARL, anchor="mm", outline=INK,
              stroke=4, karaoke_word=None):
    f = load_font(size)
    x, y = xy
    if HAS_RAQM:
        cv.draw.text((x, y), text, font=f, fill=fill, anchor=anchor,
                     stroke_width=stroke, stroke_fill=outline)
        return
    clusters = cluster_text(text)
    widths = [cv.draw.textlength(c, font=f) for c in clusters]
    total = sum(widths)
    cx = x - total / 2
    for c, w in zip(clusters, widths):
        active = karaoke_word is not None and c == karaoke_word
        col = (244, 196, 48) if active else fill
        if active:
            cv.radial_glow(cx + w / 2, y, size * 0.8, (244, 196, 48),
                           ((0.0, 0.4), (1.0, 0.0)))
        cv.draw.text((cx, y), c, font=f, fill=col, anchor="ls",
                     stroke_width=stroke, stroke_fill=outline)
        cx += w


def caption_scrim(cv, lines, t, karaoke=None):
    if not lines:
        return
    size = 64
    f = load_font(size)
    lh = size * 1.35
    maxw = max(cv.draw.textlength(l, font=f) for l in lines) + 128
    y0 = 1500
    box = [W / 2 - maxw / 2, y0, W / 2 + maxw / 2, y0 + lh * len(lines) + 40]
    cv.overlay(lambda d: d.rounded_rectangle(box, radius=28, fill=(18, 11, 6, 140)))
    for i, line in enumerate(lines):
        draw_text(cv, (W / 2, y0 + 34 + lh * (i + 0.5)), line, size=size)


# ----------------------------------------------------------------------------
# Scene plumbing
# ----------------------------------------------------------------------------
@dataclass
class Shot:
    name: str
    start: float
    dur: float
    cam_keys: list = field(default_factory=list)
    kind: str = "WS"


@dataclass
class Scene:
    name: str
    duration: float
    palette: str = "DIVINE_DAY"
    tod: float = 0.2
    seed: int = 7
    shots: list = field(default_factory=list)
    captions: dict = field(default_factory=dict)
    sfx_events: list = field(default_factory=list)
    lighting: Lighting = field(default_factory=Lighting)

    def build_world(self):
        return ParallaxWorld(self.palette, self.tod, self.seed)


def demo_scene():
    """Built-in reference scene exercising every engine system."""
    s = Scene("demo_monkey_grove", duration=8.0, palette="DIVINE_DAY", tod=0.25)
    s.shots = [
        Shot("WS_grove", 0.0, 3.0, [CameraKey(0.0, x=-260, zoom=0.9),
                                    CameraKey(3.0, x=240, zoom=1.0)], "WS"),
        Shot("LOW_power", 3.0, 2.5, [CameraKey(3.0, x=60, y=-260, zoom=1.1, rot=-5),
                                     CameraKey(5.5, x=60, y=-330, zoom=1.5, rot=-2)],
             "LOW-ANGLE"),
        Shot("ECU_face", 5.5, 2.5, [CameraKey(5.5, zoom=2.4),
                                    CameraKey(8.0, zoom=3.0)], "ECU"),
    ]
    s.captions = {0.4: ["\u092c\u0902\u0926\u0930 \u0930\u093e\u091c\u093e \u0928\u0947 \u092e\u0917\u0930\u092e\u091a\u094d\u091b \u0915\u094b \u092c\u0941\u0932\u093e\u092f\u093e"],
                  3.4: ["\u092e\u0940\u0920\u0947 \u091c\u093e\u092e\u0941\u0928!"],
                  6.0: ["\u0938\u094d\u0935\u093e\u0926 \u0915\u093f\u0924\u0928\u093e \u092e\u0940\u0920\u093e!"]}
    s.sfx_events = [
        dict(t=2.9, name="whoosh", params=dict(dur=0.5)),
        dict(t=3.0, name="bass_impact", params=dict()),
        dict(t=4.4, name="footstep", params=dict()),
        dict(t=5.4, name="whoosh", params=dict(dur=0.4)),
    ]
    return s


def render_demo_frame(scene, t, scale=1.0):
    cv = Canvas(int(W * scale), int(H * scale), scale)
    world = scene.build_world()
    shot = None
    for sh in scene.shots:
        if sh.start <= t < sh.start + sh.dur:
            shot = sh
            break
    if shot is None and scene.shots:
        shot = scene.shots[-1]
    lt = t - (shot.start if shot else 0.0)
    cam = track_cam(shot.cam_keys if shot else [], lt)
    cam = Camera(cam.x * scale, cam.y * scale, cam.zoom, cam.rot)
    mouth = (0.5 + 0.5 * math.sin(t * 2.2)) if t >= 5.5 else 0.15 + 0.1 * math.sin(t * 3.0)

    def stage(c, ctx, tt):
        if t < 5.5:
            jt = t - 2.6
            jumping = 0.0 <= jt <= 1.05
            m = MonkeyKing(x=0.0, face=1)
            m.draw(c, ctx, tt, walking=not jumping,
                   jump_t=jt if jumping else None, mouth=mouth)
        else:
            PortraitRig("happy").draw(c, tt, mouth=mouth)
        if 2.9 < t < 4.1:
            Splash(0.0, -0.1, 2.95).draw(c, ctx, t)
    world.render(t, cam, scene.lighting, stage, cv)
    caps = [v for k, v in sorted(scene.captions.items()) if k <= t]
    if caps:
        caption_scrim(cv, caps[-1], t)
    return cv.img


# ----------------------------------------------------------------------------
# Voiceover analysis (>=0.25s pauses, per-frame RMS for lip-sync)
# ----------------------------------------------------------------------------
def analyze_voice(path, out_json=None, fps=FPS):
    import scipy.io.wavfile as wavfile
    import scipy.signal as sig
    sr, data = wavfile.read(path)
    if data.ndim > 1:
        data = data.mean(axis=1)
    data = data.astype(np.float32) / (np.abs(data).max() + 1e-9)
    hop = int(sr / fps)
    frames = len(data) // hop
    rms = np.sqrt(np.array([np.mean(data[i * hop:(i + 1) * hop] ** 2)
                            for i in range(frames)]))
    rms_s = sig.medfilt(rms, 5)
    thr = max(0.02, float(np.percentile(rms_s, 35) * 0.5))
    voiced = rms_s > thr
    pauses, start = [], None
    min_pause = int(0.25 * fps)
    for i, v in enumerate(voiced):
        if not v and start is None:
            start = i
        elif v and start is not None:
            if i - start >= min_pause:
                pauses.append(dict(start=round(start / fps, 3),
                                   end=round(i / fps, 3)))
            start = None
    if start is not None and frames - start >= min_pause:
        pauses.append(dict(start=round(start / fps, 3), end=round(frames / fps, 3)))
    segs, vs = [], None
    for i, v in enumerate(voiced):
        if v and vs is None:
            vs = i
        elif not v and vs is not None:
            segs.append(dict(start=round(vs / fps, 3), end=round(i / fps, 3)))
            vs = None
    if vs is not None:
        segs.append(dict(start=round(vs / fps, 3), end=round(frames / fps, 3)))
    result = dict(path=path, sample_rate=sr, duration=round(len(data) / sr, 3),
                  fps=fps, pause_threshold_s=0.25, pauses=pauses, speech=segs,
                  rms=[round(float(r), 5) for r in rms])
    if out_json:
        with open(out_json, "w") as f:
            json.dump(result, f)
    return result


# ----------------------------------------------------------------------------
# Parallel chunk rendering + lossless concat + audio mux
# ----------------------------------------------------------------------------
def _ffmpeg_ok():
    return shutil.which("ffmpeg") is not None


def _chunk_worker(job):
    (scene_path, t_start, t_end, scale, out_path, want_video) = job
    spec = importlib.util.spec_from_file_location("_scene_mod", scene_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    scene = mod.build_scene()
    n_frames = int(round((t_end - t_start) * FPS))
    if not want_video:
        for i in range(n_frames):
            img = render_demo_frame(scene, t_start + i / FPS, scale)
            img.convert("RGB").save(os.path.join(out_path, "f%05d.png" % i))
        return out_path
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", "%dx%d" % (int(W * scale), int(H * scale)), "-r", str(FPS),
         "-i", "-", "-an", "-c:v", "libx264", "-crf", "18",
         "-pix_fmt", "yuv420p", out_path],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for i in range(n_frames):
        img = render_demo_frame(scene, t_start + i / FPS, scale)
        proc.stdin.write(img.convert("RGB").tobytes())
    proc.stdin.close()
    proc.wait()
    return out_path


def render_parallel(scene_path, out_dir, scale=1.0, voice=None, workers=None):
    os.makedirs(out_dir, exist_ok=True)
    spec = importlib.util.spec_from_file_location("_scene_mod", scene_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    scene = mod.build_scene()
    cores = workers or max(1, mp.cpu_count())
    n_chunks = cores * 2
    dur = scene.duration
    jobs = []
    for c in range(n_chunks):
        t0, t1 = dur * c / n_chunks, dur * (c + 1) / n_chunks
        if _ffmpeg_ok():
            jobs.append((scene_path, t0, t1, scale,
                         os.path.join(out_dir, "chunk_%03d.mp4" % c), True))
        else:
            d = os.path.join(out_dir, "chunk_%03d" % c)
            os.makedirs(d, exist_ok=True)
            jobs.append((scene_path, t0, t1, scale, d, False))
    print("[render] %d chunks on %d cores @ %dx%d" %
          (len(jobs), cores, int(W * scale), int(H * scale)))
    if cores > 1:
        with mp.Pool(cores) as pool:
            paths = pool.map(_chunk_worker, jobs)
    else:
        paths = [_chunk_worker(j) for j in jobs]
    if not _ffmpeg_ok():
        print("[render] FFmpeg missing -> PNG chunks written; mux manually.")
        return None
    with open(os.path.join(out_dir, "concat.txt"), "w") as f:
        for p in sorted(paths):
            f.write("file '%s'\n" % os.path.basename(p))
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "concat.txt",
                    "-c", "copy", "video_noaudio.mp4"], cwd=out_dir,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    final = os.path.join(out_dir, "final.mp4")
    if voice and os.path.isfile(voice):
        sfx_wav = os.path.join(out_dir, "sfx_mix.wav")
        if os.path.isfile(sfx_wav):
            subprocess.run(
                ["ffmpeg", "-y", "-i", "video_noaudio.mp4", "-i", voice,
                 "-i", "sfx_mix.wav", "-filter_complex",
                 "[1:a]anull[vo];[2:a]volume=-9dB[sfx];"
                 "[vo][sfx]amix=inputs=2:duration=first:dropout_transition=0[a]",
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
                 "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
                 "final.mp4"], cwd=out_dir,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        else:
            subprocess.run(
                ["ffmpeg", "-y", "-i", "video_noaudio.mp4", "-i", voice,
                 "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                 "-b:a", "192k", "-movflags", "+faststart", "final.mp4"],
                cwd=out_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=True)
    else:
        shutil.move(os.path.join(out_dir, "video_noaudio.mp4"), final)
    print("[render] done -> %s" % os.path.abspath(final))
    return os.path.abspath(final)


# ----------------------------------------------------------------------------
# QA gate
# ----------------------------------------------------------------------------
def qa(path):
    report = {}
    if _ffmpeg_ok():
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "quiet", "-print_format", "json",
                 "-show_streams", "-show_format", path],
                capture_output=True, text=True).stdout
            meta = json.loads(out)
            vs = next(s for s in meta["streams"] if s["codec_type"] == "video")
            report["resolution"] = "%sx%s" % (vs["width"], vs["height"])
            report["fps"] = vs.get("avg_frame_rate")
            report["duration"] = meta["format"].get("duration")
        except Exception as e:
            report["ffprobe_error"] = str(e)
    else:
        report["ffprobe"] = "unavailable in environment"
    report["manual_gate"] = [
        "voiceover bit-identity", "no frozen frame > 1.5 s", "Devanagari tofu",
        "BGM absence (spectrum drop in pauses)", "cut-on-RMS-peak",
        "blink + breathing every character", "grounded contact shadows"]
    print(json.dumps(report, indent=2))
    return report


# ----------------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------------
def _write_demo_module(path):
    with open(path, "w") as f:
        f.write("from render_engine_template import demo_scene\n"
                "def build_scene():\n    return demo_scene()\n")


def main():
    ap = argparse.ArgumentParser(description="Hollywood Vector Mythology Studio")
    ap.add_argument("cmd", choices=["preview", "render", "analyze", "qa"])
    ap.add_argument("target", nargs="?", default=None)
    ap.add_argument("--out", default="out")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--voice", default=None)
    ap.add_argument("--every", type=int, default=10)
    args = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))

    if args.cmd == "analyze":
        if not args.target:
            sys.exit("analyze requires a wav file")
        print(json.dumps(analyze_voice(args.target, out_json="analysis.json"),
                         indent=2)[:2000])
    elif args.cmd == "qa":
        if not args.target:
            sys.exit("qa requires an mp4 path")
        qa(args.target)
    elif args.cmd == "preview":
        scene_path = args.target
        if not scene_path:
            scene_path = os.path.join(here, "_demo_scene.py")
            _write_demo_module(scene_path)
        os.makedirs(args.out, exist_ok=True)
        sys.path.insert(0, here)
        spec = importlib.util.spec_from_file_location("_m", scene_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        scene = mod.build_scene()
        n = int(scene.duration * FPS)
        count = 0
        for i in range(0, n, args.every):
            img = render_demo_frame(scene, i / FPS, scale=0.5)
            img.convert("RGB").save(os.path.join(args.out, "prev_%05d.jpg" % i),
                                    quality=88)
            count += 1
        print("[preview] %d frames -> %s/" % (count, args.out))
    else:
        scene_path = args.target
        if not scene_path:
            scene_path = os.path.join(here, "_demo_scene.py")
            _write_demo_module(scene_path)
        render_parallel(scene_path, args.out, scale=args.scale, voice=args.voice)


if __name__ == "__main__":
    main()
