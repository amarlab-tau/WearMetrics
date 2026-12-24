"""Verified provider capabilities. The single source for app.provider_capability (synced at start-up).

Verified 2026-12-09 against:
  * Whoop Developer API v2 docs + OpenAPI spec (developer.whoop.com)
  * Polar AccessLink v3 docs (polar.com/accesslink-api)
  * Open Wearables provider code, main branch:
    backend/app/services/providers/{whoop,polar,garmin}/{coverage.py,data_247.py}
Garmin's official Health API field spec is behind the developer-portal login (program reopened
21 Oct 2026). Garmin rows are verified against Open Wearables' Garmin integration only.

verification:
  official_docs   vendor's public API docs (and Open Wearables' mapping agrees)
  open_wearables  Open Wearables' production mapping only (official spec not publicly readable)
  unconfirmed     plausible but not confirmed by either source (e.g. which watch model has a sensor)
  this_app        calculated by this application from the device's raw data (owner "this_app")

device_model '*' = every model of that provider; a model-specific row overrides it.
ow_target grammar (see derive.py):
  series:<code>                  daily/nightly value (window > 5 min or none)
  series:<code>@spot             spot test (window <= 5 min)
  health_score:<category>        vendor score value
  health_score_component:<category>:<key>
  sleep:<sleep_details column>   sleep_stages = deep/light/REM/awake totals
  event_record:<category>        not a daily value (workouts)
"""
from datetime import date

VERIFIED_ON = date(2026, 12, 9)

WHOOP_API = "https://developer.whoop.com/api"
WHOOP_CYCLE = "https://developer.whoop.com/docs/developing/user-data/cycle"
WHOOP_RECOVERY = "https://developer.whoop.com/docs/developing/user-data/recovery"
WHOOP_SLEEP = "https://developer.whoop.com/docs/developing/user-data/sleep"
WHOOP_WORKOUT = "https://developer.whoop.com/docs/developing/user-data/workout"
POLAR_API = "https://www.polar.com/accesslink-api/"
POLAR_LOOP_SPECS = "https://support.polar.com/e_manuals/polar-loop/polar-loop-user-manual-english/technical-specifications.htm"
OW = "https://github.com/the-momentum/open-wearables/blob/main/backend/app/services/providers"
OW_GARMIN = f"{OW}/garmin/data_247.py"


def _row(provider, metric, available, *, model="*", unit=None, stored_unit=None, granularity=None,
         endpoint=None, field=None, target=None, owner=None, label=None, na=None, note=None,
         url=None, verification="official_docs", in_demo=True):
    return {
        "provider": provider, "device_model": model, "metric": metric, "available": available,
        "unit": unit, "stored_unit": stored_unit or unit, "granularity": granularity,
        "vendor_endpoint": endpoint, "vendor_field": field, "ow_target": target,
        "algorithm_owner": owner or (provider if available else None), "algorithm_label": label,
        "na_reason": na, "note": note, "source_url": url, "verification": verification,
        "verified_on": VERIFIED_ON, "in_demo": in_demo and available,
    }


def _no(provider, metric, reason, *, model="*", url=None, verification="official_docs"):
    return _row(provider, metric, False, model=model, na=reason, url=url, verification=verification)


W, P, G = "whoop", "polar", "garmin"

