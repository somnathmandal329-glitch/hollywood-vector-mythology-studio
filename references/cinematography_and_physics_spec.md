# Cinematography & Physics Spec — Hollywood Vector Mythology Studio

Math source of truth for the camera, lighting motion, rigs, and physics.
Engine implementations live in `scripts/render_engine_template.py`.

---

## 1. Canvas & Coordinate System

- Canvas 1080×1920, y-down, origin top-left. `ground_y = 1440` (stage line).
- World units = pixels at zoom 1.0. Camera is a 2.5D rig: `Camera(x, y, zoom,
  rot_deg, shake_amp, shake_phase)` where (x, y) is the point of the world
  rendered at canvas center.

## 2. 6-Layer 2.5D Parallax

Layer depths (depth d = how strongly the layer responds to the camera;
d 0 = infinitely far, d 1 = foreground):

| # | Layer | d | Content (never static) |
|---|-------|---|------------------------|
| 0 | Sky | 0.04 | gradient (time-of-day animated), sun/moon arc, drifting volumetric clouds (self-motion 8–20 px/s + parallax) |
| 1 | Far mountains | 0.12 | 2 ridge rows, aerial-perspective haze (mix 35% sky_low), light-dot perforations |
| 2 | Mid trees | 0.35 | recursive multi-branch trees, sway ω 0.9 rad/s, amp 0.02 rad per depth level |
| 3 | God-rays | 0.5 | directional volumetric shafts from light source, animated alpha shimmer |
| 4 | Action stage | 0.75 | ground plane, swaying grass blades, characters, props |
| 5 | Foreground | 1.0 | DoF silhouette leaves/branches, fireflies/embers/dust motes |

### 2.1 Layer transform math

For layer depth d and camera (cx, cy, zoom):

```
scale_d    = 1 + (zoom - 1) * (0.45 + 0.55 * d)     # near layers zoom harder
offset_x_d = -cx * d * PARALLAX                     # PARALLAX = 1.0
offset_y_d = -cy * d * PARALLAX_Y                   # PARALLAX_Y = 0.55 (vertical flatter)
screen_pt  = canvas_center + (world_pt - layer_origin + (offset_x_d, offset_y_d)) * scale_d
```

Rotation is applied only to layers d ≥ 0.35 (rotating the sky looks wrong),
around canvas center, by `rot_deg * (0.3 + 0.7 d)`.

Every layer additionally drifts by a per-layer ambient vector
`(drift_x(t), 0)` where `drift_x = 6 + 4·sin(t·0.13 + layer_seed)` px/s — this
guarantees **no static frame** even when the camera keyframes are flat.

### 2.2 Layer 0 details
- Sky gradient: 5-stop vertical gradient; stops lerp between palette modes by
  a `time_of_day ∈ [0,1]` per scene (0 = noon DIVINE_DAY, 1 = midnight
  COSMIC_NIGHT).
- Sun/moon position: arc across the top third, `x = W·(0.2 + 0.6·tod_phase)`,
  `y = H·0.16 + 90·sin(tod_phase·π)`.
- Clouds: 5–9 clouds, each a union of 4–7 ellipses (lit top, shade bottom),
  speed 8–20 px/s × d-scaled, wrap-around at W + 2×cloud_width.
- Stars (night): 140 fixed seeded dots, twinkle alpha 0.4+0.6·|sin(t·1.7+i)|.

### 2.3 Layer 2 — recursive tree
```
branch(pos, angle, length, depth, sway):
    tip = pos + length * (cos(angle+sway·depth·0.15), sin(...))
    draw tapered capsule pos→tip, width 0.16·length → 0.06·length
    if depth < 5: for s in (-0.42, 0.05, 0.45) with jitter(seed):
        branch(tip, angle + s + jitter, length*0.68, depth+1, sway)
```
Canopy leaf masses (3–5 ellipses per terminal branch) get §3 light-dots.

### 2.4 Layer 3 — god rays
Shafts anchored at the light source screen position; each shaft a quad from
source with angular half-width 1.5–4°, drawn AFTER layers 0–2 and BEFORE 4,
alpha 0.10–0.22 shimmering at 0.3–0.7 Hz. In SILHOUETTE_FIRE, width ×1.6.

### 2.5 Layer 4 — grass
200–400 blades per scene: quadratic-curve blades, height 18–48 px,
sway = sin(t·1.3 + x·0.02)·(0.12 + wind)·height·0.25 rad at tip;
nearest 20% of blades render in front of characters (sub-layer 4b).

### 2.6 Layer 5 — particles
- Fireflies (night): 25–60 agents, wander via sin/cos noise, blink
  (on 0.8 s / off 1.4 s, phase-random), size 3–6 px, glow Pass B.
