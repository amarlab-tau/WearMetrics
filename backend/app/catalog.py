"""Metric definitions for display (label, section, chart kind, formatting, baseline floor).

WHICH device provides WHAT is not here: it lives in the app.provider_capability table
(source: app/capability_data.py). Per-provider display tweaks (scale bounds, decimals) are in
DISPLAY below because they depend on the vendor's scale, not on availability.
"""

PROVIDERS = {
    "whoop": {"vendor": "Whoop", "connector": "Whoop Developer API v2 via Open Wearables"},
    "polar": {"vendor": "Polar", "connector": "Polar AccessLink v3 via Open Wearables"},
    "garmin": {"vendor": "Garmin", "connector": "Garmin Health API via Open Wearables"},
}

# Every device provider a patient can be registered with (db.PATIENT_PROVIDERS). Only those in
# PROVIDERS above have verified capability rows and demo data; the others can be recorded now and
# get capability rows once their data is verified.
PATIENT_PROVIDER_LABELS = {
    "whoop": "Whoop", "polar": "Polar", "garmin": "Garmin", "oura": "Oura", "file_import": "File import",
}

SECTIONS = [
    ("daily", "Daily summary"),
    ("sleep", "Sleep"),
    ("activity", "Activity"),
    ("body", "Body"),
]

# Series types. Open Wearables integer ids where known; others app-local (>= 1000), mapped by code.
SERIES_TYPES = [
    (1, "heart_rate", "bpm"),
    (2, "resting_heart_rate", "bpm"),
    (7, "heart_rate_variability_rmssd", "ms"),
    (20, "oxygen_saturation", "percent"),
    (46, "skin_temperature", "celsius"),
    (50, "skin_temperature_deviation", "celsius"),
    (80, "steps", "count"),
    (81, "active_energy", "kcal"),
    (1001, "respiratory_rate", "brpm"),
    (1002, "active_time", "min"),
    (1004, "total_energy", "kcal"),
    (1005, "distance_walking_running", "m"),
    (1006, "resting_heart_rate_app", "bpm"),   # calculated by this app from continuous HR (not from Open Wearables)
]

