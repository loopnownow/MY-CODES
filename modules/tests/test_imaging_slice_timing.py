"""Slice-timing order and reference clamping."""

from __future__ import annotations

import pytest

from modules.imaging.slice_timing import build_slice_timing, scheme_order, spm_slice_order


def test_even_slices_are_acquired_first() -> None:
    order = scheme_order(36, "interleaved_even_first")
    assert order[:5] == (2, 4, 6, 8, 10)
    assert order[17] == 36
    assert order[18] == 1
    assert order[-1] == 35


def test_reference_is_the_last_slice() -> None:
    plan = build_slice_timing(36, "interleaved_even_first", "last")
    assert plan.reference == 36
    assert plan.reference_clamped is False


def test_reference_is_clamped_to_the_actual_slice_count() -> None:
    plan = build_slice_timing(35, "interleaved_even_first", 36)
    assert plan.reference == 35
    assert plan.reference_clamped is True
    assert any("clamped" in note for note in plan.notes)


def test_reference_below_one_is_clamped() -> None:
    plan = build_slice_timing(36, "interleaved_even_first", 0)
    assert plan.reference == 1
    assert plan.reference_clamped is True


def test_odd_first_scheme() -> None:
    assert scheme_order(5, "interleaved_odd_first") == (1, 3, 5, 2, 4)


def test_sequential_scheme() -> None:
    assert scheme_order(4, "sequential") == (1, 2, 3, 4)


def test_explicit_order_is_validated() -> None:
    plan = build_slice_timing(3, [2, 1, 3], 2)
    assert plan.order == (2, 1, 3)
    assert plan.scheme == "explicit"
    assert plan.reference == 2


def test_explicit_order_must_be_a_permutation() -> None:
    with pytest.raises(ValueError, match="permutation"):
        build_slice_timing(3, [1, 1, 2], 1)
    with pytest.raises(ValueError, match="expected 3"):
        build_slice_timing(3, [1, 2], 1)


def test_spm_order_string_is_one_based() -> None:
    plan = build_slice_timing(4, "interleaved_even_first", "last")
    assert spm_slice_order(plan) == "2 4 1 3"