ROWS = [
    # ================================================================== WHOOP (API v2)
    _row(W, "recovery", True, unit="%", granularity="per_cycle", endpoint="/v2/recovery",
         field="score.recovery_score", target="health_score:recovery", label="Whoop recovery score", url=WHOOP_RECOVERY),
    _no(W, "stress", "Whoop's API has no stress score.", url=WHOOP_API),
    _row(W, "sleep_duration", True, unit="ms", stored_unit="min", granularity="per_sleep", endpoint="/v2/activity/sleep",
         field="score.stage_summary.total_{light_sleep,slow_wave_sleep,rem_sleep}_time_milli",
         target="sleep:sleep_total_duration_minutes", label="Whoop sleep: total sleep (light + SWS + REM)", url=WHOOP_SLEEP),
    _row(W, "sleep_stages", True, unit="ms", stored_unit="min", granularity="per_sleep", endpoint="/v2/activity/sleep",
         field="score.stage_summary.total_*_time_milli", target="sleep_stages",
         label="Whoop sleep stage totals (SWS = deep)", note="Totals only; Whoop provides no stage timeline.", url=WHOOP_SLEEP),
    _row(W, "sleep_score", True, unit="%", granularity="per_sleep", endpoint="/v2/activity/sleep",
         field="score.sleep_performance_percentage", target="health_score:sleep", label="Whoop sleep performance", url=WHOOP_SLEEP),
    _row(W, "sleep_efficiency", True, unit="%", granularity="per_sleep", endpoint="/v2/activity/sleep",
         field="score.sleep_efficiency_percentage", target="sleep:sleep_efficiency_score", label="Whoop sleep efficiency", url=WHOOP_SLEEP),
    _row(W, "respiratory_rate", True, unit="br/min", granularity="per_sleep", endpoint="/v2/activity/sleep",
         field="score.respiratory_rate", target="health_score_component:sleep:respiratory_rate",
         label="Whoop sleep respiratory rate",
         note="Whoop states no unit (breaths/min implied). Open Wearables keeps it as a sleep-score component.", url=WHOOP_SLEEP),
    _row(W, "steps", True, unit="count", granularity="per_cycle", endpoint="/v2/cycle", field="step_count",
         target="series:steps", label="Whoop cycle step count",
         note="Null when the strap was not worn for the full cycle; a cycle is not a midnight-to-midnight day.", url=WHOOP_CYCLE),
    _no(W, "active_energy", "Whoop reports total cycle energy (kJ, includes BMR), not active energy.", url=WHOOP_CYCLE),
    _no(W, "active_minutes", "Whoop's API has no daily active-time field.", url=WHOOP_API),
    _row(W, "strain", True, unit="0–21", granularity="per_cycle", endpoint="/v2/cycle", field="score.strain",
         target="health_score:strain", label="Whoop day strain", url=WHOOP_CYCLE),
    _row(W, "day_avg_hr", True, unit="bpm", granularity="per_cycle", endpoint="/v2/cycle", field="score.average_heart_rate",
         target="health_score_component:strain:average_heart_rate", label="Whoop cycle average heart rate",
         note="Whoop states no unit (bpm implied).", url=WHOOP_CYCLE),
    _row(W, "day_max_hr", True, unit="bpm", granularity="per_cycle", endpoint="/v2/cycle", field="score.max_heart_rate",
         target="health_score_component:strain:max_heart_rate", label="Whoop cycle max heart rate", url=WHOOP_CYCLE),
    _row(W, "resting_hr", True, unit="bpm", granularity="per_cycle", endpoint="/v2/recovery", field="score.resting_heart_rate",
         target="series:resting_heart_rate", label="Whoop resting heart rate",
         note="Whoop states no unit (bpm implied).", url=WHOOP_RECOVERY),
    _row(W, "hrv", True, unit="ms", granularity="per_cycle", endpoint="/v2/recovery", field="score.hrv_rmssd_milli",
         target="series:heart_rate_variability_rmssd", label="Whoop HRV (RMSSD)", url=WHOOP_RECOVERY),
    _no(W, "spo2", "Only on Whoop 4.0 or later.", url=WHOOP_RECOVERY),
    _row(W, "spo2", True, model="Whoop 4.0", unit="%", granularity="per_cycle", endpoint="/v2/recovery",
         field="score.spo2_percentage", target="series:oxygen_saturation", label="Whoop SpO₂",
         note="Only present if the user is on 4.0 or greater.", url=WHOOP_RECOVERY),
    _no(W, "skin_temp", "Only on Whoop 4.0 or later.", url=WHOOP_RECOVERY),
    _row(W, "skin_temp", True, model="Whoop 4.0", unit="°C", granularity="per_cycle", endpoint="/v2/recovery",
         field="score.skin_temp_celsius", target="series:skin_temperature", label="Whoop skin temperature (absolute)",
         note="Absolute °C, not a deviation. Only present on 4.0 or greater.", url=WHOOP_RECOVERY),
    _no(W, "skin_temp_dev", "Whoop reports absolute skin temperature only, not a deviation.", url=WHOOP_RECOVERY),
    _no(W, "ecg_hrv", "Whoop has no ECG.", url=WHOOP_API),
    _no(W, "ecg_avg_hr", "Whoop has no ECG.", url=WHOOP_API),
    _no(W, "continuous_hr", "Whoop API v2 has no all-day heart-rate endpoint.", url=WHOOP_API),
    _no(W, "distance", "Whoop API v2 reports no distance.", url=WHOOP_API),
    _no(W, "resting_hr_app", "Needs continuous heart rate, which Whoop's API does not provide.", url=WHOOP_API),
    _no(W, "sleep_timeline", "Whoop gives sleep stage totals only, no timeline.", url=WHOOP_SLEEP),
    _row(W, "workouts", True, granularity="per_workout", endpoint="/v2/activity/workout",
         field="score.zone_durations.zone_{zero..five}_milli, average/max_heart_rate, strain",
         target="event_record:workout", label="Whoop workouts with HR zones", url=WHOOP_WORKOUT, in_demo=False),
    _row(W, "total_energy", True, unit="kJ", stored_unit="kcal", granularity="per_cycle", endpoint="/v2/cycle",
         field="score.kilojoule", target="series:total_energy", label="Whoop cycle energy",
         note="Includes BMR.", url=WHOOP_CYCLE, in_demo=False),

    # ================================================================== POLAR (AccessLink v3)
    _row(P, "recovery", True, unit="status 1–6", granularity="per_night", endpoint="/v3/users/nightly-recharge",
         field="nightly_recharge_status", target="health_score:recovery", label="Polar Nightly Recharge status (1–6)",
         note="ANS charge (−10…+10) is kept as a component, as in Open Wearables.", url=POLAR_API),
    _no(P, "stress", "Polar AccessLink has no daily stress score.", url=POLAR_API),
    _row(P, "sleep_duration", True, unit="s", stored_unit="min", granularity="per_sleep", endpoint="/v3/users/sleep",
         field="light_sleep + deep_sleep + rem_sleep + unrecognized_sleep_stage", target="sleep:sleep_total_duration_minutes",
         label="Polar Sleep Plus Stages: sleep time", url=POLAR_API),
    _row(P, "sleep_stages", True, unit="s", stored_unit="min", granularity="per_sleep", endpoint="/v3/users/sleep",
         field="light_sleep, deep_sleep, rem_sleep, total_interruption_duration", target="sleep_stages",
         label="Polar Sleep Plus Stages totals", url=POLAR_API),
    _row(P, "sleep_score", True, unit="1–100", granularity="per_sleep", endpoint="/v3/users/sleep", field="sleep_score",
         target="health_score:sleep", label="Polar sleep score", url=POLAR_API),
    _no(P, "sleep_efficiency", "Not reported by Polar (Open Wearables can derive it from stage totals; not shown here).",
        url=f"{OW}/polar/data_247.py"),
    _row(P, "respiratory_rate", True, unit="br/min", granularity="per_night", endpoint="/v3/users/nightly-recharge",
         field="breathing_rate_avg", target="series:respiratory_rate", label="Polar Nightly Recharge breathing rate",
         note="Roughly the first 4 hours of sleep.", url=POLAR_API),
    _row(P, "steps", True, unit="count", granularity="per_day", endpoint="/v3/users/activities", field="steps",
         target="series:steps", label="Polar daily activity steps", url=POLAR_API),
    _row(P, "active_energy", True, unit="kcal", granularity="per_day", endpoint="/v3/users/activities", field="active_calories",
         target="series:active_energy", label="Polar daily active calories", url=POLAR_API),
    _row(P, "active_minutes", True, unit="min", granularity="per_day", endpoint="/v3/users/activities",
         field="active_time_minutes", target="series:active_time", label="Polar daily active time",
         url=f"{OW}/polar/coverage.py", verification="open_wearables"),
    _row(P, "strain", True, unit="load", granularity="per_day", endpoint="/v3/users/cardio-load", field="cardio_load",
         target="health_score:strain", label="Polar cardio load", note="TRIMP-based; unitless.", url=POLAR_API),
    _no(P, "day_avg_hr", "Polar has no daily average-HR field (it could be derived from continuous HR; not shown).", url=POLAR_API),
    _no(P, "day_max_hr", "Polar has no daily max-HR field.", url=POLAR_API),
    _row(P, "resting_hr", True, unit="bpm", granularity="per_night", endpoint="/v3/users/nightly-recharge", field="heart_rate_avg",
         target="health_score_component:recovery:heart_rate_avg", label="Polar Nightly Recharge overnight average HR",
         note="Overnight average, not a resting HR (Polar's resting_heart_rate is a profile setting). "
              "Open Wearables keeps it as a Nightly Recharge component.", url=POLAR_API),
    _row(P, "hrv", True, unit="ms", granularity="per_night", endpoint="/v3/users/nightly-recharge",
         field="heart_rate_variability_avg", target="series:heart_rate_variability_rmssd",
         label="Polar Nightly Recharge HRV (RMSSD)",
         note="Polar's nightly average when Open Wearables provides it; otherwise this app averages Polar's "
              "5-minute RMSSD values over the first 4 hours of sleep (the Nightly Recharge window).", url=POLAR_API),
    # Elixir biosensing: depends on the watch. The API docs do not say which models; mapping below is unconfirmed.
    *[_no(P, m, "Needs a Polar watch with Elixir biosensing; not available on this model.") for m in
      ("spo2", "skin_temp", "skin_temp_dev", "ecg_hrv", "ecg_avg_hr")],
    *[_no(P, m, "Polar Pacer Pro has no Elixir biosensing sensors.", model="Polar Pacer Pro", verification="unconfirmed")
      for m in ("spo2", "skin_temp", "skin_temp_dev", "ecg_hrv", "ecg_avg_hr")],
    # Polar Loop (2025, screenless band): Polar's technical specification lists an optical HR sensor
    # (Precision Prime, OHR Gen 3.5), an accelerometer, and a skin temperature sensor "via SDK only";
    # no SpO2 or ECG sensor. So nothing from biosensing reaches AccessLink / Open Wearables.
    *[_no(P, m, reason, model="Polar Loop", url=POLAR_LOOP_SPECS) for m, reason in (
        ("spo2", "Polar Loop has no blood-oxygen (SpO₂) sensor."),
        ("ecg_hrv", "Polar Loop has no ECG sensor."),
        ("ecg_avg_hr", "Polar Loop has no ECG sensor."),
        ("skin_temp", "Polar Loop's skin temperature sensor is for Polar's SDK only; not in AccessLink."),
        ("skin_temp_dev", "Polar Loop's skin temperature sensor is for Polar's SDK only; not in AccessLink."),
    )],
    _row(P, "spo2", True, model="Polar Vantage V3", unit="%", granularity="spot_test", endpoint="/v3/users/biosensing/spo2",
         field="blood_oxygen_percent", target="series:oxygen_saturation@spot", label="Polar SpO₂ spot test",
         note="On-demand test, not a nightly value. Model-to-sensor mapping not confirmed by Polar's API docs.",
         url=POLAR_API, verification="unconfirmed"),
    _row(P, "skin_temp", True, model="Polar Vantage V3", unit="°C", granularity="per_night",
         endpoint="/v3/users/biosensing/skintemperature", field="sleep_time_skin_temperature_celsius",
         target="series:skin_temperature", label="Polar sleep skin temperature (absolute)",
         note="Model-to-sensor mapping not confirmed by Polar's API docs.", url=POLAR_API, verification="unconfirmed"),
    _row(P, "skin_temp_dev", True, model="Polar Vantage V3", unit="Δ°C", granularity="per_night",
         endpoint="/v3/users/biosensing/skintemperature", field="deviation_from_baseline_celsius",
         target="series:skin_temperature_deviation", label="Polar skin temperature deviation vs Polar baseline",
         note="Model-to-sensor mapping not confirmed by Polar's API docs.", url=POLAR_API, verification="unconfirmed"),
    _row(P, "ecg_hrv", True, model="Polar Vantage V3", unit="ms", granularity="spot_test", endpoint="/v3/users/biosensing/ecg",
         field="heart_rate_variability_ms", target="series:heart_rate_variability_rmssd@spot", label="Polar wrist ECG test: HRV",
         note="On-demand test. Model-to-sensor mapping not confirmed by Polar's API docs.", url=POLAR_API, verification="unconfirmed"),
    _row(P, "ecg_avg_hr", True, model="Polar Vantage V3", unit="bpm", granularity="spot_test", endpoint="/v3/users/biosensing/ecg",
         field="average_heart_rate_bpm", target="series:heart_rate@spot", label="Polar wrist ECG test: average HR",
         note="On-demand test. Model-to-sensor mapping not confirmed by Polar's API docs.", url=POLAR_API, verification="unconfirmed"),
    _row(P, "distance", True, unit="m", granularity="per_day", endpoint="/v3/users/activities", field="distance_from_steps",
         target="series:distance_walking_running", label="Polar daily activity distance (from steps)", url=POLAR_API, in_demo=False),
    _row(P, "total_energy", True, unit="kcal", granularity="per_day", endpoint="/v3/users/activities", field="calories",
         target="series:total_energy", label="Polar daily calories (total)", url=POLAR_API, in_demo=False),
    _row(P, "resting_hr_app", True, unit="bpm", granularity="per_night", endpoint="/v3/users/continuous-heart-rate",
         field="heart_rate_samples[].heart_rate", target="series:resting_heart_rate_app", owner="this_app",
         label="Calculated by this app: lowest 30-min average of continuous HR, 00:00–07:00 local",
         note="Not a Polar value. Polar's own overnight HR comes from Nightly Recharge.",
         url=POLAR_API, verification="this_app", in_demo=False),
    _row(P, "continuous_hr", True, unit="bpm", granularity="5_min_samples", endpoint="/v3/users/continuous-heart-rate",
         field="heart_rate_samples[].heart_rate", target="series:heart_rate", label="Polar continuous heart rate",
         note="On supported devices with HR tracking turned on.", url=POLAR_API, in_demo=False),
    _row(P, "sleep_timeline", True, granularity="per_sleep", endpoint="/v3/users/sleep", field="hypnogram",
         target="sleep:sleep_stages", label="Polar hypnogram (30-s epochs)", url=POLAR_API, in_demo=False),
    _row(P, "workouts", True, granularity="per_workout", endpoint="/v3/exercises", field="heart_rate.average/maximum, calories",
         target="event_record:workout", label="Polar exercises",
         note="Open Wearables does not map Polar HR zones.", url=POLAR_API, in_demo=False),

    # ================================================================== GARMIN (Health API, via Open Wearables)
    _row(G, "recovery", True, unit="0–100", granularity="per_day", endpoint="/stressDetails",
         field="timeOffsetBodyBatteryValues (daily peak)", target="health_score:body_battery",
         label="Garmin Body Battery (daily peak)", note="Open Wearables stores the day's highest Body Battery value.",
         url=OW_GARMIN, verification="open_wearables"),
    _row(G, "stress", True, unit="0–100", granularity="per_day", endpoint="/dailies", field="averageStressLevel",
         target="health_score:stress", label="Garmin average stress level", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "sleep_duration", True, unit="s", stored_unit="min", granularity="per_sleep", endpoint="/sleeps",
         field="deep + light + remSleepInSeconds", target="sleep:sleep_total_duration_minutes", label="Garmin sleep: total sleep",
         url=OW_GARMIN, verification="open_wearables"),
    _row(G, "sleep_stages", True, unit="s", stored_unit="min", granularity="per_sleep", endpoint="/sleeps",
         field="deepSleepDurationInSeconds, lightSleepDurationInSeconds, remSleepInSeconds, awakeDurationInSeconds",
         target="sleep_stages", label="Garmin sleep stage totals", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "sleep_score", True, unit="0–100", granularity="per_sleep", endpoint="/sleeps", field="overallSleepScore.value",
         target="health_score:sleep", label="Garmin sleep score", url=OW_GARMIN, verification="open_wearables"),
    _no(G, "sleep_efficiency", "Not reported by Garmin (Open Wearables derives it from stage totals; not shown here).",
        url=OW_GARMIN, verification="open_wearables"),
    _row(G, "respiratory_rate", True, unit="br/min", granularity="per_day", endpoint="/respiration",
         field="avgWakingRespirationValue", target="series:respiratory_rate", label="Garmin average waking respiration",
         note="Waking average, not a sleep value.", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "steps", True, unit="count", granularity="per_day", endpoint="/dailies", field="steps", target="series:steps",
         label="Garmin daily steps", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "active_energy", True, unit="kcal", granularity="per_day", endpoint="/dailies", field="activeKilocalories",
         target="series:active_energy", label="Garmin daily active kilocalories", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "active_minutes", True, unit="s", stored_unit="min", granularity="per_day", endpoint="/dailies",
         field="activeTimeInSeconds", target="series:active_time", label="Garmin daily active time",
         url=OW_GARMIN, verification="open_wearables"),
    _no(G, "strain", "No daily strain or load score in Open Wearables' Garmin mapping.", url=OW_GARMIN, verification="open_wearables"),
    _no(G, "day_avg_hr", "Not mapped by Open Wearables for Garmin.", url=OW_GARMIN, verification="open_wearables"),
    _no(G, "day_max_hr", "Not mapped by Open Wearables for Garmin.", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "resting_hr", True, unit="bpm", granularity="per_day", endpoint="/dailies", field="restingHeartRateInBeatsPerMinute",
         target="series:resting_heart_rate", label="Garmin resting heart rate", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "hrv", True, unit="ms", granularity="per_night", endpoint="/hrv", field="lastNightAvg",
         target="series:heart_rate_variability_rmssd", label="Garmin overnight HRV (last-night average)",
         url=OW_GARMIN, verification="open_wearables"),
    _no(G, "spo2", "Needs a Garmin device with Pulse Ox.", verification="unconfirmed"),
    _row(G, "spo2", True, model="Garmin Venu 3", unit="%", granularity="per_day", endpoint="/pulseOx", field="avgSpo2",
         target="series:oxygen_saturation", label="Garmin Pulse Ox (daily average)",
         note="Not sleep-specific. Venu 3 sensor support not confirmed from Garmin's docs.", url=OW_GARMIN, verification="unconfirmed"),
    _no(G, "skin_temp", "Garmin reports skin temperature as a deviation only.", url=OW_GARMIN, verification="open_wearables"),
    _no(G, "skin_temp_dev", "Needs a Garmin device that reports skin temperature.", verification="unconfirmed"),
    _row(G, "skin_temp_dev", True, model="Garmin Venu 3", unit="Δ°C", granularity="per_night", endpoint="/skinTemp",
         field="avgDeviationCelsius", target="series:skin_temperature_deviation", label="Garmin skin temperature deviation",
         note="Venu 3 sensor support not confirmed from Garmin's docs.", url=OW_GARMIN, verification="unconfirmed"),
    _no(G, "ecg_hrv", "No ECG data in Open Wearables' Garmin mapping.", url=OW_GARMIN, verification="open_wearables"),
    _no(G, "ecg_avg_hr", "No ECG data in Open Wearables' Garmin mapping.", url=OW_GARMIN, verification="open_wearables"),
    _row(G, "distance", True, unit="m", granularity="per_day", endpoint="/dailies", field="distanceInMeters",
         target="series:distance_walking_running", label="Garmin daily distance", url=OW_GARMIN, verification="open_wearables", in_demo=False),
    _row(G, "total_energy", True, unit="kcal", granularity="per_day", endpoint="/dailies", field="activeKilocalories + bmrKilocalories",
         target="series:total_energy", label="Garmin daily calories (active + resting)", url=OW_GARMIN, verification="open_wearables",
         in_demo=False),
    _row(G, "resting_hr_app", True, unit="bpm", granularity="per_night", endpoint="/dailies, /epochs", field="heart rate samples",
         target="series:resting_heart_rate_app", owner="this_app",
         label="Calculated by this app: lowest 30-min average of continuous HR, 00:00–07:00 local",
         note="Not a Garmin value.", url=OW_GARMIN, verification="this_app", in_demo=False),
    _row(G, "continuous_hr", True, unit="bpm", granularity="samples", endpoint="/dailies, /epochs",
         field="timeOffsetHeartRateSamples, meanHeartRateInBeatsPerMinute", target="series:heart_rate",
         label="Garmin heart-rate samples", url=OW_GARMIN, verification="open_wearables", in_demo=False),
    _row(G, "sleep_timeline", True, granularity="per_sleep", endpoint="/sleeps", field="sleepLevelsMap",
         target="sleep:sleep_stages", label="Garmin sleep levels timeline", url=OW_GARMIN, verification="open_wearables",
         in_demo=False),
    _row(G, "workouts", True, granularity="per_workout", endpoint="/activities",
         field="averageHeartRateInBeatsPerMinute, maxHeartRateInBeatsPerMinute, activeKilocalories",
         target="event_record:workout", label="Garmin activities", url=OW_GARMIN, verification="open_wearables", in_demo=False),
]

DEVICE_MODELS = {
    "whoop": ["Whoop 4.0"],
    "polar": ["Polar Vantage V3", "Polar Pacer Pro", "Polar Loop"],  # Loop: real connections only (not seeded)
    "garmin": ["Garmin Venu 3"],
}
