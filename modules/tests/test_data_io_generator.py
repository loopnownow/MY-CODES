"""t2357u: data_io splits use numpy.random.Generator derived from the run seed."""
from __future__ import annotations

import numpy as np

from modules.stats.data_io import _rng, _split_hc_frame, _split_index_list


def test_rng_returns_generator_not_randomstate():
    gen = _rng(66666)
    assert isinstance(gen, np.random.Generator)
    assert not isinstance(gen, np.random.RandomState)


def test_split_index_list_matches_generator_and_is_reproducible():
    a_tr, a_te = _split_index_list(range(20), 0.7, 66666)
    b_tr, b_te = _split_index_list(range(20), 0.7, 66666)
    assert a_tr == b_tr and a_te == b_te
    rng = np.random.default_rng(66666)
    order = rng.permutation(20)
    ids = np.arange(20)
    n_train = int(np.floor(20 * 0.7))
    assert a_tr == ids[order[:n_train]].tolist()
    assert a_te == ids[order[n_train:]].tolist()


def test_split_hc_frame_uses_same_generator_stream():
    import pandas as pd

    frame = pd.DataFrame({"x": range(10)})
    tr, te = _split_hc_frame(frame, 0.7, 42)
    rng = np.random.default_rng(42)
    order = rng.permutation(10)
    n_train = int(np.floor(10 * 0.7))
    expect_tr = frame.iloc[np.sort(order[:n_train])].reset_index(drop=True)
    expect_te = frame.iloc[np.sort(order[n_train:])].reset_index(drop=True)
    pd.testing.assert_frame_equal(tr, expect_tr)
    pd.testing.assert_frame_equal(te, expect_te)
