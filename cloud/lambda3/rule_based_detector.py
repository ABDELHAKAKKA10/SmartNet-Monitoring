import math

WRAP_SECONDS = 2**32 / 100

def detect_uptime_anomaly(previous_uptime, current_uptime, previous_at, current_at):
    if any(v is None for v in (previous_uptime, current_uptime, previous_at, current_at)):
        return {"status": "insufficient_data", "is_anomaly": None}
    p, c = float(previous_uptime), float(current_uptime)
    elapsed = (current_at - previous_at).total_seconds()
    if not all(math.isfinite(v) for v in (p, c, elapsed)) or min(p, c) < 0 or elapsed <= 0:
        return {"status": "invalid_data", "is_anomaly": None}
    if max(p, c) >= WRAP_SECONDS:
        return {"status": "invalid_data", "is_anomaly": None}
    delta = c - p
    if delta >= 0:
        return {"status": "no_reset", "is_anomaly": False}
    tolerance = 5.0
    if elapsed < 600 and abs((WRAP_SECONDS - p + c) - elapsed) <= tolerance:
        return {"status": "possible_counter_wrap", "is_anomaly": None}
    return {
        "status": "potential_reset", "is_anomaly": True,
        "anomaly_type": "uptime_reset", "metric_name": "uptime_s", "metric_value": c,
        "detection_details": {"previous_uptime_s": p, "current_uptime_s": c,
            "delta_uptime_s": delta, "triggered_rule": "current_uptime < previous_uptime"}
    }
