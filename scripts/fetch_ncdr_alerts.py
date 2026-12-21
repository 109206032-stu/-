import json
import re
from datetime import datetime, timedelta, timezone
import requests

NCDR_JSON_FEED = "https://alerts.ncdr.nat.gov.tw/JSONAtomFeed.ashx"
MAX_ALERTS = 30
ONLY_ACTIVE = True
HEADERS = {
    "User-Agent": "TaiwanDisasterGuide-Bot/1.0 (+https://109206032-stu.github.io/-/)"
}
TW_TZ = timezone(timedelta(hours=8))

def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", str(text or "")).strip()

def format_time(ts: str) -> str:
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(TW_TZ)
        return dt.strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(ts).replace("T", " ")[:16]

def normalize_severity(text: str) -> str:
    t = str(text or "")
    if re.search(r"Extreme|紅色|強烈|一級|規模\s*[6789]", t, re.I):
        return "Extreme"
    if re.search(r"Severe|橙色|豪雨|陸上警報|海上颱風|火災|火警|二級", t, re.I):
        return "Severe"
    return "Moderate"

def main():
    resp = requests.get(NCDR_JSON_FEED, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    data = resp.json()

    entries = data.get("entry", [])
    if isinstance(entries, dict):
        entries = [entries]

    now_tw = datetime.now(TW_TZ)
    alerts = []

    for idx, entry in enumerate(entries):
        if len(alerts) >= MAX_ALERTS:
            break

        category = entry.get("category", {})
        cat_term = ""
        if isinstance(category, dict):
            cat_term = str(category.get("@term", ""))
        elif isinstance(category, list):
            cat_term = " ".join(str(c.get("@term", "")) for c in category if isinstance(c, dict))

        title = strip_html(entry.get("title", "防災示警"))
        if "ncdrSystemTest" in cat_term or "測試" in title:
            continue

        summary_raw = entry.get("summary", {})
        summary = strip_html(summary_raw.get("#text", "") if isinstance(summary_raw, dict) else summary_raw)
        author_raw = entry.get("author", {})
        sender = author_raw.get("name", "NCDR 災害防救科技中心") if isinstance(author_raw, dict) else str(author_raw or "NCDR 災害防救科技中心")
        updated = entry.get("updated", "")
        expires_raw = entry.get("expires", "") or entry.get("cap:expires", "")

        if ONLY_ACTIVE and expires_raw:
            try:
                exp_dt = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00")).astimezone(TW_TZ)
                if exp_dt < now_tw:
                    continue
            except Exception:
                pass

        alerts.append({
            "identifier": str(entry.get("id", f"NCDR-{idx + 1}")),
            "sender": strip_html(sender),
            "event": cat_term or title.split(" ")[0],
            "severity": normalize_severity(f"{title} {summary}"),
            "headline": title,
            "description": summary or "請點擊相關單位公告查閱詳細示警內容。",
            "instruction": "請密切留意中央氣象署及地方政府最新防災公告，並遠離危險區域。",
            "effective": format_time(updated) or now_tw.strftime("%Y-%m-%d %H:%M"),
            "expires": format_time(expires_raw) or "依官方最新公告為準",
            "areaDesc": title
        })

    output = {
        "updated_at": now_tw.strftime("%m/%d %H:%M"),
        "source": "NCDR 民生示警公開資料平台",
        "alerts": alerts
    }

    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"已更新 alerts.json，共 {len(alerts)} 筆有效警報。")

if __name__ == "__main__":
    main()
