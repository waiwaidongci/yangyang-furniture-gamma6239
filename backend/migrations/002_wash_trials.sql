CREATE TABLE wash_trials (
    id uuid PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (char_length(name) BETWEEN 3 AND 120),
    new_method text NOT NULL CHECK (char_length(new_method) BETWEEN 1 AND 32 AND new_method ~ '^[A-Za-z0-9._-]+$'),
    control_method text NOT NULL CHECK (char_length(control_method) BETWEEN 1 AND 32 AND control_method ~ '^[A-Za-z0-9._-]+$'),
    seed bigint NOT NULL CHECK (seed >= 0),
    checksum char(64) NOT NULL,
    created_by uuid NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (new_method <> control_method)
);

CREATE TABLE wash_trial_pairs (
    trial_id uuid NOT NULL REFERENCES wash_trials(id) ON DELETE CASCADE,
    pair_id text NOT NULL CHECK (pair_id ~ '^[A-Za-z0-9._-]+$'),
    ordinal integer NOT NULL CHECK (ordinal >= 1),
    fabric text NOT NULL CHECK (char_length(fabric) BETWEEN 1 AND 32 AND fabric ~ '^[A-Za-z0-9._-]+$'),
    split text NOT NULL CHECK (split IN ('train','holdout')),
    PRIMARY KEY (trial_id, pair_id),
    UNIQUE (trial_id, ordinal)
);

CREATE TABLE wash_trial_items (
    trial_id uuid NOT NULL REFERENCES wash_trials(id) ON DELETE CASCADE,
    item_id text NOT NULL CHECK (char_length(item_id) BETWEEN 1 AND 48 AND item_id ~ '^[A-Za-z0-9._-]+$'),
    pair_id text NOT NULL,
    fabric text NOT NULL CHECK (char_length(fabric) BETWEEN 1 AND 32 AND fabric ~ '^[A-Za-z0-9._-]+$'),
    area_m2 double precision NOT NULL CHECK (area_m2 BETWEEN 0.05 AND 25),
    absorbency_pct double precision NOT NULL CHECK (absorbency_pct BETWEEN 0 AND 100),
    soil_grade smallint NOT NULL CHECK (soil_grade BETWEEN 1 AND 5),
    retest_needed smallint NOT NULL CHECK (retest_needed BETWEEN 0 AND 1),
    queue_hours double precision NOT NULL CHECK (queue_hours BETWEEN 0 AND 72),
    arm text NOT NULL CHECK (arm IN ('new','control')),
    assigned_method text NOT NULL,
    split text NOT NULL CHECK (split IN ('train','holdout')),
    measured_ml double precision CHECK (measured_ml > 0 AND measured_ml <= 8000),
    measured_at timestamptz,
    PRIMARY KEY (trial_id, item_id),
    FOREIGN KEY (trial_id, pair_id) REFERENCES wash_trial_pairs(trial_id, pair_id),
    CHECK ((measured_ml IS NULL) = (measured_at IS NULL))
);

CREATE TABLE wash_stock (
    method text PRIMARY KEY CHECK (char_length(method) BETWEEN 1 AND 32 AND method ~ '^[A-Za-z0-9._-]+$'),
    stock_ml integer NOT NULL CHECK (stock_ml >= 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE wash_dispenses (
    id uuid PRIMARY KEY,
    trial_id uuid NOT NULL REFERENCES wash_trials(id) ON DELETE CASCADE,
    item_id text NOT NULL,
    request_key text NOT NULL CHECK (char_length(request_key) BETWEEN 1 AND 96),
    assigned_arm text NOT NULL CHECK (assigned_arm IN ('new','control')),
    assigned_method text NOT NULL,
    dispensed_method text NOT NULL,
    substituted boolean NOT NULL,
    estimated_ml double precision NOT NULL CHECK (estimated_ml > 0),
    portion_ml integer NOT NULL CHECK (portion_ml >= 25 AND portion_ml % 25 = 0),
    stock_after_ml integer NOT NULL CHECK (stock_after_ml >= 0),
    training_items integer NOT NULL CHECK (training_items >= 30),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (trial_id, item_id) REFERENCES wash_trial_items(trial_id, item_id),
    UNIQUE (trial_id, request_key),
    UNIQUE (trial_id, item_id)
);

CREATE INDEX wash_items_split ON wash_trial_items (trial_id, split);
CREATE INDEX wash_dispenses_trial ON wash_dispenses (trial_id, created_at);
