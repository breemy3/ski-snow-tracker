import json
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request

DATA_FILE = "snow_data.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
NWS_HEADERS = {
    "User-Agent": "(ski-snow-tracker, github-actions@users.noreply.github.com)",
    "Accept": "application/geo+json,application/json",
}

RESORTS = {
    "keystone": {
        "sc_id": "303014",
        "vail_url": "https://www.keystoneresort.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
        "lat": 39.5817,
        "lon": -105.9436,
        "trails_total": 144,
    },
    "breckenridge": {
        "sc_id": "303007",
        "vail_url": "https://www.breckenridge.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
        "lat": 39.4806,
        "lon": -106.0667,
        "trails_total": 192,
    },
    "beaver_creek": {
        "sc_id": "303005",
        "vail_url": "https://www.beavercreek.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
        "lat": 39.6042,
        "lon": -106.5165,
        "trails_total": 167,
    },
    "vail": {
        "sc_id": "303023",
        "vail_url": "https://www.vail.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
        "lat": 39.6061,
        "lon": -106.3550,
        "trails_total": 278,
    },
    "crested_butte": {
        "sc_id": "303009",
        "vail_url": "https://www.skicb.com/the-mountain/mountain-conditions/weather-report.aspx",
        "lat": 38.8997,
        "lon": -106.9658,
        "trails_total": 165,
    },
    "palisades_tahoe": {
        "sc_id": "916004",
        "ots_url": "https://www.onthesnow.com/california/palisades-tahoe/skireport",
        "lat": 39.1969,
        "lon": -120.2356,
        "trails_total": 296,
    },
}


