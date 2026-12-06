import json
import re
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

RESORT_META = {
    "keystone": {
        "name": "Keystone",
        "lat": 39.5817,
        "lon": -105.9436,
        "ots_page": "https://www.onthesnow.com/colorado/keystone/skireport",
        "ots_state": "https://www.onthesnow.com/colorado/skireport",
    },
    "breckenridge": {
        "name": "Breckenridge",
        "lat": 39.4806,
        "lon": -106.0667,
        "ots_page": "https://www.onthesnow.com/colorado/breckenridge/skireport",
        "ots_state": "https://www.onthesnow.com/colorado/skireport",
    },
    "beaver_creek": {
        "name": "Beaver Creek",
        "lat": 39.6042,
        "lon": -106.5165,
        "ots_page": "https://www.onthesnow.com/colorado/beaver-creek/skireport",
        "ots_state": "https://www.onthesnow.com/colorado/skireport",
    },
    "vail": {
        "name": "Vail",
        "lat": 39.6061,
        "lon": -106.3550,
        "ots_page": "https://www.onthesnow.com/colorado/vail/skireport",
        "ots_state": "https://www.onthesnow.com/colorado/skireport",
    },
    "crested_butte": {
        "name": "Crested Butte Mountain Resort",
        "lat": 38.8997,
        "lon": -106.9658,
        "ots_page": "https://www.onthesnow.com/colorado/crested-butte-mountain-resort/skireport",
        "ots_state": "https://www.onthesnow.com/colorado/skireport",
    },
    "palisades_tahoe": {
        "name": "Palisades Tahoe",
        "lat": 39.1969,
        "lon": -120.2356,
        "ots_page": "https://www.onthesnow.com/california/palisades-tahoe/skireport",
        "ots_state": "https://www.onthesnow.com/california/skireport",
    },
}


