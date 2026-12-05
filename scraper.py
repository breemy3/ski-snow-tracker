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
    # Vail Resorts embeds structured report & forecast JSON inside FR.SnowReportSettings
    m = re.search(r"FR\.SnowReportSettings\s*=\s*(\{.*?\});\s*\n", html, re.DOTALL)
    if m:
        payload = json.loads(m.group(1))
        sr = payload.get("SnowReportData", {})
        stats = {
            "snow_24h": to_int(sr.get("TwentyFourHourSnowfall", {}).get("Inches")),
            "snow_7d": to_int(sr.get("SevenDaySnowfall", {}).get("Inches")),
            "base_depth": to_int(sr.get("BaseDepth", {}).get("Inches")),
            "season_total": to_int(sr.get("CurrentSeason", {}).get("Inches")),
        }
        forecast = []
        days = payload.get("ForecastData", [])
        for d in days[:5]:
            day_name = d.get("DayOfWeek", "")[:3] or "Day"
            hi = to_int(d.get("HighTempF"))
            lo = to_int(d.get("LowTempF"))
            day_snow = d.get("DaySnowfallInches", "0")
            night_snow = d.get("NightSnowfallInches", "0")
            snow_str = f"{day_snow}\"" if str(day_snow) != "0" else (f"{night_snow}\"" if str(night_snow) != "0" else "0\"")
            forecast.append({"day": day_name, "snow": snow_str, "high": hi, "low": lo})
        return stats, forecast

    # Fallback regex extraction from rendered HTML if JSON block format shifts
    def grab(label):
        rx = re.search(rf"(\d+)\s*in\s*</[^>]+>\s*<[^>]+>\s*{label}", html, re.I)
        return int(rx.group(1)) if rx else 0

    stats = {
        "snow_24h": grab("24 Hour"),
        "snow_7d": grab("7 Day"),
        "base_depth": grab("Base"),
        "season_total": grab("Current Season"),
    }
    return stats, []


def parse_palisades(html: str) -> tuple[dict, list]:
    # Extract Next.js __NEXT_DATA__ payload from Palisades Tahoe Mountain Report
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.DOTALL)
    if m:
        blob = json.dumps(json.loads(m.group(1)))
        def find_num(key):
            km = re.search(rf'"{key}"\s*:\s*"?(\d+)"?', blob)
            return int(km.group(1)) if km else 0

        stats = {
            "snow_24h": find_num("last24HoursInches") or find_num("twentyFourHourSnowfall"),
            "snow_7d": find_num("last7DaysInches") or find_num("sevenDaySnowfall"),
            "base_depth": find_num("baseDepthInches") or find_num("base"),
            "season_total": find_num("seasonTotalInches") or find_num("seasonTotal"),
        }
        return stats, []
    return {"snow_24h": 0, "snow_7d": 0, "base_depth": 0, "season_total": 0}, []


def main():
    mst = ZoneInfo("America/Denver")
    now = datetime.now(mst)
    today_str = now.strftime("%Y-%m-%d")

    # Enforce Nov 15 - Apr 15 tracking window
    season_active = (now.month == 11 and now.day >= 15) or (now.month in (12, 1, 2, 3)) or (now.month == 4 and now.day <= 15)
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
            # Protect cumulative season total against transient scrape glitches
            if stats["season_total"] == 0 and key in last_known:
                stats["season_total"] = last_known[key]["season_total"]
                stats["base_depth"] = last_known[key]["base_depth"]
            today_entry[key] = stats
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
        if p_stats["season_total"] == 0 and "palisades_tahoe" in last_known:
            p_stats["season_total"] = last_known["palisades_tahoe"]["season_total"]
            p_stats["base_depth"] = last_known["palisades_tahoe"]["base_depth"]
        today_entry["palisades_tahoe"] = p_stats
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

    print(f"Successfully logged snow stakes for {today_str}.")


if __name__ == "__main__":
    main()
