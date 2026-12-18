"""Tune W1 thresholds against stockouts a brand has labelled by hand.

Labels CSV: sku_id, city, cause  (cause is one of the Cause values).

`accuracy` is in-sample: thresholds are chosen on the same labels they are
scored on, so it flatters. `loo_accuracy` is the honest figure: each label is
predicted by thresholds tuned on all the *other* labels (leave-one-out).
"""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .models import Cause, Dataset
from .rca import FILL_RATE_THRESHOLD, SPIKE_RATIO, detect

Key = tuple[str, str]
FILL_GRID = tuple(round(0.5 + 0.05 * i, 2) for i in range(10))  # 0.50 .. 0.95
SPIKE_GRID = (1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)


@dataclass(frozen=True)
class CalibrationResult:
    fill_threshold: float
    spike_ratio: float
    accuracy: float
    labelled: int
    confusion: dict[tuple[str, str], int]
    loo_accuracy: float | None = None  # None when fewer than 2 labels
    recall_by_cause: dict[str, float] | None = None


def load_labels(path: str | Path) -> dict[Key, Cause]:
    labels = {}
    with Path(path).open(newline="", encoding="utf-8-sig") as fh:
        for line, row in enumerate(csv.DictReader(fh), start=2):
            try:
                labels[(row["sku_id"].strip(), row["city"].strip())] = Cause(row["cause"].strip())
            except (KeyError, ValueError) as exc:
                raise ValueError(f"{Path(path).name} line {line}: bad label ({exc})") from exc
    return labels


def confusion(truth: dict[Key, Cause], predicted: dict[Key, Cause]) -> dict[tuple[str, str], int]:
    return dict(Counter((t.value, predicted[k].value if k in predicted else "not_detected")
                        for k, t in truth.items()))


def _accuracy(truth: dict[Key, Cause], predicted: dict[Key, Cause]) -> float:
    return sum(predicted.get(k) == v for k, v in truth.items()) / len(truth)


def _score(labels: dict[Key, Cause], predicted: dict[Key, Cause], fill: float,
           spike: float) -> tuple[float, float]:
    # Highest accuracy wins; ties go to the setting closest to the defaults.
    distance = abs(fill - FILL_RATE_THRESHOLD) + abs(spike - SPIKE_RATIO) / 10
    return (_accuracy(labels, predicted), -distance)


def _best(grid: list[tuple[float, float, dict[Key, Cause]]], labels: dict[Key, Cause]):
    return max(grid, key=lambda g: _score(labels, g[2], g[0], g[1]))


def _loo(grid, labels: dict[Key, Cause]) -> float | None:
    if len(labels) < 2:
        return None
    hits = 0
    for key, cause in labels.items():
        rest = {k: v for k, v in labels.items() if k != key}
        hits += _best(grid, rest)[2].get(key) == cause
    return round(hits / len(labels), 4)


def _recall(labels: dict[Key, Cause], predicted: dict[Key, Cause]) -> dict[str, float]:
    out = {}
    for cause in sorted({c.value for c in labels.values()}):
        keys = [k for k, v in labels.items() if v.value == cause]
        out[cause] = round(sum(predicted.get(k) == labels[k] for k in keys) / len(keys), 4)
    return out


def calibrate(ds: Dataset, labels: dict[Key, Cause], window: int,
              osa_threshold: float = 0.8) -> CalibrationResult:
    if not labels:
        raise ValueError("need at least one labelled stockout to calibrate")
    grid = []
    for fill in FILL_GRID:
        for spike in SPIKE_GRID:
            found = detect(ds, osa_threshold, window, fill_threshold=fill, spike_ratio=spike)
            grid.append((fill, spike, {(f.sku_id, f.city): f.cause for f in found}))
    fill, spike, predicted = _best(grid, labels)
    return CalibrationResult(fill, spike, round(_accuracy(labels, predicted), 4), len(labels),
                             confusion(labels, predicted), _loo(grid, labels),
                             _recall(labels, predicted))