- Embers (fire scenes): rise vy −(30–80) px/s, vx wander, fade over 2–4 s.
- Dust motes (day): 40 drifting specks alpha 0.15, size 2 px.
- Foreground DoF silhouettes: large dark leaf/branch shapes, blur simulated
  by drawing 3 alpha-passes offset ±2 px (poor-man's gaussian), alpha 0.5.

## 3. Camera Shot-List Grammar

| Shot | zoom | cx range | cy range | rot | Notes |
|------|------|----------|----------|-----|-------|
| WS (wide establish) | 0.85–1.0 | full sweep allowed | 0.9–1.1 stage | ≤3° | hold ≥2.5 s, drift dx 30–60 px |
| TRACK/DOLLY | 1.0→1.25 | linear or eased move 200–700 px | follow subject | ≤2° | subject kept at rule-of-thirds x |
| LOW-ANGLE | 1.15–1.35 | subject x | cy high (power: camera below eye) | −4…−8° | crown/halo visible against sky |
| OTS | 1.3–1.5 | between chars | eye line | 0 | listener in near-foreground silhouette at alpha 0.85, d 0.9 |
| TOP-DOWN | 1.2 | subject | − | 0 | scale stage props ×0.8, shadows elongate ×1.6 |
| ECU | 2.2–3.2 | eye position | eye y | ≤1° | use `PortraitRig`, micro-drift 8 px, blink every 2.5–4 s |

Cut rules:
- Cut on voiceover RMS peaks (±2 frames) or on spring settle zero-crossing.
- Minimum shot 1.2 s, average 2.5–4 s; alternate shot scales (never two
  consecutive shots within Δzoom 0.15 — feels like a jump cut).
- Every scene: WS opener, and at least one ECU or LOW-ANGLE.
- Whip-pan transition: outgoing pan velocity ≥ 2400 px/s at cut, incoming
  starts ≥ 1800 px/s decaying with `spring(damping=18)`.

## 4. Remotion Spring (exact equation)

`spring(t, damping=12, stiffness=100, mass=1, velocity=0, from=0, to=1)`:

```
zeta   = damping / (2 * sqrt(stiffness * mass))
omega0 = sqrt(stiffness / mass)
if zeta < 1:            # underdamped
    omega_d = omega0 * sqrt(1 - zeta^2)
    env     = exp(-zeta * omega0 * t)
    x       = 1 - env * (cos(omega_d*t) + (zeta*omega0/omega_d) * sin(omega_d*t))
elif zeta == 1:         # critically damped
    x = 1 - (1 + omega0*t) * exp(-omega0*t)
else:                   # overdamped
    s1 = -omega0*(zeta - sqrt(zeta^2-1)); s2 = -omega0*(zeta + sqrt(zeta^2-1))
    x  = 1 - (s2*exp(s1*t) - s1*exp(s2*t)) / (s2 - s1)
return from + (to - from) * x
```

Preset library (name → damping/stiffness):
`pop` 10/170 · `whip` 18/260 · `push` 12/120 · `settle` 16/90 ·
`bounce` 7/130 · `impact_shake` 8/300.

Usage:
- Camera zoom push: `zoom = lerp(z0, z1, spring(tc, *preset_push))`.
- Impact shake: after impact at t0, `shake = A·spring(t-t0, 8, 300)·sin(2π·f·(t-t0))`
  with A 10–26 px, f 11–17 Hz, applied to cx/cy with per-axis phase offset;
  also add ±0.6° rotational shake at 0.4× amplitude.
- Secondary motion (ears/tail/mane/shawl): the driver value D(t) (joint angle)
  feeds a follower `spring` with damping 9, stiffness 60; render the appendage
  at follower(t) — this is the lag.

## 5. Analytical 2-Bone IK

```
def ik2(root, target, l1, l2, bend_sign=+1):
    d_vec = target - root
    d     = clamp(|d_vec|, |l1-l2| + 1e-3, l1 + l2 - 1e-3)
    base  = atan2(d_vec.y, d_vec.x)
    a     = acos((l1^2 + d^2 - l2^2) / (2*l1*d))          # elbow interior angle
    joint = root + l1 * unit(base + bend_sign * a)
    return joint                                          # end = target (approx)
```

- `bend_sign` per limb per character (see anatomy table). Knee/elbow always
  bends toward `bend_sign` regardless of target — flip signs on turnarounds.
- Feet: after IK, snap ankle to `ground_y - foot_height` when the walk cycle
  is in stance phase (heel x within stance window); stance foot velocity = 0
  (no foot sliding). Swing phase lifts by `h·sin(π·phase)`, h = 26 px walk,
  90 px run.
- Walk cycle: phase = t·cadence; hip bob = 6·sin(2π·2·phase); arm
  counter-swing = 0.35 × leg swing amplitude; cadence 1.6 Hz walk, 2.4 Hz run.

## 6. Anatomy & Proportion Tables (units: head-height H)

### 6.1 Monkey King (royal monkey, per reference sheets)
| Part | Value | Notes |
|---|---|---|
| total height | 4.6 H | hero presence |
| head | 1.0 H | round + muzzle 0.55 H |
| torso | 1.5 H | 0.62 H wide |
| upper arm / forearm | 0.7 / 0.65 H | elbow bends BACKWARD (bend_sign −1 when facing right) |
| thigh / shin | 0.75 / 0.7 H | knee forward (+1) |
| hand/foot | 0.3 H | prehensile feet |
| tail | 2.2 H | spring follower, curl radius 0.4 H |
| ear | 0.35 H | circle, inner `face_pale` |

### 6.2 Crocodile King
| Part | Value | Notes |
|---|---|---|
| body length | 6.0 H (H = head height) | low-slung quad |
| snout | 0.42 × body | hinge at 0.62 of snout; upper jaw 0.35 H tall |
| legs (front) | 0.9 H | elbows bend BACKWARD + outward bow 8° |
| legs (hind) | 1.0 H | knees forward; big thigh mass 0.55 H |
| tail | 2.4 × body height | secondary spring, whip lag 0.14 s |
| scutes | 3 rows dorsal | triangles 0.12 H, `#1C3F24` |
| eyes | on top of skull | ECU favorite: slit pupil |

### 6.3 Crocodile Wife
Same chassis as 6.2 × 0.92 scale, upright posture 1.3× (torso raised),
flower crown + pink lotus accent `#FF69B4`, cape per bible §6.

### 6.4 Face (PortraitRig, CU/ECU)
| Element | Geometry |
|---|---|
| skull | ellipse w 1.0 hw, h 1.18 hw |
| brow ridge | two arcs at y 0.62 hw above eye line, width 0.32 hw each, 5 px stroke; anger = rotate inner tips −12° |
| eye | almond: two quad arcs; open height 0.22 hw |
| iris | radial depth: 3 stops (outer `#5B3A1E`, mid `#8B5A2B`, inner ring `#C68642`), r 0.09 hw |
| pupil | r 0.038 hw, dilate +40% on fear/surprise (spring pop) |
| catchlights | dual: main r 0.02 hw at 135° upper-left, secondary r 0.008 hw at 315°, pearl |
| blink | eyelid = lid arc sweeping; period 2.5–4 s, close 0.08 s, open 0.14 s |
| tears | glisten ellipse under lower lid alpha 0.5 + falling droplet with gravity §7 |
| jaw | hinged wedge rotating about ear point; open 0–22°, driven by mouth_open |
| teeth/tongue | upper teeth row visible when open > 10°; tongue `#B3455B` when > 16° |
| whiskers/hair | 3–5 quadratic strands, twitch = sin(t·3)·2° + follower lag |
| mouth_open | = 0.9 × normalized RMS (voiceover), smoothed 1-pole α=0.35 |

## 7. World Physics

- **Gravity**: `y(t) = y0 + vy·t + 0.5·g·t²`, g = 2400 px/s² (scaled world),
  jump vy = −1300 px/s → apex ≈ 352 px, airtime ≈ 1.08 s. Land: squash
  scaleY 0.86 recovering with `spring(7, 140)`.
- **Splash particles**: on impact spawn N=26 droplets, v = v_water·(0.4+0.6u),
  angle 55–125° from surface normal, g as above, droplet = teardrop 3–9 px
  stretched along velocity; secondary drip from body at 4–8 Hz for 1.5 s.
- **Catenary rope/cloth**: between anchors A,B with slack s:
  `a = (span²) / (8s)`, `y(x) = yA + (x−xA)·slope + a·(cosh((x−xM)/a) − 1)`;
  animate s (0.05–0.25 of span) with spring for tug/release moments.
- **Water surface**: sinusoid sum `y = Σ Ai·sin(ki·x + ωi·t)`, 3 harmonics
  (A 4/2.5/1.5 px), ripple rings from splashes expand at 300 px/s, alpha decay.
- **Spring lag appendix**: any appendage tip follows its root through a
  follower spring (damping 9, stiffness 60) evaluated on the driver's angle —
  never re-simulate full cloth.
- **Deterministic noise**: use seeded hashes (frame index + entity id), never
  `random.random()` without a seed — chunks must be bit-identical regardless
  of which process renders them.
