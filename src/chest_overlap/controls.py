"""Positive and negative controls, and threshold calibration (project task 03).

Every matching method is judged on the same three fixed sets of pairs:

* **Positive control**: an image paired with a copy of itself that we degraded on
  purpose with one operation from :data:`LADDER` (rescale, bit depth, crop, pad,
  rotate, aspect change, JPEG, and realistic re-release chains). We know these
  are the same image, so the fraction a method finds is its *detection power*.
* **Negative control**: two images of *different* patients inside one
  collection, according to the patient ids the release distributes. The
  fraction a method calls a match is its *false-match rate* (FMR).
* **Same-patient pairs**: two *different* images of one patient (task 05).

The threshold of each method is set once on the negative control at a stated FMR
(:func:`threshold_at_fmr`) and then held fixed for everything else.

Pair tables are plain CSVs with image ids, drawn with a fixed seed, so every
teammate scores exactly the same pairs. Transformations are deterministic and
applied on the fly to the 512 px working-cache image, so nothing extra is
written to disk.

Score convention: a method returns a *similarity*, higher = more alike, and a
pair counts as a match when ``score >= threshold``. For a distance (e.g. the
Hamming distance of two hashes) pass its negative.

    from chest_overlap import controls as C
    pos = C.positive_pairs(df, n_images=50)
    neg = C.negative_pairs(df, n_pairs=5000)
"""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Callable, Iterable

import cv2
import numpy as np
import pandas as pd

# --------------------------------------------------------------------------- #
# The transformation ladder
# --------------------------------------------------------------------------- #
# Strengths go from mild to strong. They are the steps of the persistence curve
# (task 05): "at which strength does a method lose the match?"
LADDER: dict[str, list[float]] = {
    # longer side multiplied by this factor (area interpolation)
    "rescale": [0.75, 0.5, 0.35, 0.25, 0.125],
    # grey levels reduced to 2**bits, then stretched back to 0..255
    "bits": [7, 6, 5, 4, 3, 2],
    # fraction removed from EACH side, centred
    "crop": [0.02, 0.05, 0.10, 0.15, 0.20, 0.25],
    # fraction of the side added as a black border on EACH side
    "pad": [0.02, 0.05, 0.10, 0.20, 0.30],
    # degrees counter-clockwise, same canvas, black corners
    "rotate": [1, 2, 3, 5, 10, 15],
    # width stretched by this factor relative to height (re-releases that force a
    # fixed shape, e.g. 299x299 in the COVID-19 Radiography Database)
    "aspect": [1.05, 1.10, 1.25, 1.50],
    # JPEG quality (lower = stronger compression)
    "jpeg": [95, 75, 50, 30, 15, 5],
    # realistic re-release chains, see RELEASE_CHAINS
    "release": [1, 2, 3],
}

# Ops whose strength gets *stronger* as the number gets *smaller*.
DESCENDING = {"rescale", "bits", "jpeg"}

RELEASE_CHAINS: dict[int, list[tuple[str, float]]] = {
    1: [("rescale", 0.75), ("jpeg", 90)],
    2: [("square", 299), ("jpeg", 75)],
    3: [("crop", 0.05), ("square", 299), ("jpeg", 50)],
}


def _rescale(img: np.ndarray, factor: float) -> np.ndarray:
    h, w = img.shape
    size = (max(1, round(w * factor)), max(1, round(h * factor)))
    interp = cv2.INTER_AREA if factor < 1 else cv2.INTER_LINEAR
    return cv2.resize(img, size, interpolation=interp)


def _bits(img: np.ndarray, bits: float) -> np.ndarray:
    b = int(bits)
    levels = 2**b - 1
    q = img.astype(np.uint16) >> (8 - b)
    return np.rint(q * (255.0 / levels)).astype(np.uint8)


def _crop(img: np.ndarray, frac: float) -> np.ndarray:
    h, w = img.shape
    dh, dw = int(round(h * frac)), int(round(w * frac))
    return img[dh : h - dh, dw : w - dw].copy()


def _pad(img: np.ndarray, frac: float) -> np.ndarray:
    h, w = img.shape
    dh, dw = int(round(h * frac)), int(round(w * frac))
    return cv2.copyMakeBorder(img, dh, dh, dw, dw, cv2.BORDER_CONSTANT, value=0)


def _rotate(img: np.ndarray, deg: float) -> np.ndarray:
    h, w = img.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), float(deg), 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def _aspect(img: np.ndarray, factor: float) -> np.ndarray:
    h, w = img.shape
    return cv2.resize(img, (max(1, round(w * factor)), h), interpolation=cv2.INTER_LINEAR)


def _square(img: np.ndarray, side: float) -> np.ndarray:
    s = int(side)
    h, w = img.shape
    interp = cv2.INTER_AREA if s < max(h, w) else cv2.INTER_LINEAR
    return cv2.resize(img, (s, s), interpolation=interp)


def _jpeg(img: np.ndarray, quality: float) -> np.ndarray:
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)


