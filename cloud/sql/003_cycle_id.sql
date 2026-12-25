-- Ajout du cycle de collecte aux trois tables de mesures.

ALTER TABLE mesures_snmp
    ADD COLUMN IF NOT EXISTS cycle_id BIGINT
    CHECK (cycle_id > 0);

ALTER TABLE mesures_icmp
    ADD COLUMN IF NOT EXISTS cycle_id BIGINT
    CHECK (cycle_id > 0);

ALTER TABLE mesures_interfaces
    ADD COLUMN IF NOT EXISTS cycle_id BIGINT
    CHECK (cycle_id > 0);


-- Prévention des doublons pour chaque cycle.

CREATE UNIQUE INDEX IF NOT EXISTS uq_snmp_cycle
    ON mesures_snmp (cycle_id, equipement_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_icmp_cycle
    ON mesures_icmp (cycle_id, equipement_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_interface_cycle
    ON mesures_interfaces (cycle_id, interface_id);
