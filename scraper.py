import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request

DATA_FILE = "snow_data.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}
NWS_HEADERS = {
    "User-Agent": "(ski-snow-tracker, github-actions@users.noreply.github.com)",
    "Accept": "application/geo+json,application/json",
}

RESORTS = {
    "keystone": {
        "name": "Keystone",
        "lat": 39.5817,
        "lon": -105.9436,
        "trails_total": 144,
        "sc_url": "https://snocountry.com/snow-report/colorado/keystone/",
    },
    "breckenridge": {
        "name": "Breckenridge",
        "lat": 39.4806,
        "lon": -106.0667,
        "trails_total": 192,
        "sc_url": "https://snocountry.com/snow-report/colorado/breckenridge/",
    },
    "beaver_creek": {
        "name": "Beaver Creek",
        "lat": 39.6042,
        "lon": -106.5165,
        "trails_total": 167,
        "sc_url": "https://snocountry.com/snow-report/colorado/beaver-creek/",
    },
    "vail": {
        "name": "Vail",
        "lat": 39.6061,
        "lon": -106.3550,
        "trails_total": 278,
        "sc_url": "https://snocountry.com/snow-report/colorado/vail/",
    },
    "crested_butte": {
        "name": "Crested Butte",
        "lat": 38.8997,
        "lon": -106.9658,
        "trails_total": 165,
        "sc_url": "https://snocountry.com/snow-report/colorado/crested-butte/",
    },
    "palisades_tahoe": {
        "name": "Palisades Tahoe",
        "lat": 39.1969,
        "lon": -120.2356,
        "trails_total": 296,
        "sc_url": "https://snocountry.com/snow-report/california/palisades-tahoe/",
    },
}


def fetch_text(url: str, headers=None) -> str:
    req = urllib.request.Request(url, headers=headers or HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def fetch_json(url: str, headers=None) -> dict:
    return json.loads(fetch_text(url, headers))


def to_int(val, default=0) -> int:
    if val is None:
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def parse_snocountry_page(url: str) -> dict:
    """Extracts 24h snow, base depth (lower bound of base-summit range), and open trails from SnoCountry."""
    html = fetch_text(url)
    plain = re.sub(r"<[^>]+>", " ", html)
    plain = re.sub(r"\s+", " ", plain)

    obs = {"has_base": False, "base_depth": 0, "snow_24h": 0, "trails_open": 0, "trails_total": 0}

    # SnoCountry formats snow depth as either '22 - 32"' or '18"' near Snow Conditions / Base Depth
    bm = (
        re.search(r"Snow\s+Conditions[^\d]{0,80}(\d+)\s*(?:-\s*\d+)?\s*(?:\"|in)", plain, re.I)
        or re.search(r"Base\s*(?:Depth)?[^\d]{0,30}(\d+)\s*(?:-\s*\d+)?\s*(?:\"|in)", plain, re.I)
        or re.search(r"\b(\d{1,3})\s*-\s*\d{1,3}\s*\"", plain)
    )
    if bm:
        obs["base_depth"] = int(bm.group(1))
        obs["has_base"] = True

    # Past 24 Hours snowfall (e.g., 'Past 24 Hours 3"' or 'Past 24 Hours -')
    sm = re.search(r"Past\s*24\s*Hours[^\d\-]{0,20}(\d+)\s*(?:\"|in)", plain, re.I)
    if sm:
        obs["snow_24h"] = int(sm.group(1))

    # Trails open (e.g., 'Trails Open 98 / 296' or '98 of 296 Trails')
    tm = (
        re.search(r"Trails\s*Open[^\d]{0,20}(\d+)\s*(?:/|of)\s*(\d+)", plain, re.I)
        or re.search(r"(\d+)\s*(?:/|of)\s*(\d+)\s*Trails\s*Open", plain, re.I)
    )
    if tm:
        obs["trails_open"] = int(tm.group(1))
        obs["trails_total"] = int(tm.group(2))

    return obs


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
            obs = parse_snocountry_page(meta["sc_url"])
            print(
                f"[LIVE] {key}: 24h={obs['snow_24h']}\" base={obs['base_depth']}\" "
                f"(parsed={obs['has_base']}) trails={obs['trails_open']}/{obs['trails_total']}"
            )
        except Exception as e:
            print(f"[WARN] {key} SnoCountry fetch failed: {e}")

        snow_24h = obs.get("snow_24h", cur_saved.get("snow_24h", 0))
        prev_base = prev.get("base_depth", 0)
        base_depth = obs["base_depth"] if obs.get("has_base") else prev_base

        prev_season = prev.get("season_total", cur_saved.get("season_total", 0))
        season_total = prev_season + snow_24h
        snow_7d = compute_rolling_7d(data["history"], key, today_str, snow_24h)

        trails_open = obs.get("trails_open") or cur_saved.get("trails_open") or prev.get("trails_open", 0)
        trails_total = obs.get("trails_total") or cur_saved.get("trails_total") or prev.get("trails_total", meta["trails_total"])
        terrain_pct = round((trails_open / trails_total) * 100) if trails_total > 0 else 0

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