def _release(img: np.ndarray, level: float) -> np.ndarray:
    for op, strength in RELEASE_CHAINS[int(level)]:
        img = apply(img, op, strength)
    return img


_OPS: dict[str, Callable[[np.ndarray, float], np.ndarray]] = {
    "none": lambda img, _s: img.copy(),
    "rescale": _rescale,
    "bits": _bits,
    "crop": _crop,
    "pad": _pad,
    "rotate": _rotate,
    "aspect": _aspect,
    "square": _square,
    "jpeg": _jpeg,
    "release": _release,
}


def apply(img: np.ndarray, op: str, strength: float) -> np.ndarray:
    """Apply one transformation to a 2-D uint8 image. Deterministic."""
    if img.dtype != np.uint8 or img.ndim != 2:
        raise ValueError("expected a 2-D uint8 grey image")
    try:
        fn = _OPS[op]
    except KeyError:
        raise ValueError(f"unknown op '{op}'; choose from {sorted(_OPS)}") from None
    return fn(img, strength)


def ladder_steps(ops: Iterable[str] | None = None) -> list[tuple[str, float]]:
    """All (op, strength) steps of the ladder, plus ('none', 0) as a sanity check."""
    ops = list(ops) if ops is not None else list(LADDER)
    return [("none", 0)] + [(op, s) for op in ops for s in LADDER[op]]


# --------------------------------------------------------------------------- #
# Patients
# --------------------------------------------------------------------------- #
def patient_key(df: pd.DataFrame) -> pd.Series:
    """Best available patient identifier per image ('' = unknown).

    RSNA's own patientId is unique per image, so where RSNA's mapping links the
    image to ChestX-ray14 the NIH patient id is used instead. COVID-19
    Radiography distributes no patient ids, so it gets ''.
    """
    key = df["patient_id"].fillna("").astype(str)
    if "linked_nih_patient_id" in df:
        linked = df["linked_nih_patient_id"].fillna("").astype(str)
        key = key.where(linked == "", linked)
    key = key.where(df["collection"] != "rsna", key.where(key.str.startswith("nih:"), ""))
    return key


# --------------------------------------------------------------------------- #
# Pair tables
# --------------------------------------------------------------------------- #
def positive_pairs(
    df: pd.DataFrame, n_images: int = 50, seed: int = 0, ops: Iterable[str] | None = None
) -> pd.DataFrame:
    """One row per (image, op, strength): the image against its degraded copy.

    Images are drawn per collection (``n_images`` from each) with a fixed seed.
    """
    rng = np.random.default_rng(seed)
    steps = ladder_steps(ops)
    rows = []
    for col, g in df.groupby("collection", sort=True):
        picked = g.iloc[np.sort(rng.choice(len(g), size=min(n_images, len(g)), replace=False))]
        for image_id in picked["image_id"]:
            for op, s in steps:
                rows.append({"collection": col, "image_id": image_id, "op": op, "strength": s})
    return pd.DataFrame(rows, columns=["collection", "image_id", "op", "strength"])


def _pairs_by(df: pd.DataFrame, same: bool, n_pairs: int | None, rng: np.random.Generator) -> pd.DataFrame:
    rows = []
    for col, g in df.groupby("collection", sort=True):
        keys = patient_key(g).to_numpy()
        ids = g["image_id"].to_numpy()
        splits = g["split"].fillna("").astype(str).to_numpy()
        known = np.flatnonzero(keys != "")
        if len(known) < 2:
            print(f"  {col}: no patient ids, skipped")
            continue
        if same:
            cand = [
                (i, j)
                for _, idx in pd.Series(known).groupby(keys[known]).groups.items()
                if len(idx) > 1
                for i, j in itertools.combinations(sorted(known[list(idx)]), 2)
            ]
            if n_pairs is not None and len(cand) > n_pairs:
                cand = [cand[k] for k in np.sort(rng.choice(len(cand), n_pairs, replace=False))]
        else:
            cand = _sample_different(keys, known, n_pairs, rng)
        for i, j in cand:
            rows.append(
                {
                    "collection": col,
                    "image_id_a": ids[i], "image_id_b": ids[j],
                    "patient_a": keys[i], "patient_b": keys[j],
                    "split_a": splits[i], "split_b": splits[j],
                }
            )
    cols = ["collection", "image_id_a", "image_id_b", "patient_a", "patient_b", "split_a", "split_b"]
    return pd.DataFrame(rows, columns=cols)


def _sample_different(keys, known, n_pairs, rng) -> list[tuple[int, int]]:
    n = len(known)
    total = n * (n - 1) // 2
    if n_pairs is None or n_pairs >= total // 2:
        allp = [(i, j) for i, j in itertools.combinations(known, 2) if keys[i] != keys[j]]
        if n_pairs is not None and len(allp) > n_pairs:
            allp = [allp[k] for k in np.sort(rng.choice(len(allp), n_pairs, replace=False))]
        return allp
    seen: set[tuple[int, int]] = set()
    for _ in range(1000):
        if len(seen) >= n_pairs:
            break
        a = rng.choice(known, size=2 * (n_pairs - len(seen)) + 16)
        b = rng.choice(known, size=len(a))
        for i, j in zip(a, b):
            if i == j or keys[i] == keys[j]:
                continue
            seen.add((min(i, j), max(i, j)))
            if len(seen) == n_pairs:
                break
    return sorted(seen)