def fetch_text(url: str, custom_headers=None) -> str:
    req = urllib.request.Request(url, headers=custom_headers or HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def to_int(val, default=0) -> int:
    if val is None:
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def strip_tags(html: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.I)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.DOTALL | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def deep_find_numbers(obj, target_keys: set, found: dict):
    """Recursively searches JSON structures for matching metric keys regardless of nesting."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = k.lower()
            if kl in target_keys and isinstance(v, (int, float, str)):
                num = to_int(v, default=-1)
                if num >= 0 and kl not in found:
                    found[kl] = num
            else:
                deep_find_numbers(v, target_keys, found)
    elif isinstance(obj, list):
        for item in obj:
            deep_find_numbers(item, target_keys, found)


def parse_onthesnow_resort(html: str) -> dict:
    """Extracts 24h, 7d, base depth, season total, and open/total runs from OnTheSnow HTML + JSON."""
    plain = strip_tags(html)

    def grab_labeled(patterns):
        for pat in patterns:
            m = re.search(pat, plain, re.I)
            if m:
                return int(m.group(1))
        return None

    snow_24h = grab_labeled([
        r"(?:24\s*h(?:our)?|last\s*24\s*h(?:ours)?)\s*(?:snowfall)?\s*[:\-]?\s*(\d+)\s*(?:\"|in)",
        r"(\d+)\s*(?:\"|in)\s*(?:24\s*h(?:our)?|last\s*24)",
    ])
    snow_7d = grab_labeled([
        r"(?:7\s*day|last\s*7\s*days)\s*(?:snowfall)?\s*[:\-]?\s*(\d+)\s*(?:\"|in)",
        r"(\d+)\s*(?:\"|in)\s*(?:7\s*day|last\s*7)",
    ])
    base_depth = grab_labeled([
        r"(\d+)\s*(?:\"|in)\s*(?:Mid\s*Mountain|Base\s*Depth|Base)",
        r"(?:Base\s*Depth|Snow\s*depth)\s*[:\-]?\s*(\d+)\s*(?:\"|in)",
    ])
    season_total = grab_labeled([
        r"(?:Season\s*Total|Current\s*Season)\s*[:\-]?\s*(\d+)\s*(?:\"|in)",
        r"(\d+)\s*(?:\"|in)\s*(?:Season\s*Total|Current\s*Season)",
    ])

    runs_match = re.search(r"(\d+)\s*(?:of|/)\s*(\d+)\s*(?:runs|trails)", plain, re.I)
    trails_open = int(runs_match.group(1)) if runs_match else 0
    trails_total = int(runs_match.group(2)) if runs_match else 0

    # Also inspect embedded __NEXT_DATA__ JSON for any metric not caught in visible text
    nm = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.DOTALL)
    if nm:
        try:
            next_obj = json.loads(nm.group(1))
            found = {}
            deep_find_numbers(
                next_obj,
                {"last24", "last7days", "base", "middle", "season", "open", "total", "runsopen", "runstotal"},
                found,
            )
            # OnTheSnow __NEXT_DATA__ stores snow depths in centimeters
            if snow_24h is None and "last24" in found:
                snow_24h = round(found["last24"] / 2.54)
            if snow_7d is None and "last7days" in found:
                snow_7d = round(found["last7days"] / 2.54)
            if base_depth is None and ("middle" in found or "base" in found):
                cm_val = found.get("middle") or found.get("base", 0)
                base_depth = round(cm_val / 2.54)
            if season_total is None and "season" in found:
                season_total = round(found["season"] / 2.54)
            if trails_total == 0 and "open" in found and "total" in found:
                trails_open, trails_total = found["open"], found["total"]
        except Exception:
            pass

    terrain_pct = round((trails_open / trails_total) * 100) if trails_total > 0 else 0

    return {
        "snow_24h": snow_24h or 0,
        "snow_7d": snow_7d or 0,
        "base_depth": base_depth or 0,
        "season_total": season_total or 0,
        "trails_open": trails_open,
        "trails_total": trails_total,
        "terrain_pct": terrain_pct,
    }


def parse_state_table_fallback(state_html: str, resort_name: str) -> dict:
    """Fallback parser reading OnTheSnow's state-level overview table row for the resort."""
    plain = strip_tags(state_html)
    # Row pattern: <Resort Name> <Base>" <Open>/<Total> Lifts <Open>/<Total> Runs <3Day>"
    pat = re.compile(
        rf"{re.escape(resort_name)}\s+(\d+)(?:-\d+)?\"\s+\d+\s*/\s*\d+\s+(\d+)\s*/\s*(\d+)",
        re.I,
    )
    m = pat.search(plain)
    if not m:
        return {}
    base_d = int(m.group(1))
    t_open = int(m.group(2))
    t_tot = int(m.group(3))
    return {
        "base_depth": base_d,
        "trails_open": t_open,
        "trails_total": t_tot,
        "terrain_pct": round((t_open / t_tot) * 100) if t_tot > 0 else 0,
    }


def fetch_nws_5day(lat: float, lon: float) -> list:
    points = json.loads(fetch_text(f"https://api.weather.gov/points/{lat},{lon}", NWS_HEADERS))
    forecast_url = points["properties"]["forecast"]
    fc_data = json.loads(fetch_text(forecast_url, NWS_HEADERS))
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

    # Find most recent prior date to protect cumulative season totals if a field is missing
    prior_dates = [d for d in sorted(data["history"].keys()) if d < today_str]
    last_known = data["history"][prior_dates[-1]] if prior_dates else {}

    state_cache = {}
    today_entry = {}

    for key, meta in RESORT_META.items():
        prev = last_known.get(key, {})
        stats = {}
        try:
            html = fetch_text(meta["ots_page"])
            stats = parse_onthesnow_resort(html)
            print(f"[LIVE] {key}: 24h={stats['snow_24h']}\" 7d={stats['snow_7d']}\" base={stats['base_depth']}\" season={stats['season_total']}\" trails={stats['trails_open']}/{stats['trails_total']}")
        except Exception as e:
            print(f"[WARN] {key} resort page failed ({e}), trying state table fallback...")

        # Supplement with state table if trails or base depth came back 0
        if stats.get("trails_total", 0) == 0 or stats.get("base_depth", 0) == 0:
            try:
                st_url = meta["ots_state"]
                if st_url not in state_cache:
                    state_cache[st_url] = fetch_text(st_url)
                fb = parse_state_table_fallback(state_cache[st_url], meta["name"])
                for k_fb, v_fb in fb.items():
                    if stats.get(k_fb, 0) == 0 and v_fb > 0:
                        stats[k_fb] = v_fb
            except Exception as e:
                print(f"[WARN] {key} state table fallback failed: {e}")

        # Ensure cumulative season_total never drops below prior day's total
        prev_season = prev.get("season_total", 0)
        if stats.get("season_total", 0) < prev_season:
            # If 24h snow was captured but season total wasn't exposed, increment season total
            if stats.get("snow_24h", 0) > 0:
                stats["season_total"] = prev_season + stats["snow_24h"]
            else:
                stats["season_total"] = prev_season

        if stats.get("base_depth", 0) == 0:
            stats["base_depth"] = prev.get("base_depth", 0)

        today_entry[key] = {
            "snow_24h": stats.get("snow_24h", 0),
            "snow_7d": stats.get("snow_7d", 0),
            "base_depth": stats.get("base_depth", 0),
            "season_total": stats.get("season_total", 0),
            "trails_open": stats.get("trails_open", 0),
            "trails_total": stats.get("trails_total", 0),
            "terrain_pct": stats.get("terrain_pct", 0),
        }

        try:
            fc = fetch_nws_5day(meta["lat"], meta["lon"])
            if fc:
                data["forecasts"][key] = fc
        except Exception as e:
            print(f"[WARN] {key} NWS forecast failed: {e}")

    data["history"][today_str] = today_entry
    data["last_updated"] = now.strftime("%Y-%m-%d %I:%M %p %Z")

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    print(f"Finished updating {today_str}.")


if __name__ == "__main__":
    main()
