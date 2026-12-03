from uuid import uuid4
from zlib import crc32


DISPENSE_LOCK_NAMESPACE = 0x5750


def lock_trial(conn, trial_id):
    """Serialize dispensing for one trial so replays and stock draws cannot race."""
    key = (DISPENSE_LOCK_NAMESPACE << 32) | crc32(str(trial_id).encode())
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (key,))


def insert_trial(conn, name, new_method, control_method, seed, checksum, actor_id):
    return conn.execute(
        """INSERT INTO wash_trials(id,name,new_method,control_method,seed,checksum,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING
        RETURNING id""",
        (uuid4(), name, new_method, control_method, seed, checksum, actor_id),
    ).fetchone()


def trial_by_name(conn, name):
    return conn.execute("SELECT * FROM wash_trials WHERE name=%s", (name,)).fetchone()


def trial_by_id(conn, trial_id):
    return conn.execute("SELECT * FROM wash_trials WHERE id=%s", (trial_id,)).fetchone()


def list_trials(conn, limit, offset):
    return conn.execute(
        """SELECT id, name, new_method, control_method, seed, checksum, created_at
        FROM wash_trials ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
        (limit, offset),
    ).fetchall()


def insert_pairs(conn, trial_id, pairs):
    for pair in pairs:
        conn.execute(
            """INSERT INTO wash_trial_pairs(trial_id,pair_id,ordinal,fabric,split)
            VALUES (%s,%s,%s,%s,%s)""",
            (trial_id, pair["pair_id"], pair["ordinal"], pair["fabric"], pair["split"]),
        )


def insert_items(conn, trial_id, items):
    for item in items:
        measured = item.get("measured_ml")
        conn.execute(
            """INSERT INTO wash_trial_items(trial_id,item_id,pair_id,fabric,area_m2,
            absorbency_pct,soil_grade,retest_needed,queue_hours,arm,assigned_method,split,
            measured_ml,measured_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
            CASE WHEN %s::double precision IS NULL THEN NULL ELSE now() END)""",
            (trial_id, item["item_id"], item["pair_id"], item["fabric"], item["area_m2"],
             item["absorbency_pct"], item["soil_grade"], item["retest_needed"],
             item["queue_hours"], item["arm"], item["assigned_method"], item["split"],
             measured, measured),
        )


def items(conn, trial_id):
    return conn.execute(
        "SELECT * FROM wash_trial_items WHERE trial_id=%s ORDER BY item_id", (trial_id,),
    ).fetchall()


def item(conn, trial_id, item_id):
    return conn.execute(
        "SELECT * FROM wash_trial_items WHERE trial_id=%s AND item_id=%s", (trial_id, item_id),
    ).fetchone()


def pairs(conn, trial_id):
    return conn.execute(
        "SELECT pair_id, ordinal, fabric, split FROM wash_trial_pairs "
        "WHERE trial_id=%s ORDER BY ordinal", (trial_id,),
    ).fetchall()


def record_measurement(conn, trial_id, item_id, measured_ml):
    """Store a measurement once; an identical replay is accepted, a different one is rejected."""
    row = conn.execute(
        """UPDATE wash_trial_items SET measured_ml=%s, measured_at=now()
        WHERE trial_id=%s AND item_id=%s AND measured_ml IS NULL
        RETURNING measured_ml""",
        (measured_ml, trial_id, item_id),
    ).fetchone()
    if row is not None:
        return row, True
    existing = item(conn, trial_id, item_id)
    if existing is None:
        return None, False
    if existing["measured_ml"] == measured_ml:
        return existing, True
    return existing, False


def stock(conn):
    return conn.execute("SELECT method, stock_ml, updated_at FROM wash_stock ORDER BY method").fetchall()


def set_stock(conn, method, stock_ml):
    return conn.execute(
        """INSERT INTO wash_stock(method,stock_ml) VALUES (%s,%s)
        ON CONFLICT(method) DO UPDATE SET stock_ml=EXCLUDED.stock_ml, updated_at=now()
        RETURNING method, stock_ml, updated_at""",
        (method, stock_ml),
    ).fetchone()


def stock_value(conn, method):
    row = conn.execute("SELECT stock_ml FROM wash_stock WHERE method=%s", (method,)).fetchone()
    return row["stock_ml"] if row else 0


def deliver_stock(conn, method, portion_ml):
    """Conditionally draw a portion so concurrent dispensers cannot overdraw."""
    return conn.execute(
        """UPDATE wash_stock SET stock_ml=stock_ml-%s, updated_at=now()
        WHERE method=%s AND stock_ml >= %s RETURNING stock_ml""",
        (portion_ml, method, portion_ml),
    ).fetchone()


def dispense_by_key(conn, trial_id, request_key):
    return conn.execute(
        "SELECT * FROM wash_dispenses WHERE trial_id=%s AND request_key=%s",
        (trial_id, request_key),
    ).fetchone()


def dispense_by_item(conn, trial_id, item_id):
    return conn.execute(
        "SELECT * FROM wash_dispenses WHERE trial_id=%s AND item_id=%s",
        (trial_id, item_id),
    ).fetchone()


def insert_dispense(conn, record):
    return conn.execute(
        """INSERT INTO wash_dispenses(id,trial_id,item_id,request_key,assigned_arm,assigned_method,
        dispensed_method,substituted,estimated_ml,portion_ml,stock_after_ml,training_items)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (uuid4(), record["trial_id"], record["item_id"], record["request_key"],
         record["assigned_arm"], record["assigned_method"], record["dispensed_method"],
         record["substituted"], record["estimated_ml"], record["portion_ml"],
         record["stock_after_ml"], record["training_items"]),
    ).fetchone()


def dispenses(conn, trial_id):
    return conn.execute(
        "SELECT * FROM wash_dispenses WHERE trial_id=%s ORDER BY created_at, id", (trial_id,),
    ).fetchall()