def fetch_text(url: str, headers=None) -> str:
    req = urllib.request.Request(url, headers=headers or HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_json(url: str, headers=None) -> dict:
    return json.loads(fetch_text(url, headers))


def to_int(val, default=0) -> int:
    if val is None or val == "":
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def fetch_vail_official(url: str) -> dict:
    """Extracts official snow report numbers directly from Vail Resorts' FR.TerrainStatusFeed JSON."""
    html = fetch_text(url)
    m = re.search(r"FR\.TerrainStatusFeed\s*=\s*(\{.*?\});\s*\n", html, re.S)
    if not m:
        raise ValueError("FR.TerrainStatusFeed not found in official page")

    feed = json.loads(m.group(1))
    snow = feed.get("SnowReportSections", [{}])[0] if feed.get("SnowReportSections") else {}

    def get_inches(section_key: str) -> int:
        val = snow.get(section_key, {})
        if isinstance(val, dict):
            return to_int(val.get("Inches"), 0)
        return to_int(val, 0)

    base_depth = get_inches("BaseDepth")
    snow_24h = get_inches("TwentyFourHourSnowfall")
    season_total = get_inches("CurrentSeason")

    # Open/Total runs from the official feed
    runs = feed.get("Runs", [])
    if runs:
        trails_total = len(runs)
        trails_open = sum(1 for r in runs if r.get("IsOpen"))
    else:
        trails_open = to_int(feed.get("OpenRunsCount"), 0)
        trails_total = to_int(feed.get("TotalRunsCount"), 0)

    if base_depth <= 0:
        raise ValueError("Official BaseDepth returned 0")

    return {
        "source": "OFFICIAL-VAIL",
        "has_base": True,
        "base_depth": base_depth,
        "snow_24h": snow_24h,
        "season_total": season_total,
        "trails_open": trails_open,
        "trails_total": trails_total,
    }


def fetch_palisades_official(ots_url: str) -> dict:
    """Extracts Palisades Tahoe's official 6,200' base depth, season total, and open runs via OnTheSnow."""
    html = fetch_text(ots_url)
    plain = re.sub(r"<[^>]+>", " ", html)
    plain = re.sub(r"\s+", " ", plain)

    # Matches "Base 6,200' 22\""
    bm = re.search(r"Base\s+6,200'\s+(\d+)\"", plain, re.I) or re.search(r"Base\s+Depth[^\d]{0,20}(\d+)\"", plain, re.I)
    if not bm:
        raise ValueError("Could not match Palisades 6,200' base depth")

    base_depth = int(bm.group(1))

    # Matches 24h snowfall if reported, else 0
    sm = re.search(r"24h[^\d]{0,15}(\d+)\"", plain, re.I)
    snow_24h = int(sm.group(1)) if sm else 0

    # Matches open trails e.g. "98/296" or "95/296"
    tm = re.search(r"(\d+)\s*/\s*(296)\s*(?:Trails|Runs)?", plain, re.I)
    trails_open = int(tm.group(1)) if tm else 0
    trails_total = int(tm.group(2)) if tm else 296

    return {
        "source": "OFFICIAL-PALISADES",
        "has_base": True,
        "base_depth": base_depth,
        "snow_24h": snow_24h,
        "season_total": 0,
        "trails_open": trails_open,
        "trails_total": trails_total,
    }


def fetch_snocountry_backup(sc_id: str) -> dict:
    """Fallback to SnoCountry JSON feed if an official resort page ever changes layout."""
    url = f"https://feeds.snocountry.net/conditions.php?apiKey=SnoCountry.example&ids={sc_id}"
    payload = fetch_json(url)
    items = payload.get("items", [])
    if not items:
        return {}
    item = items[0]
    base_min = to_int(item.get("avgBaseDepthMin"), default=-1)
    if base_min < 0:
        base_min = to_int(item.get("avgBaseDepthMax"), default=-1)
    return {
        "source": "SNOCOUNTRY-FALLBACK",
        "has_base": base_min >= 0,
        "base_depth": max(base_min, 0),
        "snow_24h": to_int(item.get("newSnowMin"), default=0),
        "season_total": to_int(item.get("seasonTotal"), default=0),
        "trails_open": to_int(item.get("openDownHillTrails"), default=0),
        "trails_total": to_int(item.get("maxOpenDownHillTrails"), default=0),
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


def compute_rolling_7d(history: dict, resort_key: str, today_str: str, today_24h: int) -> int:
    prior_dates = [d for d in sorted(history.keys()) if d < today_str][-6:]
    total = today_24h
    for d in prior_dates:
        total += history[d].get(resort_key, {}).get("snow_24h", 0)
    return total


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
        obs = {}

        try:
            if meta.get("vail_url"):
                obs = fetch_vail_official(meta["vail_url"])
            elif meta.get("ots_url"):
                obs = fetch_palisades_official(meta["ots_url"])
        except Exception as e:
            print(f"[WARN] {key} official fetch failed ({e}), trying SnoCountry backup...")
            try:
                obs = fetch_snocountry_backup(meta["sc_id"])
            except Exception as e2:
                print(f"[WARN] {key} backup also failed: {e2}")
        time.sleep(0.3)

        snow_24h = obs.get("snow_24h", cur_saved.get("snow_24h", 0))
        prev_base = prev.get("base_depth", 0)
        base_depth = obs["base_depth"] if obs.get("has_base") and obs["base_depth"] > 0 else prev_base

        prev_season = prev.get("season_total", cur_saved.get("season_total", 0))
        feed_season = obs.get("season_total", 0)
        season_total = feed_season if feed_season >= prev_season and feed_season > 0 else (prev_season + snow_24h)
        snow_7d = compute_rolling_7d(data["history"], key, today_str, snow_24h)

        trails_open = obs.get("trails_open") or cur_saved.get("trails_open") or prev.get("trails_open", 0)
        trails_total = obs.get("trails_total") or cur_saved.get("trails_total") or prev.get("trails_total", meta["trails_total"])
        terrain_pct = round((trails_open / trails_total) * 100) if trails_total > 0 else 0

        print(
            f"[{obs.get('source', 'FALLBACK')}] {key}: 24h={snow_24h}\" base={base_depth}\" "
            f"season={season_total}\" trails={trails_open}/{trails_total}"
        )

        today_entry[key] = {
            "snow_24h": snow_24h,
            "snow_7d": snow_7d,
            "base_depth": base_depth,
            "season_total": season_total,
            "trails_open": trails_open,
            "trails_total": trails_total,
            "terrain_pct": terrain_pct,
        }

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