def negative_pairs(df: pd.DataFrame, n_pairs: int | None = 5000, seed: int = 0) -> pd.DataFrame:
    """Pairs of images of *different* patients, within each collection.

    ``n_pairs`` per collection (None = all). Collections without patient ids
    (COVID-19 Radiography) are skipped. Caveat: two different patient ids can
    still hide a duplicate image; that is exactly what the project looks for,
    so such pairs show up as the strongest negatives and must be checked by eye
    (:func:`top_negatives`).
    """
    return _pairs_by(df, same=False, n_pairs=n_pairs, rng=np.random.default_rng(seed))


def same_patient_pairs(df: pd.DataFrame, n_pairs: int | None = None, seed: int = 0) -> pd.DataFrame:
    """Pairs of two different images of one patient, within each collection."""
    return _pairs_by(df, same=True, n_pairs=n_pairs, rng=np.random.default_rng(seed))


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #
Similarity = Callable[[np.ndarray, np.ndarray], float]


class ImageStore:
    """Loads images by id once and keeps them in memory (fine for controls)."""

    def __init__(self, df: pd.DataFrame, loader: Callable[[pd.Series], np.ndarray]):
        self._rows = df.set_index("image_id", drop=False)
        self._loader = loader
        self._cache: dict[str, np.ndarray] = {}

    def __getitem__(self, image_id: str) -> np.ndarray:
        if image_id not in self._cache:
            self._cache[image_id] = self._loader(self._rows.loc[image_id])
        return self._cache[image_id]


def score_positive(pairs: pd.DataFrame, store: ImageStore, similarity: Similarity) -> pd.DataFrame:
    out = pairs.copy()
    out["score"] = [
        float(similarity(store[i], apply(store[i], op, s)))
        for i, op, s in zip(pairs["image_id"], pairs["op"], pairs["strength"])
    ]
    return out


def score_pairs(pairs: pd.DataFrame, store: ImageStore, similarity: Similarity) -> pd.DataFrame:
    out = pairs.copy()
    out["score"] = [float(similarity(store[a], store[b])) for a, b in zip(pairs["image_id_a"], pairs["image_id_b"])]
    return out


# --------------------------------------------------------------------------- #
# Calibration
# --------------------------------------------------------------------------- #
def threshold_at_fmr(neg_scores: Iterable[float], fmr: float = 1e-3) -> tuple[float, float]:
    """Lowest threshold whose false-match rate on the negatives is <= ``fmr``.

    Returns ``(threshold, achieved_fmr)``; a pair matches when ``score >= threshold``.
    With n negatives the smallest FMR that can be shown is 0 out of n, i.e.
    "below 1/n"; report it that way rather than as exactly ``fmr``.
    """
    s = np.sort(np.asarray(list(neg_scores), dtype=float))
    if s.size == 0:
        raise ValueError("no negative scores")
    uniq = np.unique(s)
    # fraction of negatives >= each candidate threshold
    rates = (s.size - np.searchsorted(s, uniq, side="left")) / s.size
    ok = np.flatnonzero(rates <= fmr)
    if ok.size:
        return float(uniq[ok[0]]), float(rates[ok[0]])
    return float(np.nextafter(uniq[-1], np.inf)), 0.0


def detection_power(pos_scores: Iterable[float], threshold: float) -> float:
    s = np.asarray(list(pos_scores), dtype=float)
    return float((s >= threshold).mean()) if s.size else float("nan")


def power_table(pos_scored: pd.DataFrame, threshold: float) -> pd.DataFrame:
    """Detection power per op and strength (rows ordered mild -> strong)."""
    t = (
        pos_scored.assign(found=pos_scored["score"] >= threshold)
        .groupby(["op", "strength"], sort=False)["found"]
        .agg(power="mean", n="size")
        .reset_index()
    )
    order = {op: i for i, op in enumerate(["none", *LADDER])}
    t["_o"] = t["op"].map(order)
    t["_s"] = np.where(t["op"].isin(DESCENDING), -t["strength"], t["strength"])
    return t.sort_values(["_o", "_s"]).drop(columns=["_o", "_s"]).reset_index(drop=True)


def top_negatives(neg_scored: pd.DataFrame, k: int = 10) -> pd.DataFrame:
    """The most similar 'different patient' pairs: look at these by eye."""
    return neg_scored.sort_values("score", ascending=False).head(k)


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
def save_tables(out_dir: Path, **tables: pd.DataFrame) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, t in tables.items():
        p = out_dir / f"{name}.csv"
        t.to_csv(p, index=False)
        paths[name] = p
    return paths
