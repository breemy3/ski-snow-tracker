import json
import re
from datetime import datetime, timedelta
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
        "lat": 39.5817,
        "lon": -105.9436,
        "elev_m": 3425,
        "trails_total": 144,
        "cos_url": "https://coloradoonskis.com/resorts/keystone/",
    },
    "breckenridge": {
        "lat": 39.4806,
        "lon": -106.0667,
        "elev_m": 3425,
        "trails_total": 192,
        "cos_url": "https://coloradoonskis.com/resorts/breckenridge/",
    },
    "beaver_creek": {
        "lat": 39.6042,
        "lon": -106.5165,
        "elev_m": 3290,
        "trails_total": 167,
        "cos_url": "https://coloradoonskis.com/resorts/beaver-creek/",
    },
    "vail": {
        "lat": 39.6061,
        "lon": -106.3550,
        "elev_m": 3350,
        "trails_total": 278,
        "cos_url": "https://coloradoonskis.com/resorts/vail/",
    },
    "crested_butte": {
        "lat": 38.8997,
        "lon": -106.9658,
        "elev_m": 3260,
        "trails_total": 165,
        "cos_url": "https://coloradoonskis.com/resorts/crested-butte/",
    },
    "palisades_tahoe": {
        "lat": 39.1969,
        "lon": -120.2356,
        "elev_m": 2440,
        "trails_total": 296,
        "cos_url": None,
        "snocountry_url": "https://snocountry.com/snow-report/california/palisades-tahoe/",
        "snotel_triplet": "784:CA:SNTL",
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


def fetch_official_resort_mirror(url: str) -> dict:
    """Extracts official resort-reported 24h snow, base depth, and open runs from ColoradoOnSkis."""
    html = fetch_text(url)
    plain = re.sub(r"<[^>]+>", " ", html)
    plain = re.sub(r"\s+", " ", plain)

    m = re.search(
        r"(\d+)\s*inch(?:es)?\s+of\s+new\s+snow\s+overnight\s+on\s+an\s+(\d+)-inch\s+base(?:,\s*and\s+(\d+)\s+of\s+(\d+)\s+runs\s+open)?",
        plain,
        re.I,
    )
    if not m:
        raise ValueError("Could not match resort report summary string")

    return {
        "snow_24h": int(m.group(1)),
        "base_depth": int(m.group(2)),
        "trails_open": int(m.group(3)) if m.group(3) else 0,
        "trails_total": int(m.group(4)) if m.group(4) else 0,
    }


def fetch_palisades_report(snocountry_url: str, snotel_triplet: str, lat: float, lon: float, elev_m: int) -> dict:
    """Pulls Palisades Tahoe's official 6,200' base depth & 24h snow from Palisades Tahoe / SnoCountry."""
    obs = {"has_base": False, "base_depth": 0, "snow_24h": 0}

    # Primary: Palisades Tahoe official Mountain Report page
    try:
        official_html = fetch_text("https://www.palisadestahoe.com/mountain-information/mountain-report")
        official_plain = re.sub(r"<[^>]+>", " ", official_html)
        official_plain = re.sub(r"\s+", " ", official_plain)

        om_base = re.search(r"Palisades\s+Base,\s*el\.\s*6200'[^\d]{0,40}(\d+)", official_plain, re.I)
        if om_base:
            obs["base_depth"] = int(om_base.group(1))
            obs["has_base"] = True

        om_24 = re.search(r"Last\s+24\s+Hour:\s*(\d+)\"", official_plain, re.I)
        if om_24:
            obs["snow_24h"] = int(om_24.group(1))

        om_runs = re.search(r"(\d+)\s*/\s*(\d+)\s*Open\s*Trails", official_plain, re.I)
        if om_runs:
            obs["trails_open"] = int(om_runs.group(1))
            obs["trails_total"] = int(om_runs.group(2))
    except Exception as e:
        print(f"[WARN] Palisades official page fetch failed: {e}")

    # Backup: SnoCountry California report (matches "22-32\" Recent Snowfall")
    if not obs["has_base"]:
        try:
            html = fetch_text(snocountry_url)
            plain = re.sub(r"<[^>]+>", " ", html)
            plain = re.sub(r"\s+", " ", plain)

            bm = (
                re.search(r"(\d+)\s*-\s*\d+\"\s*Recent\s+Snowfall", plain, re.I)
                or re.search(r"Snow\s+Conditions[^\d]{0,60}(\d+)\s*-\s*\d+\"", plain, re.I)
                or re.search(r"Base\s*(?:Depth)?[^\d]{0,20}(\d+)\"", plain, re.I)
            )
            if bm:
                obs["base_depth"] = int(bm.group(1))
                obs["has_base"] = True

            sm = re.search(r"Past\s*24\s*Hours\s+(\d+)\"", plain, re.I)
            if sm:
                obs["snow_24h"] = int(sm.group(1))

            tm = re.search(r"Trails\s+Open\.?\s*(\d+)\s*/\s*(\d+)", plain, re.I)
            if tm:
                obs["trails_open"] = int(tm.group(1))
                obs["trails_total"] = int(tm.group(2))
        except Exception as e:
            print(f"[WARN] SnoCountry Palisades fetch failed: {e}")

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

        if meta.get("cos_url"):
            try:
                obs = fetch_official_resort_mirror(meta["cos_url"])
                print(f"[OFFICIAL] {key}: 24h={obs['snow_24h']}\" base={obs['base_depth']}\" runs={obs['trails_open']}/{obs['trails_total']}")
            except Exception as e:
                print(f"[WARN] {key} mirror failed ({e})")
        elif meta.get("snocountry_url"):
            obs = fetch_palisades_report(
                meta["snocountry_url"],
                meta["snotel_triplet"],
                meta["lat"],
                meta["lon"],
                meta["elev_m"],
            )
            print(f"[OFFICIAL-CA] {key}: 24h={obs.get('snow_24h', 0)}\" base={obs.get('base_depth', 0)}\"")

        snow_24h = obs.get("snow_24h", cur_saved.get("snow_24h", 0))
        prev_base = prev.get("base_depth", 0)
        if obs.get("has_base"):
            base_depth = obs["base_depth"]
        elif obs.get("base_depth", 0) > 0:
            base_depth = obs["base_depth"]
        else:
            base_depth = prev_base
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
