# Visual & Lighting Bible — Hollywood Vector Mythology Studio

Canonical style source. Every draw call must trace back to a rule in this file.
Derived from frame-by-frame inspection of the reference character sheets and
storybook boards (monkey king, crocodile king, crocodile wife boards).

---

## 1. Master Palettes (exact hex)

Use palette tokens, never ad-hoc colors. Define in `PALETTES` dict of the engine.

### 1.1 `DIVINE_DAY` — warm amber / saffron godlight
| Token | Hex | Use |
|---|---|---|
| sky_top | `#2E1065` | pre-dawn violet at very top (only in tall WS) |
| sky_mid | `#F59E0B` | main sky amber |
| sky_low | `#FDE68A` | horizon glow |
| sun_core | `#FFF7CC` | sun disc core |
| sun_halo | `#FBBF24` | sun halo mid-stop |
| sun_rim | `#DC2626` | outermost halo ring |
| cloud_lit | `#FFEDD5` | cloud tops |
| cloud_shade | `#C2410C` | cloud undersides |
| mtn_far | `#9A3412` | far ridge |
| mtn_near | `#7C2D12` | near ridge |
| tree_canopy | `#166534` | canopy lit |
| tree_shade | `#052E16` | canopy core shadow |
| trunk | `#4A2511` | trunks/branches |
| ground | `#3F1D0B` | stage ground |
| grass_lit | `#4D7C0F` | grass blade tips |
| grass_shade | `#1A2E05` | grass roots |
| char_gold | `#F4C430` | crown/jewelry gold |
| char_gold_deep | `#B8860B` | gold shadow stop |
| char_silk | `#DC2626` | dhoti/saree red |
| char_silk_deep | `#7F1D1D` | silk shadow |
| skin_monkey | `#8B5A2B` | monkey fur lit |
| skin_monkey_deep | `#5C3317` | monkey fur shadow |
| face_pale | `#FDE0C0` | muzzle/face inner |

### 1.2 `COSMIC_NIGHT` — deep indigo backlight
| Token | Hex | Use |
|---|---|---|
| sky_top | `#0B1026` | zenith |
| sky_mid | `#1E1B4B` | mid |
| sky_low | `#312E81` | horizon indigo |
| moon_core | `#F8FAFC` | moon disc |
| moon_halo | `#C7D2FE` | moon halo |
| star | `#E0E7FF` | star dots |
| mtn_far | `#1E293B` | ridge silhouettes |
| tree_canopy | `#0F172A` | trees as near-silhouettes |
| ground | `#0B1026` | stage |
| diya_flame | `#FFB347` | flame body |
| diya_core | `#FFF3C4` | flame core |
| diya_glow | `#F59E0B` | halo |
| firefly | `#A3E635` | fireflies/embers |
| river | `#1E3A8A` | water base |
| river_glint | `#93C5FD` | moonlight glints |
| char_gold | `#E9B824` | gold under moonlight (slightly cooler) |
| char_silk | `#B91C1C` | silk in night scenes |

### 1.3 `SILHOUETTE_FIRE` — high-contrast blaze
| Token | Hex | Use |
|---|---|---|
| silhouette | `#0A0505` | character/prop pure silhouette |
| blaze_core | `#FFF6D5` | sun/chakra disc core |
| blaze_mid | `#FFB020` | halo mid |
| blaze_rim | `#E2451B` | halo rim |
| sky_top | `#3B0A0A` | sky top |
| sky_low | `#FF7A1A` | sky horizon |
| godray | `#FFC864` | light shafts (alpha 0.10–0.22) |
| ember | `#FF9E2C` | floating embers |

### 1.4 `ROYAL_INTERIOR` — palace / court
| Token | Hex |
|---|---|
| wall | `#4A0E0E` |
| wall_deep | `#2B0505` |
| curtain_red | `#8E0E1C` velvet |
| curtain_shade | `#4C0710` |
| tassel_gold | `#D4A017` |
| pillar | `#7C2D12` |
| pillar_gold_trim | `#F4C430` |
| lamp_glow | `#FFC46B` |

### 1.5 Accent & FX constants (all modes)
- ruby `#E0115F`, pearl `#FFFDF5`, emerald `#10B981`, sapphire `#2563EB`,
  brass_pin `#B08D57`, outline_ink `#1A0E08` (warm-black line), paper_scrim
  `#120B06` (caption scrim at alpha 0.55).

## 2. Line & Shape Language

- **Outline**: warm-black `outline_ink`, width 3.0 px at 1080p for hero
  characters, 2.0 px props, 1.2 px far-layer scenery. Outlines always close.
- **Corner radius language**: everything organic uses bezier/cosh curves; only
  crowns, thrones, and architectural props may have straight segments.
