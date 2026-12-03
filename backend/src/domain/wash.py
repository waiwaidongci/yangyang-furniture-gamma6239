"""Paired wash-method trial: lottery pairing, Gamma modelling and recommendation."""

from collections import defaultdict
from dataclasses import dataclass
import math

import numpy as np
from sklearn.linear_model import GammaRegressor
from sklearn.metrics import mean_gamma_deviance
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import number


NEW_ARM = "new"
CONTROL_ARM = "control"
TRAIN = "train"
HOLDOUT = "holdout"
MIN_TRAIN_ITEMS = 30
MIN_HOLDOUT_ITEMS = 4
PORTION_ML = 25
FEATURES = ("log1p(area_m2)", "absorbency_pct", "soil_grade", "retest_needed", "new_method")
RULE = {
    "comparison": "holdout_arm_means",
    "requires": ["measured_mean_lower", "estimated_mean_lower"],
    "operator": "<",
    "recommend_action": "adopt_new_wash_method",
    "fallback_action": "keep_control_wash_method",
}


def draw(items, new_method, control_method, seed, train_fraction=0.75):
    """Pair two pieces per fabric, assign one method per piece and split whole pairs."""
    if seed < 0:
        raise ValueError("The drawing seed must be non-negative.")
    if not 0 < train_fraction < 1:
        raise ValueError("The training fraction must be strictly between 0 and 1.")
    if len({item["item_id"] for item in items}) != len(items):
        raise ValueError("Item IDs must be unique within a trial.")
    by_fabric = defaultdict(list)
    for item in items:
        by_fabric[item["fabric"]].append(item)
    if not by_fabric:
        raise ValueError("A trial requires measured pieces to pair.")

    rng = np.random.default_rng(seed)
    pairs, drawn = [], []
    ordinal = 0
    for fabric in sorted(by_fabric):
        group = sorted(by_fabric[fabric], key=lambda row: row["item_id"])
        if len(group) % 2:
            raise ValueError(
                f"Fabric '{fabric}' contains {len(group)} pieces; two pieces per pair require an even count."
            )
        order = rng.permutation(len(group))
        shuffled = [group[int(index)] for index in order]
        local = []
        for offset in range(0, len(shuffled), 2):
            first, second = shuffled[offset], shuffled[offset + 1]
            if rng.random() < 0.5:
                new_item, control_item = first, second
            else:
                new_item, control_item = second, first
            local.append((new_item, control_item))

        if len(local) == 1:
            holdout_pairs = 0
        else:
            holdout_pairs = max(1, int(math.floor(len(local) * (1 - train_fraction))))
            holdout_pairs = min(holdout_pairs, len(local) - 1)
        selection = set(int(index) for index in rng.permutation(len(local))[:holdout_pairs])

        for index, (new_item, control_item) in enumerate(local):
            ordinal += 1
            pair_id = f"pair-{ordinal:03d}"
            split = HOLDOUT if index in selection else TRAIN
            pairs.append({"pair_id": pair_id, "ordinal": ordinal, "fabric": fabric, "split": split})
            for arm, item, method in (
                (NEW_ARM, new_item, new_method),
                (CONTROL_ARM, control_item, control_method),
            ):
                drawn.append({
                    "item_id": item["item_id"], "pair_id": pair_id, "fabric": fabric,
                    "area_m2": item["area_m2"], "absorbency_pct": item["absorbency_pct"],
                    "soil_grade": item["soil_grade"], "retest_needed": item["retest_needed"],
                    "queue_hours": item["queue_hours"], "arm": arm,
                    "assigned_method": method, "split": split,
                })

    train_items = sum(1 for item in drawn if item["split"] == TRAIN)
    holdout_items = sum(1 for item in drawn if item["split"] == HOLDOUT)
    if train_items < MIN_TRAIN_ITEMS:
        raise ValueError(
            f"The lottery left {train_items} training pieces; at least {MIN_TRAIN_ITEMS} are required."
        )
    if holdout_items < MIN_HOLDOUT_ITEMS:
        raise ValueError(
            f"The lottery left {holdout_items} held-out pieces; at least {MIN_HOLDOUT_ITEMS} are required."
        )
    return {"pairs": pairs, "items": drawn}


def _vector(row, is_new):
    return np.asarray([
        np.log1p(float(row["area_m2"])), float(row["absorbency_pct"]),
        float(row["soil_grade"]), float(row["retest_needed"]), 1.0 if is_new else 0.0,
    ], dtype=float)


@dataclass
class WashModel:
    """Gamma GLM carrying the original-arm indicator as a feature."""

    scaler: StandardScaler
    regressor: GammaRegressor
    training_items: int

    def estimate(self, row, is_new):
        values = self.scaler.transform(_vector(row, is_new).reshape(1, -1))
        value = float(self.regressor.predict(values)[0])
        if not math.isfinite(value):
            raise ValueError("The selected training measurements produced a non-finite estimate.")
        return max(value, 1e-9)

    def estimate_for_arm(self, row):
        return self.estimate(row, row["arm"] == NEW_ARM)


