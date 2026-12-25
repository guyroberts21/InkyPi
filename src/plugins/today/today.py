from plugins.base_plugin.base_plugin import BasePlugin
from plugins.weather.weather import Weather
from datetime import datetime, timedelta, timezone
import logging

import requests

logger = logging.getLogger(__name__)

# Open-Meteo is free and needs no API key: https://open-meteo.com/en/docs
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

HOURS_AHEAD = 12    # how far ahead the advice looks
HOUR_STEP = 2       # gap between columns in the hourly strip
HOUR_COLUMNS = 6
MAX_TIPS = 3

SNOW_CODES = {71, 73, 75, 77, 85, 86}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
CONDITIONS = [
    ({0}, "Clear"), ({1}, "Mostly clear"), ({2}, "Partly cloudy"), ({3}, "Overcast"),
    ({45, 48}, "Foggy"), ({51, 53, 55}, "Drizzle"), ({56, 57, 66, 67}, "Freezing rain"),
    ({61}, "Light rain"), ({63}, "Rain"), ({65}, "Heavy rain"), ({80, 81, 82}, "Showers"),
    ({95, 96, 99}, "Thunderstorms"), (SNOW_CODES, "Snow"),
]


class Today(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params['style_settings'] = True
        return template_params

    def generate_image(self, settings, device_config):
        location = (settings.get("location") or "").strip()
        if not location:
            raise RuntimeError("Enter a town or city.")
        units = settings.get("units", "metric")
        use_24h = device_config.get_config("time_format", default="12h") == "24h"

        try:
            place = find_place(location)
            weather = get_json(FORECAST_URL, {
                "latitude": place["latitude"], "longitude": place["longitude"],
                "timezone": "auto", "forecast_days": 4,
                "current": "temperature_2m,apparent_temperature,weather_code,is_day",
                "hourly": "temperature_2m,apparent_temperature,precipitation_probability,"
                          "weather_code,is_day,wind_gusts_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                         "precipitation_probability_max,sunrise,sunset,uv_index_max",
            })
        except requests.RequestException as e:
            logger.error(f"Open-Meteo request failed: {e}")
            raise RuntimeError("Could not get the weather. Check the network connection.")
        aqi = get_air_quality(place)

        # The page uses the local time of the chosen place, as Open-Meteo does.
        offset = timedelta(seconds=weather["utc_offset_seconds"])
        now = datetime.now(timezone.utc).replace(tzinfo=None) + offset
        hours = upcoming_hours(weather["hourly"], now)
        current, daily = weather["current"], weather["daily"]
        sunrise, sunset = (datetime.fromisoformat(daily[k][0]) for k in ("sunrise", "sunset"))

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        icons = Weather({"id": "weather"})

        def icon(code, is_day=1):
            return icons.get_plugin_dir(f"icons/{icons.map_weather_code_to_icon(code, is_day)}.png")

        facts = sun_facts(sunrise, sunset, use_24h) + [("UV", uv_label(daily["uv_index_max"][0]))]
        if aqi is not None:
            facts.append(("Air", aqi_label(aqi)))

        image = self.render_image(dimensions, "today.html", "today.css", {
            "date": f"{now:%A} {now.day} {now:%B}",
            "place": place["name"],
            "updated": clock(now, use_24h),
            "vertical": dimensions[1] > dimensions[0],
            "icon": icon(current["weather_code"], current["is_day"]),
            "temperature": temp(current["temperature_2m"], units),
            "feels_like": temp(current["apparent_temperature"], units),
            "condition": condition(current["weather_code"]),
            "high": temp(daily["temperature_2m_max"][0], units),
            "low": temp(daily["temperature_2m_min"][0], units),
            "tips": build_tips(current, hours, daily["uv_index_max"][0], sunset, now, aqi, units, use_24h),
            "hours": [{
                "time": clock(h["time"], use_24h, short=True),
                "icon": icon(h["weather_code"], h["is_day"]),
                "temperature": temp(h["temperature_2m"], units),
                "rain": h["precipitation_probability"] or 0,
            } for h in hours[1::HOUR_STEP][:HOUR_COLUMNS]],
            "days": [{
                "name": f"{datetime.fromisoformat(daily['time'][i]):%a}",
                "icon": icon(daily["weather_code"][i]),
                "high": temp(daily["temperature_2m_max"][i], units),
                "low": temp(daily["temperature_2m_min"][i], units),
                "rain": daily["precipitation_probability_max"][i] or 0,
            } for i in range(1, len(daily["time"]))],
            "facts": facts,
            "plugin_settings": settings,
        })
        if image is None:
            raise RuntimeError("Failed to render the page, please check the logs.")
        return image


def get_json(url, params):
    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def find_place(location):
    """Look up a place by name. "London, Canada" narrows it by country or region."""
    name, _, region = (part.strip() for part in location.partition(","))
    results = get_json(GEOCODING_URL, {"name": name, "count": 20}).get("results", [])
    if region:
        results = [r for r in results if region.lower() in
                   {str(r.get(k, "")).lower() for k in ("country", "country_code", "admin1", "admin2")}]
    if not results:
        raise RuntimeError(f"Could not find '{location}'. Try 'City' or 'City, Country'.")
    return results[0]


def get_air_quality(place):
    # Nice to have, so a failure here should not lose the weather.
    try:
        data = get_json(AIR_QUALITY_URL, {
            "latitude": place["latitude"], "longitude": place["longitude"], "current": "european_aqi"})
        return data["current"]["european_aqi"]
    except (requests.RequestException, KeyError) as e:
        logger.warning(f"Skipping air quality: {e}")
        return None


def upcoming_hours(hourly, now):
    """Turn Open-Meteo's columns into a list of hours, starting with the current one."""
    rows = [dict(zip(hourly, values)) for values in zip(*hourly.values())]
    for row in rows:
        row["time"] = datetime.fromisoformat(row["time"])
    start = now.replace(minute=0, second=0, microsecond=0)
    return [row for row in rows if row["time"] >= start]


def build_tips(current, hours, uv, sunset, now, aqi, units, use_24h):
    """Plain-language advice for the next few hours, most useful first."""
    ahead = hours[:HOURS_AHEAD + 1]
    tips = []

    wet = next((h for h in ahead[1:] if (h["precipitation_probability"] or 0) >= 50), None)
    if current["weather_code"] in SNOW_CODES:
        tips.append("Snowing now: allow extra travel time")
    elif current["weather_code"] in RAIN_CODES:
        tips.append("Raining now: take an umbrella")
    elif wet:
        kind = "Snow" if wet["weather_code"] in SNOW_CODES else "Rain"
        tips.append(f"{kind} likely around {clock(wet['time'], use_24h, short=True)} "
                    f"({wet['precipitation_probability']}%)")

    coldest = min(ahead, key=lambda h: h["temperature_2m"])
    if coldest["temperature_2m"] <= 0:
        tips.append(f"Frost risk: {temp(coldest['temperature_2m'], units)} "
                    f"around {clock(coldest['time'], use_24h, short=True)}")
    elif current["apparent_temperature"] <= 5:
        tips.append(f"Wrap up: it feels like {temp(current['apparent_temperature'], units)}")

    hottest = max(ahead, key=lambda h: h["apparent_temperature"])
    if hottest["apparent_temperature"] >= 30:
        tips.append(f"Hot: feels like {temp(hottest['apparent_temperature'], units)}, drink plenty of water")

    if (uv or 0) >= 6 and now < sunset - timedelta(hours=3):
        tips.append(f"Strong sun (UV {round(uv)}): wear sunscreen")

    gust = max(h["wind_gusts_10m"] or 0 for h in ahead)
    if gust >= 50:
        speed = f"{round(gust)} km/h" if units == "metric" else f"{round(gust / 1.609)} mph"
        tips.append(f"Windy: gusts up to {speed}")

    if aqi is not None and aqi > 60:
        tips.append("Poor air quality: go easy on outdoor exercise")

    if not tips:
        maybe_wet = any((h["precipitation_probability"] or 0) >= 20
                        or h["weather_code"] in RAIN_CODES | SNOW_CODES for h in ahead)
        tips.append("Small chance of rain" if maybe_wet else "Dry: no umbrella needed")
    return tips[:MAX_TIPS]


def sun_facts(sunrise, sunset, use_24h):
    minutes = int((sunset - sunrise).total_seconds() // 60)
    # Near the poles the sun may not rise or set at all.
    if minutes <= 0:
        return [("Sun", "Down all day")]
    if minutes >= 24 * 60 - 1:
        return [("Sun", "Up all day")]
    return [
        ("Sunrise", clock(sunrise, use_24h)),
        ("Sunset", clock(sunset, use_24h)),
        ("Daylight", f"{minutes // 60}h {minutes % 60}m"),
    ]


def temp(celsius, units):
    value = celsius * 9 / 5 + 32 if units == "imperial" else celsius
    return f"{round(value)}°"


def clock(dt, use_24h, short=False):
    if use_24h:
        return f"{dt:%H:%M}"
    hour = dt.hour % 12 or 12
    suffix = "am" if dt.hour < 12 else "pm"
    return f"{hour}{suffix}" if short else f"{hour}:{dt:%M}{suffix}"


def condition(code):
    return next((name for codes, name in CONDITIONS if code in codes), "")


def uv_label(uv):
    uv = round(uv or 0)
    return f"{uv} {'low' if uv < 3 else 'medium' if uv < 6 else 'high'}"


def aqi_label(aqi):
    """European AQI bands."""
    return next((name for limit, name in ((20, "Good"), (40, "Fair"), (60, "Moderate"), (80, "Poor"))
                 if aqi <= limit), "Very poor")