- **Articulated joints**: every limb joint is a circle of radius 0.42 × limb
  width, filled `char_gold_deep` with a 1.5 px brass-pin dot `brass_pin`
  offset 0.15 r toward the light. Optional puppet rod: 2.5 px line from the
  joint tangent downward-outward at 35°, alpha 0.35, only in SILHOUETTE_FIRE.
- **Ground contact**: elliptical shadow under every grounded entity,
  width 1.15 × entity half-span, height 0.22 × width, fill `#000000`
  alpha 0.30, offset toward −key_light direction by 6 px per 100 px height.

## 3. Perforated Light-Dot Pattern (leather-puppet formula)

The signature perforation. Implement as `light_dots(draw, cx, cy, r, density,
phase)` — deterministic, so it shimmers as objects move:

```
for k in rings 0..density:
    rk = r * k / density
    n_k = max(1, round(2 * pi * rk / spacing))   # spacing = 9 px @1080p
    for i in 0..n_k:
        theta = 2*pi*i/n_k + k * phase           # phase = t*0.15 (slow swirl)
        px, py = cx + rk*cos(theta), cy + rk*sin(theta)
        if inside_shape(px, py):
            dot_r = 1.6 + 1.4*sin(k*0.9)          # alternate ring dot sizes
            draw dot color = backlight_color, alpha = 0.85 - 0.5*k/density
```

- Apply to: hill masses (masked by hill silhouette), tree canopies, cloud
  bodies, stone props, elephant/howdah panels, temple walls.
- Dot color = current backlight color (sun halo / moon halo / blaze_mid),
  NOT white — this is what makes it read as backlit leather.
- In COSMIC_NIGHT, dots alpha × 1.4 (they read as constellations).

## 4. Multi-Pass Backlit Radial Glow Compositing

Render order per glow source (sun, moon, diya, chakra halo, divine aura):

1. **Pass A — wide bloom**: radial gradient disc, radius 3.0 × core radius,
   stops: 0.0 → glow color alpha 0.28, 0.55 → alpha 0.10, 1.0 → alpha 0.0.
2. **Pass B — mid glow**: radius 1.8 ×, stops 0.0 → alpha 0.45,
   0.7 → alpha 0.12, 1.0 → 0.
3. **Pass C — core disc**: solid core color with 1 px rim of rim color.
4. **Pass D — god-rays**: 7–13 wedges from the source, angular spread 40–70°,
   length 0.6–1.0 × canvas diagonal, color `godray`, alpha per-wedge
   0.10–0.22 × (0.7 + 0.3·sin(t·ω + wedge_phase)) — animated shimmer.
5. **Pass E — rim-light stamp**: for every character silhouette inside the
   60° cone facing the source, stroke the silhouette with glow color,
   width 2.5 px, alpha 0.6, then again width 6 px alpha 0.15 (bloom bleed).

Radial gradient recipe (Pillow backend): render the gradient once as a 256×256
NumPy float tile, scale with bilinear resample, paste with alpha mask.
**Never** approximate glow with stacked solid circles — banding kills the
backlit leather look.

### Directional lighting shifts
Per shot, `Lighting(angle_deg, color, intensity)`:
- character key-light vector = (cos a, sin a); shade all gradient fills by
  rotating the gradient axis to the light vector.
- cast shadow angle = a + 180°; shadow length = entity_height / tan(elevation)
  clamped to 2.2 × entity_height.
- rim-light only on the side of the silhouette facing the source (Pass E mask).

## 5. Crown (Mukut) Geometry Spec

Built at unit scale, unit = head width `hw`; scale ×hw at draw time.

- **Band**: rounded rect, w 1.00 hw, h 0.28 hw, gold gradient
  (`char_gold` → `char_gold_deep`, vertical, axis = light vector).
- **Tiers**: 3 upward tiers, widths 0.72 / 0.5 / 0.3 hw, heights 0.16 hw each,
  each tier a trapezoid with 2 px gold-deep outline, stacked with 0.04 hw gap.
- **Finial**: paisley curve on top, height 0.34 hw, tip jewel ruby r 0.05 hw.
- **Light-dot perforations**: `light_dots` density 4, spacing 0.06 hw,
  color pearl, alpha 0.9 — on every tier face.
- **Gem row on band**: 5 gems, alternate ruby/emerald, r 0.045 hw, each with
  1 px pearl catchlight dot at upper-left 30°.
- **Side plumes**: two pearl strands from band tips, catenary sag 0.12 hw.

## 6. Jewelry & Drapery

- **Necklace**: 2 arcs (chain width 2 px gold) + pendant, pendant = mandorla
  (two intersecting circles) with ruby core.