METRICS = [
    {"key": "recovery", "raw": False, "label": "Recovery index (vendor)", "short": "Recovery", "section": "daily", "kind": "line",
     "decimals": 0, "floor": 5, "note": "Each vendor's proprietary readiness index. Different scales; never compare across devices."},
    {"key": "stress", "raw": False, "label": "Average stress level", "short": "Stress", "section": "daily", "kind": "line",
     "decimals": 0, "floor": 4, "bounds": (0, 100)},
    {"key": "sleep_duration", "label": "Sleep duration", "short": "Sleep", "section": "sleep", "kind": "line",
     "unit": "min", "format": "hm", "decimals": 0, "floor": 30},
    {"key": "sleep_stages", "label": "Sleep stages", "short": "Stages", "section": "sleep", "kind": "stages",
     "unit": "min", "overview": False},
    {"key": "sleep_score", "raw": False, "label": "Sleep score (vendor)", "short": "Sleep score", "section": "sleep", "kind": "line",
     "decimals": 0, "floor": 5, "bounds": (0, 100), "note": "Vendor-proprietary; scales and inputs differ by device."},
    {"key": "sleep_efficiency", "raw": False, "label": "Sleep efficiency", "short": "Efficiency", "section": "sleep", "kind": "line",
     "unit": "%", "decimals": 0, "floor": 3, "bounds": (0, 100)},
    {"key": "steps", "label": "Steps", "short": "Steps", "section": "activity", "kind": "line",
     "unit": "steps", "decimals": 0, "floor": 800},
    {"key": "distance", "label": "Distance", "short": "Distance", "section": "activity", "kind": "line",
     "unit": "km", "scale": 0.001, "decimals": 2, "floor": 0.5},
    {"key": "total_energy", "label": "Calories (total)", "short": "kcal", "section": "activity", "kind": "line",
     "unit": "kcal", "decimals": 0, "floor": 100},
    {"key": "active_energy", "label": "Active calories", "short": "Active kcal", "section": "activity", "kind": "line",
     "unit": "kcal", "decimals": 0, "floor": 60},
    {"key": "active_minutes", "label": "Active time", "short": "Active min", "section": "activity", "kind": "line",
     "unit": "min", "decimals": 0, "floor": 10},
    {"key": "strain", "raw": False, "label": "Strain / cardio load (vendor)", "short": "Strain", "section": "activity", "kind": "line",
     "decimals": 1, "floor": 1.5, "note": "Vendor-proprietary load scores; different scales."},
    {"key": "day_avg_hr", "label": "Average heart rate (day)", "short": "Day HR", "section": "activity", "kind": "line",
     "unit": "bpm", "decimals": 0, "floor": 3},
    {"key": "resting_hr_app", "label": "Resting heart rate, overnight (calculated by this app)", "short": "RHR (app)",
     "section": "body", "kind": "line", "unit": "bpm", "decimals": 0, "floor": 2,
     "note": "Lowest 30-minute average of continuous heart rate between 00:00 and 07:00 local time."},
    {"key": "resting_hr", "label": "Resting / overnight heart rate (device)", "short": "RHR", "section": "body", "kind": "line",
     "unit": "bpm", "decimals": 0, "floor": 2},
    {"key": "hrv", "label": "Heart-rate variability (RMSSD)", "short": "HRV", "section": "body", "kind": "line",
     "unit": "ms", "decimals": 0, "floor": 4},
    {"key": "respiratory_rate", "label": "Breathing rate", "short": "Breathing", "section": "body", "kind": "line",
     "unit": "br/min", "decimals": 1, "floor": 0.5},
    {"key": "spo2", "label": "Blood oxygen (SpO₂)", "short": "SpO₂", "section": "body", "kind": "line",
     "unit": "%", "decimals": 1, "floor": 1, "bounds": (0, 100)},
    {"key": "skin_temp", "label": "Skin temperature", "short": "Skin temp", "section": "body", "kind": "line",
     "unit": "°C", "decimals": 2, "floor": 0.25},
    {"key": "skin_temp_dev", "label": "Skin temperature deviation", "short": "Skin temp Δ", "section": "body", "kind": "line",
     "unit": "Δ°C", "decimals": 2, "floor": 0.25, "bounds": (None, None)},
    {"key": "ecg_hrv", "label": "Wrist ECG test: HRV", "short": "ECG HRV", "section": "body", "kind": "line",
     "unit": "ms", "decimals": 0, "floor": 5},
]

METRIC_BY_KEY = {m["key"]: m for m in METRICS}

# Per-provider display parameters for vendor scales (not availability).
DISPLAY = {
    ("recovery", "whoop"): {"bounds": (0, 100)},
    ("recovery", "polar"): {"bounds": (1, 6), "floor": 1, "decimals": 0},
    ("recovery", "garmin"): {"bounds": (0, 100)},
    ("strain", "whoop"): {"bounds": (0, 21)},
    ("strain", "polar"): {"floor": 8, "decimals": 0},
}


def display_for(metric_key: str, provider: str) -> dict:
    m = METRIC_BY_KEY[metric_key]
    d = {"decimals": m.get("decimals", 0), "floor": m.get("floor"), "bounds": m.get("bounds", (0, None))}
    d.update(DISPLAY.get((metric_key, provider), {}))
    d["bounds"] = list(d["bounds"])
    return d


def public_catalog():
    return {
        "sections": [{"key": k, "label": l} for k, l in SECTIONS],
        "metrics": [{k: m.get(k) for k in ("key", "label", "short", "section", "kind", "format", "unit", "note")}
                    | {"overview": m.get("overview", True), "raw": m.get("raw", True)} for m in METRICS],
        "providers": PROVIDERS,
        "patient_providers": [{"key": k, "label": v} for k, v in PATIENT_PROVIDER_LABELS.items()],
    }
