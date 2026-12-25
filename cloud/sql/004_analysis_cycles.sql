-- Identification du cycle dans les anomalies.

ALTER TABLE anomalies
    ADD COLUMN IF NOT EXISTS cycle_id BIGINT
    CHECK (cycle_id > 0);


-- Éviter les anomalies d'équipement dupliquées.

CREATE UNIQUE INDEX IF NOT EXISTS uq_anomalies_equipment_cycle
    ON anomalies (
        equipement_id,
        cycle_id,
        detection_method
    )
    WHERE interface_id IS NULL;


-- Éviter les anomalies d'interface dupliquées.

CREATE UNIQUE INDEX IF NOT EXISTS uq_anomalies_interface_cycle
    ON anomalies (
        interface_id,
        cycle_id,
        detection_method
    )
    WHERE interface_id IS NOT NULL;


-- Suivi des observations déjà analysées.

CREATE TABLE IF NOT EXISTS analysis_runs (

    equipement_id UUID NOT NULL
        REFERENCES equipements(id),

    cycle_id BIGINT NOT NULL
        CHECK (cycle_id > 0),

    completed_at TIMESTAMPTZ NOT NULL
        DEFAULT NOW(),

    counts JSONB NOT NULL
        DEFAULT '{}'::jsonb,

    PRIMARY KEY (equipement_id, cycle_id)

);
