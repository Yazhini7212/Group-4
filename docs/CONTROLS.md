# Controls and calibration (task 03)

Code: [`src/chest_overlap/controls.py`](../src/chest_overlap/controls.py) ·
script: [`scripts/build_controls.py`](../scripts/build_controls.py) ·
tests: [`tests/test_controls.py`](../tests/test_controls.py)

Every matching method (pHash, NCC, keypoints, DINOv2, ...) is judged on the **same fixed pairs**,
so the numbers are comparable.

| Set | What it is | What it measures |
|---|---|---|
| **Positive control** | an image vs. a copy we degraded on purpose (one ladder step) | *detection power*: fraction found |
| **Negative control** | two images of **different** patients in one collection | *false-match rate* (FMR): fraction wrongly called a match |
| **Same-patient pairs** | two **different** images of one patient | patient-level matching (task 05) |

## Workflow for a method

1. Write a similarity function `sim(img_a, img_b) -> float`, **higher = more alike**.
   (For a distance such as a Hamming distance, return its negative.)
2. Score the negative pairs and fix the threshold at a stated FMR, e.g. 1 in 1000:
   `thr, fmr = threshold_at_fmr(neg_scores, 1e-3)`. A pair is a match when `score >= thr`.
   **The threshold is then never changed.**
3. Score the positive pairs and report power per transformation: `power_table(pos_scored, thr)`.
4. Look at `top_negatives(...)` by eye: the most similar "different patient" pairs are either
   the method's mistakes or real duplicates hiding under two patient ids (a finding!).

```python
from chest_overlap import controls as C
neg_s = C.score_pairs(neg, store, sim)
thr, fmr = C.threshold_at_fmr(neg_s["score"], 1e-3)
pos_s = C.score_positive(pos, store, sim)
print(C.power_table(pos_s, thr))
```

With *n* negative pairs the smallest FMR you can show is "0 of *n*", so report it as
"< 1/*n*", not as exactly 0.

## The transformation ladder

Applied to the 512 px working-cache image, deterministic, nothing written to disk.
Strengths go mild → strong; they are also the steps of the persistence curve (task 05).

| op | strengths | meaning |
|---|---|---|
| `rescale` | 0.75, 0.5, 0.35, 0.25, 0.125 | longer side × factor (area interpolation) |
| `bits` | 7, 6, 5, 4, 3, 2 | grey levels cut to 2^bits, stretched back to 0–255 |
| `crop` | 0.02 … 0.25 | fraction removed from **each** side, centred |
| `pad` | 0.02 … 0.30 | black border, fraction of the side, on each side |
| `rotate` | 1, 2, 3, 5, 10, 15 | degrees, same canvas, black corners |
| `aspect` | 1.05, 1.10, 1.25, 1.50 | width stretched relative to height |
| `jpeg` | 95, 75, 50, 30, 15, 5 | JPEG quality |
| `release` | 1, 2, 3 | realistic re-release chains (below) |

Release chains: **1** = rescale 0.75 + JPEG 90 · **2** = squash to 299×299 (like the COVID-19
Radiography Database) + JPEG 75 · **3** = crop 0.05 + 299×299 + JPEG 50.

`python scripts/build_controls.py --sample data/sample/kermany_100 --preview` saves
`ladder_preview.png` with one image through every step.

## Patients

`patient_key()` gives the patient per image: NIH and Kermany use their own ids; RSNA's
`patientId` is per image, so the NIH patient from RSNA's mapping file is used instead (images
without a link get none); COVID-19 Radiography has no ids and is left out of the negative and
same-patient pairs. Negatives are drawn **within** one collection, as in the brief.

## Running it

```bash
# 100-image Kermany sample in the repo (no download needed)
python scripts/build_controls.py --sample data/sample/kermany_100 --demo --preview
# downloaded collections (uses the working cache, else the originals resized to 512 px)
python scripts/build_controls.py --collections kermany rsna --n-images 50 --n-neg 5000 --demo
```

Tables go to `<data root>/controls/` (or `<sample>/controls/`) and are reproducible from the
seed (`--seed`, default 0). `--demo` runs a toy baseline (correlation of 32×32 thumbnails) only
to show the calibration end to end.

**First result on the sample (toy baseline, threshold at FMR 0.0008 on 4,924 negatives):**
power 1.00 for every rescale, bit depth ≥ 3, JPEG down to quality 5, aspect change and release
chains 1–2, but **0.00 for crop ≥ 5 %, pad ≥ 5 % and rotation ≥ 10°**, and 0 of 26 same-patient
pairs. Geometry changes are what the real methods need to beat.