def fit(items):
    measured = [
        row for row in items
        if row["split"] == TRAIN and row.get("measured_ml") is not None
    ]
    if len(measured) < MIN_TRAIN_ITEMS:
        raise ValueError(
            f"Gamma regression requires at least {MIN_TRAIN_ITEMS} measured training pieces; "
            f"{len(measured)} are available."
        )
    if any(float(row["measured_ml"]) <= 0 for row in measured):
        raise ValueError("Measured training consumption must be strictly positive.")
    values = np.asarray(
        [_vector(row, row["arm"] == NEW_ARM) for row in measured], dtype=float,
    )
    targets = np.asarray([float(row["measured_ml"]) for row in measured], dtype=float)
    scaler = StandardScaler().fit(values)
    regressor = GammaRegressor(alpha=0.03, max_iter=500)
    regressor.fit(scaler.transform(values), targets)
    return WashModel(scaler, regressor, len(measured))


def portion_for(estimated_ml):
    """Fill up to the next whole 25 mL cup, never below one cup."""
    return max(PORTION_ML, int(math.ceil(float(estimated_ml) / PORTION_ML)) * PORTION_ML)


def _arm_statistics(rows):
    statistics = {}
    for arm in (NEW_ARM, CONTROL_ARM):
        group = [row for row in rows if row["arm"] == arm]
        if not group:
            raise ValueError(f"The trial contains no {arm} pieces in this split.")
        statistics[arm] = {
            "items": len(group),
            "measured_mean_ml": number(np.mean([float(row["measured_ml"]) for row in group])),
            "estimated_mean_ml": number(np.mean([float(row["estimated_ml"]) for row in group])),
        }
    return statistics


def analyze(trial, items):
    """Compare held-out arms only after every piece has been measured."""
    missing = [row["item_id"] for row in items if row.get("measured_ml") is None]
    if missing:
        raise ValueError(
            f"Every piece must be measured before a conclusion; {len(missing)} of {len(items)} are pending."
        )
    if not items:
        raise ValueError("The trial contains no pieces.")

    model = fit(items)
    for row in items:
        # The original lottery arm, not the dispensed method, defines the regression group.
        row["estimated_ml"] = model.estimate_for_arm(row)

    train = [row for row in items if row["split"] == TRAIN]
    holdout = [row for row in items if row["split"] == HOLDOUT]
    if not holdout:
        raise ValueError("The trial has no held-out pairs to compare.")
    train_stats = _arm_statistics(train)
    holdout_stats = _arm_statistics(holdout)

    new_s, control_s = holdout_stats[NEW_ARM], holdout_stats[CONTROL_ARM]
    measured_lower = new_s["measured_mean_ml"] < control_s["measured_mean_ml"]
    estimated_lower = new_s["estimated_mean_ml"] < control_s["estimated_mean_ml"]
    recommend = measured_lower and estimated_lower

    measured = np.asarray([float(row["measured_ml"]) for row in holdout], dtype=float)
    predicted = np.asarray([float(row["estimated_ml"]) for row in holdout], dtype=float)
    pair_basis = []
    by_pair = defaultdict(list)
    for row in holdout:
        by_pair[row["pair_id"]].append(row)
    for pair_id in sorted(by_pair):
        members = by_pair[pair_id]
        if len(members) != 2:
            raise ValueError(f"Held-out pair {pair_id} does not contain exactly two pieces.")
        new_row = next((row for row in members if row["arm"] == NEW_ARM), None)
        control_row = next((row for row in members if row["arm"] == CONTROL_ARM), None)
        if new_row is None or control_row is None:
            raise ValueError(f"Held-out pair {pair_id} must contain one new and one control piece.")
        pair_basis.append({
            "pair_id": pair_id, "fabric": new_row["fabric"],
            "new_item_id": new_row["item_id"], "control_item_id": control_row["item_id"],
            "new_measured_ml": number(new_row["measured_ml"]),
            "control_measured_ml": number(control_row["measured_ml"]),
            "measured_delta_ml": number(float(new_row["measured_ml"]) - float(control_row["measured_ml"])),
            "new_estimated_ml": number(new_row["estimated_ml"]),
            "control_estimated_ml": number(control_row["estimated_ml"]),
            "estimated_delta_ml": number(float(new_row["estimated_ml"]) - float(control_row["estimated_ml"])),
        })

    if recommend:
        reason = (
            f"Held-out {trial['new_method']} measured and estimated means are both lower than "
            f"{trial['control_method']}."
        )
    else:
        failed = []
        if not measured_lower:
            failed.append("measured mean is not lower")
        if not estimated_lower:
            failed.append("estimated mean is not lower")
        reason = (
            f"Held-out {trial['new_method']} is not recommended because the " + " and the ".join(failed)
            + f" compared with {trial['control_method']}."
        )

    return {
        "model": {
            "kind": "gamma_glm", "alpha": 0.03, "features": list(FEATURES),
            "training_items": model.training_items,
            "holdout_gamma_deviance": number(mean_gamma_deviance(measured, predicted)),
            "holdout_volume_mae_ml": number(np.mean(np.abs(measured - predicted))),
        },
        "train": train_stats,
        "holdout": holdout_stats,
        "decision": {
            "recommend_new_method": bool(recommend),
            "rule": RULE,
            "checks": {"measured_mean_lower": bool(measured_lower),
                       "estimated_mean_lower": bool(estimated_lower)},
            "reason": reason,
        },
        "holdout_pairs": pair_basis,
    }
