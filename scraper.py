import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request

DATA_FILE = "snow_data.json"
NWS_HEADERS = {
    "User-Agent": "(ski-snow-tracker, github-actions@users.noreply.github.com)",
    "Accept": "application/geo+json,application/json",
}

# Mid-mountain stake coordinates & elevations (meters) for each resort
RESORTS = {
    "keystone": {"lat": 39.5817, "lon": -105.9436, "elev_m": 3425, "trails_total": 140},
    "breckenridge": {"lat": 39.4806, "lon": -106.0667, "elev_m": 3425, "trails_total": 192},
    "beaver_creek": {"lat": 39.6042, "lon": -106.5165, "elev_m": 3290, "trails_total": 167},
    "vail": {"lat": 39.6061, "lon": -106.3550, "elev_m": 3350, "trails_total": 278},
    "crested_butte": {"lat": 38.8997, "lon": -106.9658, "elev_m": 3260, "trails_total": 165},
    "palisades_tahoe": {"lat": 39.1969, "lon": -120.2356, "elev_m": 2440, "trails_total": 296},
}


def fetch_json(url: str, headers=None) -> dict:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def to_int(val, default=0) -> int:
    if val is None:
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def fetch_mountain_snow(lat: float, lon: float, elev_m: int) -> dict:
    """Fetches observed past-7-day daily snowfall and current snowpack depth at mid-mountain elevation."""
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
        f"&elevation={elev_m}&daily=snowfall_sum&hourly=snow_depth"
        f"&past_days=7&forecast_days=1&precipitation_unit=inch&timezone=America%2FDenver"
    )
    res = fetch_json(url)
    daily_snow = res.get("daily", {}).get("snowfall_sum", [])
    # Past 7 completed days + today's morning accumulation
    snow_24h = round(daily_snow[-2]) if len(daily_snow) >= 2 and daily_snow[-2] is not None else 0
    valid_7d = [x for x in daily_snow[:-1] if x is not None]
    snow_7d = round(sum(valid_7d[-7:]))

    # Latest snow_depth is returned in meters -> convert to inches
    depths = [d for d in res.get("hourly", {}).get("snow_depth", []) if d is not None]
    base_depth = round(depths[-1] * 39.3701) if depths else 0

    return {
        "snow_24h": snow_24h,
        "snow_7d": snow_7d,
        "base_depth": base_depth,
    }


def fetch_nws_5day(lat: float, lon: float) -> list:
    points = fetch_json(f"https://api.weather.gov/points/{lat},{lon}", NWS_HEADERS)
    forecast_url = points["properties"]["forecast"]
    fc_data = fetch_json(forecast_url, NWS_HEADERS)
    periods = fc_data.get("properties", {}).get("periods", [])

    daily = []
    i = 0
    while i < len(periods) and len(daily) < 5:
        p = periods[i]
        if not p.get("isDaytime", True):
            i += 1
            continue
        day_name = p.get("name", "")[:3]
        high_f = to_int(p.get("temperature"))
        night_p = periods[i + 1] if i + 1 < len(periods) else {}
        low_f = to_int(night_p.get("temperature"), high_f - 12)

        combined_text = f"{p.get('detailedForecast', '')} {night_p.get('detailedForecast', '')}"
        snow_matches = re.findall(r"(\d+(?:\s*to\s*\d+)?)\s*inch", combined_text, re.I)
        if snow_matches:
            snow_str = snow_matches[0].replace(" to ", "-") + '"'
        elif re.search(r"snow|flurries", combined_text, re.I):
            snow_str = '0-1"'
        else:
            snow_str = '0"'

        daily.append({"day": day_name, "snow": snow_str, "high": high_f, "low": low_f})
        i += 2

    return daily


def main():
    mst = ZoneInfo("America/Denver")
    now = datetime.now(mst)
    today_str = now.strftime("%Y-%m-%d")

    season_active = (
        (now.month == 11 and now.day >= 15)
        or (now.month in (12, 1, 2, 3))
        or (now.month == 4 and now.day <= 15)
    )
    if not season_active:
        print(f"{today_str} is outside Nov 15 - Apr 15 window. Skipping update.")
        return

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    prior_dates = [d for d in sorted(data["history"].keys()) if d < today_str]
    last_known = data["history"][prior_dates[-1]] if prior_dates else {}
    existing_today = data["history"].get(today_str, {})
    today_entry = {}

    for key, meta in RESORTS.items():
        prev = last_known.get(key, {})
        cur_saved = existing_today.get(key, {})
        try:
            obs = fetch_mountain_snow(meta["lat"], meta["lon"], meta["elev_m"])
            prev_season = prev.get("season_total", cur_saved.get("season_total", 0))
            season_total = prev_season + obs["snow_24h"]
            base_depth = max(obs["base_depth"], prev.get("base_depth", 0))

            trails_open = cur_saved.get("trails_open") or prev.get("trails_open", 0)
            trails_total = cur_saved.get("trails_total") or prev.get("trails_total", meta["trails_total"])
            terrain_pct = round((trails_open / trails_total) * 100) if trails_total > 0 else 0

            today_entry[key] = {
                "snow_24h": obs["snow_24h"],
                "snow_7d": obs["snow_7d"],
                "base_depth": base_depth,
                "season_total": season_total,
                "trails_open": trails_open,
                "trails_total": trails_total,
                "terrain_pct": terrain_pct,
            }
            print(f"[OK] {key}: 24h={obs['snow_24h']}\" 7d={obs['snow_7d']}\" base={base_depth}\" season={season_total}\"")
        except Exception as e:
            print(f"[WARN] {key} update failed: {e}")
            today_entry[key] = cur_saved or prev

        try:
            fc = fetch_nws_5day(meta["lat"], meta["lon"])
            if fc:
                data["forecasts"][key] = fc
        except Exception as e:
            print(f"[WARN] {key} forecast failed: {e}")

    data["history"][today_str] = today_entry
    data["last_updated"] = now.strftime("%Y-%m-%d %I:%M %p %Z")

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    print(f"Successfully updated {today_str}.")


if __name__ == "__main__":
    main()
