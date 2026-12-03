import hashlib
import json

from src.database import pool
from src.domain import wash
from src.errors import Problem
from src.models import audit, wash as store


def checksum(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()


def _trial_or_404(conn, trial_id):
    trial = store.trial_by_id(conn, trial_id)
    if trial is None:
        raise Problem(404, "trial_missing", "Wash trial was not found.")
    return trial


def _summary(trial, pieces, pairs):
    return {
        "trial_id": trial["id"], "name": trial["name"],
        "new_method": trial["new_method"], "control_method": trial["control_method"],
        "seed": trial["seed"], "checksum": trial["checksum"], "created_at": trial["created_at"],
        "pieces": len(pieces), "pairs": len(pairs),
        "train_pieces": sum(1 for row in pieces if row["split"] == wash.TRAIN),
        "holdout_pieces": sum(1 for row in pieces if row["split"] == wash.HOLDOUT),
    }


def _trial_summary(conn, trial, pieces=None):
    pairs = store.pairs(conn, trial["id"])
    piece_rows = store.items(conn, trial["id"]) if pieces is None else pieces
    return _summary(trial, piece_rows, pairs)


def create_trial(data, actor_id):
    if data.new_method == data.control_method:
        raise Problem(422, "method_conflict", "The new and control methods must differ.")
    pieces = [piece.model_dump() for piece in data.pieces]
    try:
        draw = wash.draw(pieces, data.new_method, data.control_method, data.seed)
    except ValueError as error:
        raise Problem(422, "invalid_pairing", str(error)) from None
    digest = checksum({
        "name": data.name, "new_method": data.new_method,
        "control_method": data.control_method, "seed": data.seed, "pieces": pieces,
    })
    with pool.connection() as conn:
        existing = store.trial_by_name(conn, data.name)
        if existing is not None:
            if existing["checksum"] != digest:
                raise Problem(409, "trial_name_conflict", "That name already identifies a different trial.")
            return _trial_summary(conn, existing)
        inserted = store.insert_trial(
            conn, data.name, data.new_method, data.control_method, data.seed, digest, actor_id,
        )
        if inserted is None:
            raise Problem(409, "trial_name_conflict", "That name already identifies a different trial.")
        trial = store.trial_by_id(conn, inserted["id"])
        store.insert_pairs(conn, trial["id"], draw["pairs"])
        store.insert_items(conn, trial["id"], draw["items"])
        audit.record(conn, actor_id, "wash.trial_created", trial["id"],
                     {"pairs": len(draw["pairs"]), "pieces": len(draw["items"])})
        return _trial_summary(conn, trial)


def list_trials(limit, offset):
    with pool.connection() as conn:
        return [_trial_summary(conn, trial) for trial in store.list_trials(conn, limit, offset)]


def detail(trial_id):
    with pool.connection() as conn:
        trial = _trial_or_404(conn, trial_id)
        pieces = store.items(conn, trial_id)
        pair_rows = store.pairs(conn, trial_id)
    assignments = [
        {
            "item_id": row["item_id"], "pair_id": row["pair_id"], "fabric": row["fabric"],
            "arm": row["arm"], "assigned_method": row["assigned_method"],
            "split": row["split"], "measured_ml": row["measured_ml"],
        }
        for row in pieces
    ]
    return {**_summary(trial, pieces, pair_rows),
            "pair_draw": pair_rows, "piece_assignments": assignments}


def record_measurements(trial_id, batch, actor_id):
    with pool.connection() as conn:
        _trial_or_404(conn, trial_id)
        updated, unchanged = 0, 0
        for entry in batch.measurements:
            row = store.item(conn, trial_id, entry.item_id)
            if row is None:
                raise Problem(404, "item_missing", f"Piece {entry.item_id} is not part of this trial.")
            stored, accepted = store.record_measurement(
                conn, trial_id, entry.item_id, entry.measured_ml,
            )
            if not accepted:
                raise Problem(
                    409, "measurement_conflict",
                    f"Piece {entry.item_id} already has a different measurement.",
                )
            if row["measured_ml"] is None:
                updated += 1
            else:
                unchanged += 1
        audit.record(conn, actor_id, "wash.measured", trial_id,
                     {"updated": updated, "unchanged": unchanged})
    return {"trial_id": trial_id, "updated": updated, "unchanged": unchanged}


def read_analysis(trial_id):
    """Batch read-back of the recommendation evidence, computed from stored measurements."""
    with pool.connection() as conn:
        trial = _trial_or_404(conn, trial_id)
        pieces = store.items(conn, trial_id)
        pair_rows = store.pairs(conn, trial_id)
        dispense_rows = [dict(row) for row in store.dispenses(conn, trial_id)]
    base = {**_summary(trial, pieces, pair_rows), "dispenses": dispense_rows}
    pending = sum(1 for row in pieces if row["measured_ml"] is None)
    if pending:
        return {**base, "status": "pending_measurements", "pending_pieces": pending,
                "analysis": None}
    try:
        result = wash.analyze(trial, pieces)
    except ValueError as error:
        return {**base, "status": "insufficient_evidence", "pending_pieces": 0,
                "analysis": None, "detail": str(error)}
    return {**base, "status": "concluded", "pending_pieces": 0, "analysis": result}


def stock_levels():
    with pool.connection() as conn:
        return store.stock(conn)


def set_stock(data, actor_id):
    with pool.connection() as conn:
        row = store.set_stock(conn, data.method, data.stock_ml)
        audit.record(conn, actor_id, "wash.stock_set", data.method, {"stock_ml": data.stock_ml})
    return row


def dispense(trial_id, data, actor_id):
    """Estimate the method actually dispensed, fill whole cups, and draw stock exactly once."""
    with pool.connection() as conn:
        trial = _trial_or_404(conn, trial_id)
        store.lock_trial(conn, trial_id)
        replay = store.dispense_by_key(conn, trial_id, data.request_key)
        if replay is not None:
            if replay["item_id"] != data.item_id:
                raise Problem(409, "request_key_conflict",
                              "That request key already dispensed a different piece.")
            return {**_enrich(conn, replay), "replayed": True}
        piece = store.item(conn, trial_id, data.item_id)
        if piece is None:
            raise Problem(404, "item_missing", f"Piece {data.item_id} is not part of this trial.")
        if store.dispense_by_item(conn, trial_id, data.item_id) is not None:
            raise Problem(409, "already_dispensed",
                          f"Piece {data.item_id} was already dispensed under another request key.")

        pieces = store.items(conn, trial_id)
        try:
            model = wash.fit(pieces)
        except ValueError as error:
            raise Problem(409, "insufficient_training", str(error)) from None

        assigned_method = piece["assigned_method"]
        substituted = False
        dispensed_method = assigned_method
        needed = wash.portion_for(model.estimate_for_arm(piece))
        if store.stock_value(conn, assigned_method) < needed:
            alternative = (trial["control_method"] if assigned_method == trial["new_method"]
                           else trial["new_method"])
            alternative_estimate = model.estimate(piece, alternative == trial["new_method"])
            alternative_needed = wash.portion_for(alternative_estimate)
            if store.stock_value(conn, alternative) < alternative_needed:
                raise Problem(
                    409, "stock_short",
                    f"Neither {assigned_method} ({needed} mL) nor {alternative} "
                    f"({alternative_needed} mL) holds the needed cup.",
                )
            dispensed_method, substituted = alternative, True

        # The cup estimate follows the method actually handed out, not the lottery arm.
        estimate_ml = model.estimate(piece, dispensed_method == trial["new_method"])
        portion = wash.portion_for(estimate_ml)
        after = store.deliver_stock(conn, dispensed_method, portion)
        if after is None:
            raise Problem(409, "stock_short",
                          f"{dispensed_method} cannot cover the needed {portion} mL cup.")
        record = {
            "trial_id": trial_id, "item_id": data.item_id, "request_key": data.request_key,
            "assigned_arm": piece["arm"], "assigned_method": assigned_method,
            "dispensed_method": dispensed_method, "substituted": substituted,
            "estimated_ml": round(float(estimate_ml), 6), "portion_ml": portion,
            "stock_after_ml": after["stock_ml"],
            "training_items": model.training_items,
        }
        inserted = store.insert_dispense(conn, record)
        saved = conn.execute("SELECT * FROM wash_dispenses WHERE id=%s", (inserted["id"],)).fetchone()
        audit.record(conn, actor_id, "wash.dispensed", trial_id,
                     {"item_id": data.item_id, "dispensed_method": dispensed_method,
                      "substituted": substituted, "portion_ml": portion})
        return {**_enrich(conn, saved), "replayed": False}


def _enrich(conn, row):
    piece = store.item(conn, row["trial_id"], row["item_id"])
    return {"dispense_id": row["id"], **{key: row[key] for key in (
        "trial_id", "item_id", "request_key", "assigned_arm", "assigned_method",
        "dispensed_method", "substituted", "estimated_ml", "portion_ml",
        "stock_after_ml", "training_items", "created_at")},
        "pair_id": piece["pair_id"], "split": piece["split"]}
