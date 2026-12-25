-- Migration additive du schema UUID v1. Aucun effacement de donnees.
-- Si des anomalies historiques existent sans detection_method, cette migration echoue
-- et annule ses changements: les classifier explicitement avant de poursuivre.
ALTER TABLE anomalies
    ADD COLUMN IF NOT EXISTS model_name TEXT,
    ADD COLUMN IF NOT EXISTS threshold DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS base_value DOUBLE PRECISION,
    ADD COLUMN IF NOT EXISTS detection_method TEXT,
    ADD COLUMN IF NOT EXISTS model_version TEXT,
    ADD COLUMN IF NOT EXISTS detection_details JSONB;
ALTER TABLE anomalies
    ALTER COLUMN anomaly_score DROP NOT NULL,
    ALTER COLUMN detection_method SET NOT NULL;
ALTER TABLE anomalies DROP CONSTRAINT IF EXISTS anomalies_detection_method_check;
ALTER TABLE anomalies ADD CONSTRAINT anomalies_detection_method_check
    CHECK (detection_method IN ('isolation_forest', 'rule_based'));
ALTER TABLE anomalies DROP CONSTRAINT IF EXISTS anomalies_detection_shape_check;
ALTER TABLE anomalies ADD CONSTRAINT anomalies_detection_shape_check CHECK (
    (detection_method = 'isolation_forest' AND model_name IS NOT NULL
        AND model_name IN ('equipements', 'interfaces')
        AND ((model_name = 'equipements' AND interface_id IS NULL) OR
             (model_name = 'interfaces' AND interface_id IS NOT NULL))
        AND model_version IS NOT NULL AND anomaly_score IS NOT NULL
        AND threshold IS NOT NULL AND base_value IS NOT NULL
        AND feature_contributions IS NOT NULL AND detection_details IS NULL)
    OR
    (detection_method = 'rule_based' AND interface_id IS NULL
        AND model_name IS NULL AND model_version IS NULL AND anomaly_score IS NULL
        AND threshold IS NULL AND base_value IS NULL
        AND feature_contributions IS NULL AND detection_details IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_anomalies_equipment_observation_method
    ON anomalies(equipement_id, observed_at, detection_method) WHERE interface_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_anomalies_interface_observation_method
    ON anomalies(interface_id, observed_at, detection_method) WHERE interface_id IS NOT NULL;
