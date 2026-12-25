CREATE TABLE IF NOT EXISTS equipements (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_id TEXT NOT NULL UNIQUE,
    hostname TEXT NOT NULL,
    device_type TEXT NOT NULL,
    management_ip INET NOT NULL
);

CREATE TABLE IF NOT EXISTS interfaces_reseau (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    equipement_id UUID NOT NULL REFERENCES equipements(id),
    if_name TEXT NOT NULL,
    ip_address INET,
    ip_mac MACADDR,
    if_index INTEGER CHECK (if_index > 0),
    UNIQUE (equipement_id, if_name),
    UNIQUE (id, equipement_id)
);

CREATE TABLE IF NOT EXISTS mesures_snmp (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    equipement_id UUID NOT NULL REFERENCES equipements(id),
    "timestamp" TIMESTAMPTZ NOT NULL,
    cpu_pct DOUBLE PRECISION CHECK (cpu_pct BETWEEN 0 AND 100),
    ram_pct DOUBLE PRECISION CHECK (ram_pct BETWEEN 0 AND 100),
    uptime_s DOUBLE PRECISION CHECK (uptime_s >= 0),
    UNIQUE (equipement_id, "timestamp")
);

CREATE TABLE IF NOT EXISTS mesures_interfaces (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    interface_id UUID NOT NULL REFERENCES interfaces_reseau(id),
    "timestamp" TIMESTAMPTZ NOT NULL,
    traffic_in_mb DOUBLE PRECISION CHECK (traffic_in_mb >= 0),
    traffic_out_mb DOUBLE PRECISION CHECK (traffic_out_mb >= 0),
    throughput_in_mbps DOUBLE PRECISION CHECK (throughput_in_mbps >= 0),
    throughput_out_mbps DOUBLE PRECISION CHECK (throughput_out_mbps >= 0),
    utilization_pct DOUBLE PRECISION CHECK (utilization_pct >= 0),
    UNIQUE (interface_id, "timestamp")
);

CREATE TABLE IF NOT EXISTS mesures_icmp (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    equipement_id UUID NOT NULL REFERENCES equipements(id),
    "timestamp" TIMESTAMPTZ NOT NULL,
    latency_avg_ms DOUBLE PRECISION CHECK (latency_avg_ms >= 0),
    packet_loss_pct DOUBLE PRECISION CHECK (packet_loss_pct BETWEEN 0 AND 100),
    rtt_variation_ms DOUBLE PRECISION CHECK (rtt_variation_ms >= 0),
    UNIQUE (equipement_id, "timestamp")
);

CREATE TABLE IF NOT EXISTS anomalies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    equipement_id UUID NOT NULL REFERENCES equipements(id),
    interface_id UUID,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    observed_at TIMESTAMPTZ NOT NULL,
    anomaly_score DOUBLE PRECISION NOT NULL,
    anomaly_type TEXT NOT NULL,
    metric_name TEXT,
    metric_value DOUBLE PRECISION,
    feature_contributions JSONB,
    FOREIGN KEY (interface_id, equipement_id)
        REFERENCES interfaces_reseau(id, equipement_id)
);

CREATE INDEX IF NOT EXISTS idx_interfaces_reseau_equipement
    ON interfaces_reseau (equipement_id);

CREATE INDEX IF NOT EXISTS idx_anomalies_equipement_observed
    ON anomalies (equipement_id, observed_at DESC);

CREATE INDEX IF NOT EXISTS idx_anomalies_interface_observed
    ON anomalies (interface_id, observed_at DESC)
    WHERE interface_id IS NOT NULL;
