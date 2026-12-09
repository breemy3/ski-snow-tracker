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
        "state_url": "https://snocountry.com/snow-report/colorado/",
        "match_name": r"Keystone\s+Resort",
        "lat": 39.5817,
        "lon": -105.9436,
        "trails_total": 144,
    },
    "breckenridge": {
        "sc_id": "303007",
        "state_url": "https://snocountry.com/snow-report/colorado/",
        "match_name": r"Breckenridge\s+Ski\s+Resort",
        "lat": 39.4806,
        "lon": -106.0667,
        "trails_total": 192,
    },
    "beaver_creek": {
        "sc_id": "303005",
        "state_url": "https://snocountry.com/snow-report/colorado/",
        "match_name": r"Beaver\s+Creek\s+Resort",
        "lat": 39.6042,
        "lon": -106.5165,
        "trails_total": 167,
    },
    "vail": {
        "sc_id": "303023",
        "state_url": "https://snocountry.com/snow-report/colorado/",
        "match_name": r"Vail\s+Mountain\s+Resort",
        "lat": 39.6061,
        "lon": -106.3550,
        "trails_total": 278,
    },
    "crested_butte": {
        "sc_id": "303009",
        "state_url": "https://snocountry.com/snow-report/colorado/",
        "match_name": r"Crested\s+Butte\s+Mountain\s+Resort",
        "lat": 38.8997,
        "lon": -106.9658,
        "trails_total": 165,
    },
    "palisades_tahoe": {
        "sc_id": "916004",
        "state_url": "https://snocountry.com/snow-report/california/",
        "match_name": r"Palisades\s+Tahoe",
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


def parse_state_report(plain_text: str, match_name: str) -> dict:
    """Extracts official resort base depth, 24h snow, and open trails from SnoCountry's state report."""
    # Find the resort heading and inspect the ~500 characters immediately following it
    m = re.search(match_name, plain_text, re.I)
    if not m:
        raise ValueError(f"Resort heading not found for {match_name}")

    window = plain_text[m.end() : m.end() + 550]

    # Matches "27 - 27\". Base Depth" or "22 - 32\". Base Depth" (captures the first/base number)
    bm = re.search(r"(\d+)\s*-\s*\d+\"?\s*\.?\s*Base\s*Depth", window, re.I)
    if not bm:
        raise ValueError(f"Base Depth pattern not found near {match_name}")

    base_depth = int(bm.group(1))

    # Matches "Trails 14 of 157" or "Trails 98 of 296"
    tm = re.search(r"Trails\s+(\d+)\s+of\s+(\d+)", window, re.I)
    trails_open = int(tm.group(1)) if tm else 0
    trails_total = int(tm.group(2)) if tm else 0

    # Matches 24h snowfall right after Base Depth / SnowFall (e.g. "SnowFall. 2\"" or "0\"")
    after_base = window[bm.end() : bm.end() + 140]
    sm = re.search(r"SnowFall[^\d\-]{0,20}(\d+)\s*\"", after_base, re.I)
    snow_24h = int(sm.group(1)) if sm else 0

    return {
        "source": "OFFICIAL-STATE-TABLE",
        "has_base": True,
        "base_depth": base_depth,
        "snow_24h": snow_24h,
        "trails_open": trails_open,
        "trails_total": trails_total,
    }


def fetch_snocountry_backup(sc_id: str) -> dict:
    """Fallback to SnoCountry JSON feed if state table layout changes."""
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

    # Cache the two state report pages once per run
    state_pages = {}
    for url in {meta["state_url"] for meta in RESORTS.values()}:
        try:
            raw = fetch_text(url)
            plain = re.sub(r"<[^>]+>", " ", raw)
            state_pages[url] = re.sub(r"\s+", " ", plain)
        except Exception as e:
            print(f"[WARN] Failed to fetch state page {url}: {e}")

    prior_dates = [d for d in sorted(data["history"].keys()) if d < today_str]
    last_known = data["history"][prior_dates[-1]] if prior_dates else {}
    existing_today = data["history"].get(today_str, {})
    today_entry = {}

    for key, meta in RESORTS.items():
        prev = last_known.get(key, {})
        cur_saved = existing_today.get(key, {})
        obs = {}

        try:
            page_text = state_pages.get(meta["state_url"], "")
            if not page_text:
                raise ValueError("Empty state page")
            obs = parse_state_report(page_text, meta["match_name"])
        except Exception as e:
            print(f"[WARN] {key} state table parse failed ({e}), using backup...")
            try:
                obs = fetch_snocountry_backup(meta["sc_id"])
            except Exception as e2:
                print(f"[WARN] {key} backup failed: {e2}")
        time.sleep(0.2)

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
