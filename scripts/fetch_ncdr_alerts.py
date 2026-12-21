import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
import requests

NCDR_JSON_FEED = "https://alerts.ncdr.nat.gov.tw/JSONAtomFeed.ashx"
MAX_ALERTS = 25          # 最多輸出幾筆最新有效示警
CAP_DETAIL_LIMIT = 15    # 最多抓幾筆完整 CAP XML（間隔 2 秒，約需 30 秒，避免觸發 429）
REQUEST_DELAY_SEC = 2.0  # 每筆 XML 請求間隔秒數
ONLY_ACTIVE = True

HEADERS = {
    "User-Agent": "TaiwanDisasterGuide-Bot/1.0 (+https://109206032-stu.github.io/-/)"
}
TW_TZ = timezone(timedelta(hours=8))

TAIWAN_COUNTIES = [
    "台北市", "新北市", "基隆市", "桃園市", "新竹市", "新竹縣",
    "苗栗縣", "台中市", "彰化縣", "南投縣", "雲林縣", "嘉義市",
    "嘉義縣", "台南市", "高雄市", "屏東縣", "宜蘭縣", "花蓮縣",
    "台東縣", "澎湖縣", "金門縣", "連江縣"
]

def strip_html(text: str) -> str:
    return re.sub(r"<[^>]+>", "", str(text or "")).strip()

def normalize_tw_text(text: str) -> str:
    return str(text or "").replace("臺", "台")

def extract_counties(text: str) -> list:
    norm = normalize_tw_text(text)
    return [c for c in TAIWAN_COUNTIES if c in norm]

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

def extract_cap_link(entry: dict) -> str:
    links = entry.get("link", [])
    if isinstance(links, dict):
        links = [links]
    for lk in links:
        if isinstance(lk, dict):
            href = lk.get("@href") or lk.get("href") or ""
            rel = str(lk.get("@rel", "")).lower()
            if href and (
                href.lower().endswith(".cap")
                or "cap" in href.lower()
                or "xml" in href.lower()
                or rel == "alternate"
            ):
                return href
    return ""

def parse_cap_xml(url: str) -> dict:
    """讀取單筆 CAP v1.2 XML，回傳詳細欄位與縣市區域"""
    res = requests.get(url, headers=HEADERS, timeout=15)
    if res.status_code == 429:
        raise RuntimeError("HTTP_429")
    res.raise_for_status()

    root = ET.fromstring(res.content)
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
    info = root.find(f"{ns}info")
    if info is None:
        return {}

    def get_text(parent, tag):
        el = parent.find(f"{ns}{tag}")
        return el.text.strip() if el is not None and el.text else ""

    area_descs = []
    for area in info.findall(f"{ns}area"):
        ad = get_text(area, "areaDesc")
        if ad:
            area_descs.append(ad)

    return {
        "event": get_text(info, "event"),
        "severity": get_text(info, "severity"),
        "headline": get_text(info, "headline"),
        "description": get_text(info, "description"),
        "instruction": get_text(info, "instruction"),
        "effective": get_text(info, "effective"),
        "expires": get_text(info, "expires"),
        "areaDesc": "、".join(dict.fromkeys(area_descs))
    }

def main():
    resp = requests.get(NCDR_JSON_FEED, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    data = resp.json()

    entries = data.get("entry", [])
    if isinstance(entries, dict):
        entries = [entries]

    now_tw = datetime.now(TW_TZ)
    alerts = []
    cap_fetched = 0
    rate_limited = False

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
        sender = (
            author_raw.get("name", "NCDR 災害防救科技中心")
            if isinstance(author_raw, dict)
            else str(author_raw or "NCDR 災害防救科技中心")
        )
        updated = entry.get("updated", "")
        expires_raw = entry.get("expires", "") or entry.get("cap:expires", "")

        if ONLY_ACTIVE and expires_raw:
            try:
                exp_dt = datetime.fromisoformat(str(expires_raw).replace("Z", "+00:00")).astimezone(TW_TZ)
                if exp_dt < now_tw:
                    continue
            except Exception:
                pass

        # 先試著從摘要抓縣市
        initial_counties = extract_counties(f"{title} {summary}")
        alert_item = {
            "identifier": str(entry.get("id", f"NCDR-{idx + 1}")),
            "sender": strip_html(sender),
            "event": cat_term or title.split(" ")[0],
            "severity": normalize_severity(f"{title} {summary}"),
            "headline": title,
            "description": summary or "請點擊相關單位公告查閱詳細示警內容。",
            "instruction": "請密切留意中央氣象署及地方政府最新防災公告，並遠離危險區域。",
            "effective": format_time(updated) or now_tw.strftime("%Y-%m-%d %H:%M"),
            "expires": format_time(expires_raw) or "依官方最新公告為準",
            "areaDesc": "、".join(initial_counties) if initial_counties else "台灣地區（詳見說明）"
        }

        # 抓取完整 CAP v1.2 XML 補齊縣市、說明與應變建議
        if not rate_limited and cap_fetched < CAP_DETAIL_LIMIT:
            cap_url = extract_cap_link(entry)
            if cap_url:
                try:
                    detail = parse_cap_xml(cap_url)
                    for k in ("event", "headline", "description", "instruction"):
                        if detail.get(k):
                            alert_item[k] = strip_html(detail[k])
                    if detail.get("effective"):
                        alert_item["effective"] = format_time(detail["effective"])
                    if detail.get("expires"):
                        alert_item["expires"] = format_time(detail["expires"])
                    if detail.get("severity"):
                        alert_item["severity"] = normalize_severity(detail["severity"])

                    # 合併並萃取出真正的台灣縣市名稱
                    raw_area = detail.get("areaDesc", "")
                    counties = extract_counties(f"{raw_area} {alert_item['headline']} {alert_item['description']}")
                    if counties:
                        alert_item["areaDesc"] = "、".join(counties)
                    elif raw_area:
                        alert_item["areaDesc"] = raw_area

                    cap_fetched += 1
                    time.sleep(REQUEST_DELAY_SEC)
                except RuntimeError as e:
                    if str(e) == "HTTP_429":
                        print("偵測到 NCDR HTTP 429 限流，停止後續 XML 抓取，保留已取得資料。")
                        rate_limited = True
                except Exception as e:
                    print(f"略過單筆 CAP XML（{e}）")

        alerts.append(alert_item)

    output = {
        "updated_at": now_tw.strftime("%m/%d %H:%M"),
        "source": "NCDR 民生示警公開資料平台",
        "alerts": alerts
    }

    with open("alerts.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"已更新 alerts.json，共 {len(alerts)} 筆有效警報（已解析 {cap_fetched} 筆 CAP XML）。")

if __name__ == "__main__":
    main()
