import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request

DATA_FILE = "snow_data.json"
HEADERS = {
    "User-Agent": "(ski-snow-tracker, contact@example.com)",
    "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
}

# Resort coordinates (for NWS mountain 5-day forecasts) & OnTheSnow slugs (unblocked resort stake mirror)
RESORT_META = {
    "keystone": {
        "lat": 39.5817,
        "lon": -105.9436,
        "ots": "https://www.onthesnow.com/colorado/keystone/skireport",
    },
    "breckenridge": {
        "lat": 39.4806,
        "lon": -106.0667,
        "ots": "https://www.onthesnow.com/colorado/breckenridge/skireport",
    },
    "beaver_creek": {
        "lat": 39.6042,
        "lon": -106.5165,
        "ots": "https://www.onthesnow.com/colorado/beaver-creek/skireport",
    },
    "vail": {
        "lat": 39.6061,
        "lon": -106.3550,
        "ots": "https://www.onthesnow.com/colorado/vail/skireport",
    },
    "crested_butte": {
        "lat": 38.8997,
        "lon": -106.9658,
        "ots": "https://www.onthesnow.com/colorado/crested-butte-mountain-resort/skireport",
    },
    "palisades_tahoe": {
        "lat": 39.1969,
        "lon": -120.2356,
        "ots": "https://www.onthesnow.com/california/palisades-tahoe/skireport",
    },
}


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_json(url: str) -> dict:
    return json.loads(fetch_text(url))


def to_int(val, default=0) -> int:
    if val is None:
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def fetch_resort_stake(ots_url: str) -> dict:
    """Pulls official resort-reported 24h, 7d, base depth, season total, and open trails from OnTheSnow's Next.js data."""
    html = fetch_text(ots_url)
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.DOTALL)
    if not m:
        raise ValueError("Missing __NEXT_DATA__ payload")

    data = json.loads(m.group(1))
    props = data.get("props", {}).get("pageProps", {})
    resort = props.get("fullResort") or props.get("resort") or {}
    snow = resort.get("snow") or {}
    runs = resort.get("runs") or {}

    # Convert metric/imperial fields (OnTheSnow stores snowfall in cm or inches depending on locale field)
    def get_inches(snow_obj, cm_key, in_key):
        if in_key in snow_obj and snow_obj[in_key] is not None:
            return round(float(snow_obj[in_key]))
        if cm_key in snow_obj and snow_obj[cm_key] is not None:
            return round(float(snow_obj[cm_key]) / 2.54)
        return 0

    snow_24h = get_inches(snow, "last24", "last24In")
    snow_7d = get_inches(snow, "last7Days", "last7DaysIn")
    base_depth = get_inches(snow, "base", "baseIn") or get_inches(snow, "middle", "middleIn")
    season_total = get_inches(snow, "season", "seasonIn")

    trails_open = to_int(runs.get("open"))
    trails_total = to_int(runs.get("total"))
    terrain_pct = round((trails_open / trails_total) * 100) if trails_total > 0 else 0

    return {
        "snow_24h": snow_24h,
        "snow_7d": snow_7d,
        "base_depth": base_depth,
        "season_total": season_total,
        "trails_open": trails_open,
        "trails_total": trails_total,
        "terrain_pct": terrain_pct,
    }


def fetch_nws_5day(lat: float, lon: float) -> list:
    """Fetches official NOAA/NWS 5-day mountain forecast (high/low °F and expected snow range)."""
    points = fetch_json(f"https://api.weather.gov/points/{lat},{lon}")
    forecast_url = points["properties"]["forecast"]
    fc_data = fetch_json(forecast_url)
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

        # Extract snowfall inch ranges mentioned in NWS detailed forecast text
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


def carry_forward_missing(stats: dict, prev: dict) -> dict:
    if not prev:
        return stats
    if stats["season_total"] == 0:
        stats["season_total"] = prev.get("season_total", 0)
        stats["base_depth"] = prev.get("base_depth", 0)
    if stats["trails_total"] == 0 and prev.get("trails_total", 0) > 0:
        stats["trails_open"] = prev.get("trails_open", 0)
        stats["trails_total"] = prev.get("trails_total", 0)
        stats["terrain_pct"] = prev.get("terrain_pct", 0)
    return stats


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

    prev_dates = sorted(data["history"].keys())
    last_known = data["history"][prev_dates[-1]] if prev_dates else {}
    today_entry = {}

    for key, meta in RESORT_META.items():
        try:
            stats = fetch_resort_stake(meta["ots"])
            today_entry[key] = carry_forward_missing(stats, last_known.get(key))
            print(f"{key}: 24h={stats['snow_24h']}\" base={stats['base_depth']}\" season={stats['season_total']}\" trails={stats['trails_open']}/{stats['trails_total']}")
        except Exception as e:
            print(f"Warning: {key} stake fetch failed ({e}); carrying forward prior totals.")
            if key in last_known:
                prev = last_known[key].copy()
                prev["snow_24h"] = 0
                today_entry[key] = prev

        try:
            fc = fetch_nws_5day(meta["lat"], meta["lon"])
            if fc:
                data["forecasts"][key] = fc
        except Exception as e:
            print(f"Warning: {key} NWS forecast fetch failed ({e}); keeping prior forecast.")

    data["history"][today_str] = today_entry
    data["last_updated"] = now.strftime("%Y-%m-%d %I:%M %p %Z")

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    print(f"Successfully logged snow stakes & forecasts for {today_str}.")


if __name__ == "__main__":
    main()
