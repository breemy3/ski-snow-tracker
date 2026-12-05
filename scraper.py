import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo
import urllib.request

DATA_FILE = "snow_data.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

VAIL_RESORTS = {
    "keystone": "https://www.keystoneresort.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
    "breckenridge": "https://www.breckenridge.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
    "beaver_creek": "https://www.beavercreek.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
    "vail": "https://www.vail.com/the-mountain/mountain-conditions/snow-and-weather-report.aspx",
    "crested_butte": "https://www.skicb.com/the-mountain/mountain-conditions/weather-report.aspx",
}

PALISADES_URL = "https://www.palisadestahoe.com/mountain-information/mountain-report"


def fetch_html(url: str) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def to_int(val, default=0) -> int:
    if val is None:
        return default
    m = re.search(r"-?\d+", str(val))
    return int(m.group(0)) if m else default


def parse_vail_resort(html: str) -> tuple[dict, list]:
    m = re.search(r"FR\.SnowReportSettings\s*=\s*(\{.*?\});\s*\n", html, re.DOTALL)
    if m:
        payload = json.loads(m.group(1))
        sr = payload.get("SnowReportData", {})

        # Extract open/total trails & terrain percentage from Vail Resorts payload
        trails = sr.get("Trails", {}) or payload.get("TerrainData", {}).get("Trails", {})
        trails_open = to_int(trails.get("Open") or sr.get("OpenTrails"))
        trails_total = to_int(trails.get("Total") or sr.get("TotalTrails"))
        pct_open = to_int(trails.get("PercentOpen") or sr.get("PercentTerrainOpen"))

        # Fallback regex if trail counts sit in the rendered HTML summary block
        if trails_total == 0:
            tm = re.search(r"(\d+)\s*/\s*(\d+)\s*(?:Trails|Runs)", html, re.I)
            if tm:
                trails_open, trails_total = int(tm.group(1)), int(tm.group(2))
        if pct_open == 0 and trails_total > 0:
            pct_open = round((trails_open / trails_total) * 100)

        stats = {
            "snow_24h": to_int(sr.get("TwentyFourHourSnowfall", {}).get("Inches")),
            "snow_7d": to_int(sr.get("SevenDaySnowfall", {}).get("Inches")),
            "base_depth": to_int(sr.get("BaseDepth", {}).get("Inches")),
            "season_total": to_int(sr.get("CurrentSeason", {}).get("Inches")),
            "trails_open": trails_open,
            "trails_total": trails_total,
            "terrain_pct": pct_open,
        }

        forecast = []
        for d in payload.get("ForecastData", [])[:5]:
            day_name = d.get("DayOfWeek", "")[:3] or "Day"
            hi = to_int(d.get("HighTempF"))
            lo = to_int(d.get("LowTempF"))
            day_snow = d.get("DaySnowfallInches", "0")
            night_snow = d.get("NightSnowfallInches", "0")
            snow_str = (
                f'{day_snow}"'
                if str(day_snow) != "0"
                else (f'{night_snow}"' if str(night_snow) != "0" else '0"')
            )
            forecast.append({"day": day_name, "snow": snow_str, "high": hi, "low": lo})
        return stats, forecast

    def grab(label):
        rx = re.search(rf"(\d+)\s*in\s*</[^>]+>\s*<[^>]+>\s*{label}", html, re.I)
        return int(rx.group(1)) if rx else 0

    tm = re.search(r"(\d+)\s*/\s*(\d+)\s*(?:Trails|Runs)", html, re.I)
    t_open = int(tm.group(1)) if tm else 0
    t_tot = int(tm.group(2)) if tm else 0

    stats = {
        "snow_24h": grab("24 Hour"),
        "snow_7d": grab("7 Day"),
        "base_depth": grab("Base"),
        "season_total": grab("Current Season"),
        "trails_open": t_open,
        "trails_total": t_tot,
        "terrain_pct": round((t_open / t_tot) * 100) if t_tot > 0 else 0,
    }
    return stats, []


def parse_palisades(html: str) -> tuple[dict, list]:
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.DOTALL)
    if m:
        blob = json.dumps(json.loads(m.group(1)))

        def find_num(key):
            km = re.search(rf'"{key}"\s*:\s*"?(\d+)"?', blob)
            return int(km.group(1)) if km else 0

        t_open = find_num("openTrails") or find_num("trailsOpen")
        t_tot = find_num("totalTrails") or find_num("trailsTotal")
        pct = find_num("percentTerrainOpen") or (round((t_open / t_tot) * 100) if t_tot > 0 else 0)

        stats = {
            "snow_24h": find_num("last24HoursInches") or find_num("twentyFourHourSnowfall"),
            "snow_7d": find_num("last7DaysInches") or find_num("sevenDaySnowfall"),
            "base_depth": find_num("baseDepthInches") or find_num("base"),
            "season_total": find_num("seasonTotalInches") or find_num("seasonTotal"),
            "trails_open": t_open,
            "trails_total": t_tot,
            "terrain_pct": pct,
        }
        return stats, []
    return {
        "snow_24h": 0,
        "snow_7d": 0,
        "base_depth": 0,
        "season_total": 0,
        "trails_open": 0,
        "trails_total": 0,
        "terrain_pct": 0,
    }, []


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

    for key, url in VAIL_RESORTS.items():
        try:
            html = fetch_html(url)
            stats, fc = parse_vail_resort(html)
            today_entry[key] = carry_forward_missing(stats, last_known.get(key))
            if fc:
                data["forecasts"][key] = fc
        except Exception as e:
            print(f"Warning: {key} scrape failed ({e}); carrying forward prior totals.")
            if key in last_known:
                prev = last_known[key].copy()
                prev["snow_24h"] = 0
                today_entry[key] = prev

    try:
        p_html = fetch_html(PALISADES_URL)
        p_stats, p_fc = parse_palisades(p_html)
        today_entry["palisades_tahoe"] = carry_forward_missing(p_stats, last_known.get("palisades_tahoe"))
        if p_fc:
            data["forecasts"]["palisades_tahoe"] = p_fc
    except Exception as e:
        print(f"Warning: palisades_tahoe scrape failed ({e}); carrying forward prior totals.")
        if "palisades_tahoe" in last_known:
            prev = last_known["palisades_tahoe"].copy()
            prev["snow_24h"] = 0
            today_entry["palisades_tahoe"] = prev

    data["history"][today_str] = today_entry
    data["last_updated"] = now.strftime("%Y-%m-%d %I:%M %p %Z")

    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)

    print(f"Successfully logged snow stakes & terrain for {today_str}.")


if __name__ == "__main__":
    main()
