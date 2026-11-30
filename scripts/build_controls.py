#!/usr/bin/env python
"""Build the positive/negative control pair tables (task 03), optionally run a demo
calibration and save a contact sheet of the transformation ladder to check by eye.

    # on the 100-image Kermany sample that ships with the repo (no download needed)
    python scripts/build_controls.py --sample data/sample/kermany_100 --demo --preview

    # on the working cache of downloaded collections
    python scripts/build_controls.py --collections kermany covid rsna --demo

Writes to <out>/ (default: <data root>/controls/, or <sample>/controls/):
    positive_pairs.csv      image_id, op, strength
    negative_pairs.csv      image_id_a/b of different patients
    same_patient_pairs.csv  image_id_a/b of one patient
    ladder_preview.png      (--preview) one image through every ladder step
    demo_power.csv          (--demo) detection power of a toy baseline
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from chest_overlap import controls as C  # noqa: E402
from chest_overlap.cache import load_gray8, resize_long_side  # noqa: E402
from chest_overlap.config import data_root  # noqa: E402


def tiny_ncc(a: np.ndarray, b: np.ndarray, side: int = 32) -> float:
    """Toy baseline for the demo only: correlation of two 32x32 thumbnails."""
    import cv2

    x = cv2.resize(a, (side, side), interpolation=cv2.INTER_AREA).astype(float).ravel()
    y = cv2.resize(b, (side, side), interpolation=cv2.INTER_AREA).astype(float).ravel()
    x -= x.mean()
    y -= y.mean()
    d = np.linalg.norm(x) * np.linalg.norm(y)
    return float(x @ y / d) if d else 0.0


def load_frame(args) -> tuple[pd.DataFrame, C.ImageStore, Path]:
    if args.sample:
        sdir = Path(args.sample)
        df = pd.read_csv(sdir / "index.csv", dtype=str, keep_default_na=False)
        store = C.ImageStore(df, lambda r: load_gray8(sdir / r["sample_rel_path"])[0])
        return df, store, Path(args.out or sdir / "controls")

    from chest_overlap.inventory import load_index
    from chest_overlap.viewer import image_path

    root = data_root(args.data_root)
    df = load_index(args.collections, root)
    df = df[df["rel_path"] != ""].reset_index(drop=True)
    store = C.ImageStore(df, lambda r: resize_long_side(load_gray8(image_path(r, args.size, root))[0], args.size))
    return df, store, Path(args.out or root / "controls")


def preview(img: np.ndarray, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    steps = C.ladder_steps()
    cols = 7
    rows = -(-len(steps) // cols)
    fig, axes = plt.subplots(rows, cols, figsize=(2.2 * cols, 2.4 * rows))
    for ax in axes.flat:
        ax.axis("off")
    for ax, (op, s) in zip(axes.flat, steps):
        t = C.apply(img, op, s)
        ax.imshow(t, cmap="gray", vmin=0, vmax=255)
        ax.set_title(f"{op} {s:g}\n{t.shape[1]}x{t.shape[0]}", fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=80)
    plt.close(fig)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--sample", help="a data/sample/<name> folder with index.csv")
    src.add_argument("--collections", nargs="+", help="collections from the data root's index")
    p.add_argument("--data-root")
    p.add_argument("--size", type=int, default=512, help="working-cache size (default 512)")
    p.add_argument("--n-images", type=int, default=50, help="positive-control images per collection")
    p.add_argument("--n-neg", type=int, default=5000, help="negative pairs per collection")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--fmr", type=float, default=1e-3, help="target false-match rate for --demo")
    p.add_argument("--out")
    p.add_argument("--demo", action="store_true", help="calibrate a toy baseline and print its power")
    p.add_argument("--preview", action="store_true", help="save ladder_preview.png")
    args = p.parse_args(argv)

    df, store, out = load_frame(args)
    pos = C.positive_pairs(df, n_images=args.n_images, seed=args.seed)
    neg = C.negative_pairs(df, n_pairs=args.n_neg, seed=args.seed)
    same = C.same_patient_pairs(df, seed=args.seed)
    paths = C.save_tables(out, positive_pairs=pos, negative_pairs=neg, same_patient_pairs=same)
    print(f"images: {len(df)}  collections: {sorted(df['collection'].unique())}")
    print(f"positive pairs: {len(pos)} ({pos['image_id'].nunique()} images x {len(C.ladder_steps())} steps)")
    print(f"negative pairs: {len(neg)}   same-patient pairs: {len(same)}")
    for name, path in paths.items():
        print(f"  {name}: {path}")

    if args.preview:
        path = out / "ladder_preview.png"
        preview(store[pos["image_id"].iloc[0]], path)
        print(f"  ladder preview: {path}")

    if args.demo:
        neg_s = C.score_pairs(neg, store, tiny_ncc)
        thr, got = C.threshold_at_fmr(neg_s["score"], args.fmr)
        pos_s = C.score_positive(pos, store, tiny_ncc)
        table = C.power_table(pos_s, thr)
        table.to_csv(out / "demo_power.csv", index=False)
        fmr_txt = f"{got:.4f}" if got > 0 else f"< 1/{len(neg_s)}"
        print(f"\nDemo baseline tiny_ncc: threshold {thr:.4f}, false-match rate {fmr_txt} on {len(neg_s)} negatives")
        if len(same):
            same_s = C.score_pairs(same, store, tiny_ncc)
            print(f"same-patient pairs matched: {C.detection_power(same_s['score'], thr):.2f} of {len(same_s)}")
        print(table.to_string(index=False, float_format=lambda v: f"{v:.2f}"))
        print("\nMost similar 'different patient' pairs (check by eye):")
        print(C.top_negatives(neg_s, 5)[["image_id_a", "image_id_b", "score"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
