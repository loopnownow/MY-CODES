"""Slice-timing plans for the all-Python resting-state chain.

Acquisition order is configuration, never a literal in the code.  The default
is interleaved even slices first, with the last slice as the reference; the
reference index is clamped to the actual slice count so a 34-slice series does
not produce a 36-slice plan.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

SCHEMES = ("interleaved_even_first", "interleaved_odd_first", "sequential")


@dataclass(frozen=True)
class SliceTimingPlan:
    n_slices: int
    order: tuple[int, ...]
    reference: int
    scheme: str
    reference_clamped: bool
    notes: tuple[str, ...] = ()


def scheme_order(n_slices: int, scheme: str) -> tuple[int, ...]:
    """Return 1-based acquisition indices for a named scheme."""
    if n_slices < 2:
        raise ValueError("n_slices must be >= 2")
    if scheme == "sequential":
        return tuple(range(1, n_slices + 1))
    if scheme not in {"interleaved_even_first", "interleaved_odd_first"}:
        raise ValueError(f"unknown slice order scheme: {scheme}")
    evens = list(range(2, n_slices + 1, 2))
    odds = list(range(1, n_slices + 1, 2))
    return tuple(evens + odds) if scheme == "interleaved_even_first" else tuple(odds + evens)


def reference_index(n_slices: int, reference: str | int) -> tuple[int, bool]:
    """Resolve the reference slice, clamping a numeric index to 1..n_slices."""
    if isinstance(reference, bool):
        raise ValueError("reference must be a name or an integer")
    if isinstance(reference, int):
        clamped = min(max(reference, 1), n_slices)
        return clamped, clamped != reference
    if reference == "first":
        return 1, False
    if reference == "last":
        return n_slices, False
    if reference == "middle":
        return (n_slices + 1) // 2, False
    raise ValueError(f"unknown slice reference: {reference}")


def build_slice_timing(
    n_slices: int,
    order: str | Sequence[int] = "interleaved_even_first",
    reference: str | int = "last",
) -> SliceTimingPlan:
    """Build and validate the acquisition order / reference pair."""
    if isinstance(order, str):
        indices = scheme_order(n_slices, order)
        scheme = order
    else:
        indices = tuple(int(v) for v in order)
        scheme = "explicit"
        if len(indices) != n_slices:
            raise ValueError(f"explicit slice order has {len(indices)} entries, expected {n_slices}")
        if sorted(indices) != list(range(1, n_slices + 1)):
            raise ValueError("explicit slice order must be a permutation of 1..n_slices")
    ref, clamped = reference_index(n_slices, reference)
    notes: list[str] = []
    if clamped:
        notes.append(f"reference {reference} clamped to {ref} for {n_slices} slices")
    notes.append("verify the acquisition order against the Siemens protocol before running")
    return SliceTimingPlan(n_slices, indices, ref, scheme, clamped, tuple(notes))


def spm_slice_order(plan: SliceTimingPlan) -> str:
    """SPM batch value for the acquisition order (1-based, space separated)."""
    return " ".join(str(v) for v in plan.order)


def siemens_checklist(plan: SliceTimingPlan, protocol_name: str = "") -> list[str]:
    """Return the items a human must confirm against the Siemens protocol."""
    label = f" ({protocol_name})" if protocol_name else ""
    return [
        f"protocol{label}: confirm the acquisition order is {plan.scheme}",
        f"protocol{label}: confirm the reference slice is {plan.reference} of {plan.n_slices}",
        "confirm the series has no omitted or duplicated slice before slice-timing correction",
        "confirm the TR used by slice timing matches the DICOM/ledger TR",
    ]
