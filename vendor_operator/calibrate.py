"""Tune W1 thresholds against stockouts a brand has labelled by hand.

Labels CSV: sku_id, city, cause  (cause is one of the Cause values).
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


def calibrate(ds: Dataset, labels: dict[Key, Cause], window: int,
              osa_threshold: float = 0.8) -> CalibrationResult:
    if not labels:
        raise ValueError("need at least one labelled stockout to calibrate")
    best = None
    for fill in FILL_GRID:
        for spike in SPIKE_GRID:
            found = detect(ds, osa_threshold, window, fill_threshold=fill, spike_ratio=spike)
            predicted = {(f.sku_id, f.city): f.cause for f in found}
            # Highest accuracy wins; ties go to the setting closest to the defaults.
            distance = abs(fill - FILL_RATE_THRESHOLD) + abs(spike - SPIKE_RATIO) / 10
            score = (_accuracy(labels, predicted), -distance)
            if best is None or score > best[0]:
                best = (score, fill, spike, predicted)
    (acc, _), fill, spike, predicted = best
    return CalibrationResult(fill, spike, round(acc, 4), len(labels), confusion(labels, predicted))
