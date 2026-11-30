"""Run with:  python -m pytest tests"""

import numpy as np
import pandas as pd
import pytest

from chest_overlap import controls as C


@pytest.fixture
def img():
    rng = np.random.default_rng(0)
    return rng.integers(0, 256, size=(400, 512), dtype=np.uint8)


@pytest.mark.parametrize("op,s", C.ladder_steps())
def test_every_step_returns_gray_uint8_and_is_deterministic(img, op, s):
    a, b = C.apply(img, op, s), C.apply(img, op, s)
    assert a.dtype == np.uint8 and a.ndim == 2 and a.size > 0
    assert np.array_equal(a, b)


def test_shapes(img):
    assert C.apply(img, "none", 0).shape == img.shape
    assert C.apply(img, "rescale", 0.5).shape == (200, 256)
    assert C.apply(img, "crop", 0.1).shape == (320, 410)
    assert C.apply(img, "pad", 0.1).shape == (480, 614)
    assert C.apply(img, "rotate", 5).shape == img.shape
    assert C.apply(img, "aspect", 1.5).shape == (400, 768)
    assert C.apply(img, "release", 2).shape == (299, 299)


def test_bits_levels(img):
    assert len(np.unique(C.apply(img, "bits", 2))) == 4
    assert C.apply(img, "bits", 2).max() == 255


def test_unknown_op(img):
    with pytest.raises(ValueError):
        C.apply(img, "sharpen", 1)


def _frame():
    return pd.DataFrame(
        {
            "collection": ["k"] * 6 + ["covid"] * 3 + ["rsna"] * 3,
            "image_id": [f"i{n}" for n in range(12)],
            "patient_id": ["p1", "p1", "p2", "p3", "p3", "p4", "", "", "", "rsna:a", "rsna:b", "rsna:c"],
            "linked_nih_patient_id": [""] * 9 + ["nih:1", "nih:1", ""],
            "split": ["train", "test", "train", "train", "train", "test"] + [""] * 6,
        }
    )


def test_patient_key_rsna_uses_nih_link_and_drops_per_image_ids():
    k = C.patient_key(_frame())
    assert list(k[9:]) == ["nih:1", "nih:1", ""]
    assert list(k[6:9]) == ["", "", ""]


def test_negative_pairs_are_different_patients_and_skip_covid():
    neg = C.negative_pairs(_frame(), n_pairs=None)
    assert (neg["patient_a"] != neg["patient_b"]).all()
    assert "covid" not in set(neg["collection"])
    assert len(neg[neg.collection == "k"]) == 15 - 2  # all pairs minus p1-p1, p3-p3


def test_same_patient_pairs():
    same = C.same_patient_pairs(_frame())
    got = set(zip(same.image_id_a, same.image_id_b))
    assert got == {("i0", "i1"), ("i3", "i4"), ("i9", "i10")}


def test_negative_sampling_is_reproducible_and_capped():
    df = pd.DataFrame(
        {"collection": "k", "image_id": [f"i{n}" for n in range(300)],
         "patient_id": [f"p{n // 2}" for n in range(300)], "split": "train"}
    )
    a = C.negative_pairs(df, n_pairs=500, seed=1)
    b = C.negative_pairs(df, n_pairs=500, seed=1)
    assert len(a) == 500 and a.equals(b)
    assert not a.duplicated(["image_id_a", "image_id_b"]).any()


def test_threshold_at_fmr():
    neg = np.arange(1000) / 1000  # 0.000 .. 0.999
    thr, got = C.threshold_at_fmr(neg, 0.01)
    assert thr == pytest.approx(0.990) and got == pytest.approx(0.01)
    assert ((neg >= thr).mean()) <= 0.01
    thr0, got0 = C.threshold_at_fmr(neg, 0.0)
    assert thr0 > 0.999 and got0 == 0.0


def test_threshold_with_ties_never_exceeds_target():
    neg = np.array([0.1] * 95 + [0.9] * 5)
    thr, got = C.threshold_at_fmr(neg, 0.01)
    assert got <= 0.01 and thr > 0.9


def test_power_table_orders_mild_to_strong():
    pos = pd.DataFrame({"op": ["jpeg"] * 3, "strength": [5, 95, 50], "score": [0.1, 0.9, 0.5]})
    t = C.power_table(pos, 0.4)
    assert list(t["strength"]) == [95, 50, 5]
    assert list(t["power"]) == [1.0, 1.0, 0.0]