- **Armlets/bangles**: 3 px gold band + 1 px pearl line at wrist/ankle.
- **Dhoti/saree drape**: N=7 fold strips; each fold a bezier ribbon whose
  width tapers 1.0 → 0.35 from waist to hem; folds alternate `char_silk` /
  `char_silk_deep`; hem gold trim 3 px; secondary spring sway: hem lag angle
  = `spring(t-0.08s)` of hip rotation, amplitude 0.06 rad.
- **Shawl/scarf**: catenary curve between shoulders, width 0.1 torso,
  secondary lag 0.12 s behind shoulder motion, flutter = sin(t·2.1)·0.05 rad.

## 7. Character-Sheet Findings (from the attached references)

- **Monkey King**: fur `skin_monkey` with cream face/muzzle `face_pale`,
  long curling tail (spring-lagged), dhoti `char_silk`, mukut per §5.
  Poses needed: front, 3/4, side, back, jump, point, eat, bow.
- **Crocodile King**: green `#2F6B3A` body / `#1C3F24` belly scutes, gold
  crown + red cape with gold trim, snout 0.42 × body length, jaw hinge at
  0.62 of snout; expression set: calm, angry, cunning, surprised.
- **Crocodile Wife**: pink lotus accent `#FF69B4` in hair, flower jewelry,
  cape `char_silk` with gold trim, expressions: happy, angry, greedy, shy,
  sad, surprised, love.
- All three: consistent head : body = 1 : 2.6 in full-body shots, enlarged to
  1 : 1.9 in CU framing (head emphasis), never distorted mid-shot.

## 8. Motif Recipes

- **Chakra/Zodiac wheel**: outer ring r R with 12 spokes, each spoke ending in
  a zodiac glyph token (Devanagari raashi initials for Panchang mode);
  rotation ω = 0.35 rad/s eased by `spring` on cut-in; hub = mandala of
  `light_dots`; ring gold, spokes `char_gold_deep`, glyphs pearl.
- **Balance scales**: beam pivots at center; tilt angle θ follows
  `spring(t)` of the truth value; pans hang plumb from beam tips (pan angle
  stays 0 — chains stay vertical); gold beam, brass chains.
- **Beaded thought bubble**: cluster of 3–5 trailing circles (r 14→4 px),
  main bubble r = clamp(48, 96, chars×9) px, fill pearl alpha 0.92,
  outline gold 2 px, beads have 1 px glow pass E.
- **Velvet curtain open/close**: two vertical folds sets, 6 folds each,
  fold = alternating `curtain_red`/`curtain_shade` 60 px bands with 1 px
  highlight; opening = horizontal scale-x eased by `spring(damping=16)`;
  gold tassel every 120 px at hem (tassel = 5 strands + brass ring).
- **Diya**: bowl 56×22 px `brass_pin`→gold gradient, flame teardrop
  (diya_flame body, diya_core inner 60%), flicker = scale_y ×(0.9+0.1·noise)
  at 8 Hz; halo Pass A/B radius 90 px.
- **Growing tree/roots**: growth param g ∈ [0,1] over shot; branch length ×g,
  children spawn when parent g > 0.5; roots mirror canopy downward with
  0.7 × length; tip nodes get `light_dots` when g > 0.9.
- **Split-panel triptych**: 3 panels, gaps 10 px, each panel an independent
  camera render (offset ±8 px, zoom 1.0/1.12/1.0), gold 3 px frames,
  panels slide in staggered 0.12 s with `spring(damping=14)`.

## 9. Typography Rules (zero tofu)

- Fonts: bundle `NotoSansDevanagari-Bold.ttf` + `NotoSansDevanagari-Regular.ttf`
  + one display face for Hinglish (e.g. Mukta Bold). Never rely on system fonts.
- Detect shaping: `PIL.features.check("raqm")`. If False, use the engine's
  `cluster_text()` fallback: split Devanagari into grapheme clusters
  (base consonant + following matras/virama/nukta as one cluster) and draw
  cluster-by-cluster left-to-right with kerning table for common pairs
  (क्ष, त्र, ज्ञ, श्र drawn as precomposed cluster images if available).
  This prevents tofu boxes and matra misordering.
- Sizes @1080×1920: title 96 px, caption 64 px, karaoke word 72 px,
  credit 40 px. Stroke outline 4 px `outline_ink` + 8 px soft shadow alpha 0.5.
- Caption scrim: rounded rect `paper_scrim` alpha 0.55, corner r 28 px,
  64 px side padding, centered at y 1560; max 2 lines, 30 chars/line.
- **Karaoke mode**: active word color `char_gold` with Pass-B glow 0.4,
  inactive words pearl alpha 0.75; word timing = voiceover word timestamps.
- Contrast: any text over scenery gets the scrim; never bare text over sky.
