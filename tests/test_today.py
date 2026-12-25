import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from plugins.today import today  # noqa: E402

NOW = datetime(2026, 1, 10, 9, 20)
SUNSET = datetime(2026, 1, 10, 16, 0)


def hours(**changes):
    """24 mild, dry hours. changes maps a field to {hour index: value}."""
    rows = [{"time": NOW.replace(minute=0) + timedelta(hours=i), "temperature_2m": 12,
             "apparent_temperature": 12, "precipitation_probability": 0, "weather_code": 1,
             "wind_gusts_10m": 10} for i in range(24)]
    for field, values in changes.items():
        for i, value in values.items():
            rows[i][field] = value
    return rows


def tips(rows, code=1, feels=12, uv=1, aqi=10, units="metric"):
    current = {"weather_code": code, "apparent_temperature": feels}
    return today.build_tips(current, rows, uv, SUNSET, NOW, aqi, units, True)


def test_quiet_day():
    assert tips(hours()) == ["Dry: no umbrella needed"]


def test_rain_ahead_uses_first_likely_hour():
    assert tips(hours(precipitation_probability={3: 60, 5: 90})) == ["Rain likely around 12:00 (60%)"]


def test_rain_beyond_the_window_or_missing_is_ignored():
    assert tips(hours(precipitation_probability={2: None, 20: 90})) == ["Dry: no umbrella needed"]


def test_raining_now_replaces_forecast():
    assert tips(hours(precipitation_probability={3: 60}), code=63) == ["Raining now: take an umbrella"]


def test_frost_wind_and_units():
    rows = hours(temperature_2m={4: -2}, wind_gusts_10m={2: 80})
    assert tips(rows, units="imperial") == ["Frost risk: 28° around 13:00", "Windy: gusts up to 50 mph"]


def test_tips_are_capped():
    rows = hours(precipitation_probability={3: 60}, apparent_temperature={4: 33}, wind_gusts_10m={2: 80})
    assert len(tips(rows, uv=8, aqi=90)) == today.MAX_TIPS


def test_upcoming_hours_start_with_current_hour():
    hourly = {"time": [f"2026-01-10T{h:02}:00" for h in range(24)], "temperature_2m": list(range(24))}
    assert today.upcoming_hours(hourly, NOW)[0]["temperature_2m"] == 9


def test_clock():
    assert today.clock(datetime(2026, 1, 1, 0, 5), False) == "12:05am"
    assert today.clock(datetime(2026, 1, 1, 15), False, short=True) == "3pm"
    assert today.clock(datetime(2026, 1, 1, 15), True, short=True) == "15:00"


def test_find_place_filters_by_region(monkeypatch):
    results = [{"name": "London", "country": "United Kingdom"}, {"name": "London", "country": "Canada"}]
    monkeypatch.setattr(today, "get_json", lambda *a: {"results": results})
    assert today.find_place("London, canada")["country"] == "Canada"


def test_drizzle_icons_are_not_called_dry():
    assert tips(hours(weather_code={3: 51})) == ["Small chance of rain"]


def test_polar_night_and_midnight_sun():
    midnight = datetime(2026, 1, 10)
    assert today.sun_facts(midnight, midnight, True) == [("Sun", "Down all day")]
    assert today.sun_facts(midnight, midnight + timedelta(days=1), True) == [("Sun", "Up all day")]
