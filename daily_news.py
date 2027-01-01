
#!/usr/bin/env python3
import email.utils
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

TZ_TAIPEI = timezone(timedelta(hours=8))

TOPICS = [
    {"name": "社群網路 × 教育", "query": "(社群媒體 OR 社群平台 OR 兒少上網 OR 媒體素養 OR Threads OR TikTok) (教育 OR 校園 OR 青少年)"},
    {"name": "出版社 × 教科書", "query": "(出版社 OR 教科書 OR 數位教材 OR 翰林 OR 康軒 OR 南一 OR 奇鼎) (教育 OR 課綱 OR AI)"},
    {"name": "補習班 × 升學課綱", "query": "(補習班 OR 補教 OR 108課綱 OR 雙語教育 OR 台語 OR 閩南語) (教育 OR AI OR 政策)"},
    {"name": "電子業 × 產學育才", "query": "(電子業 OR 半導體 OR 科技業 OR 產學合作 OR AI教育) (教育 OR 人才培育)"},
]

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"


def fetch_topic_news(topic_name: str, query: str, max_items: int = 4) -> list[dict]:
    url = GOOGLE_NEWS_RSS.format(query=urllib.parse.quote(query))
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
    )
    xml_bytes = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                xml_bytes = resp.read()
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            raise

    root = ET.fromstring(xml_bytes)
    cutoff = datetime.now(TZ_TAIPEI) - timedelta(days=7)
    items, seen = [], set()

    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        if not title or not link:
            continue

        norm = re.sub(r"\s*-\s*[^-]+$", "", title).strip()
        if norm in seen:
            continue
        seen.add(norm)

        pub_dt = None
        if pub_raw:
            try:
                pub_dt = email.utils.parsedate_to_datetime(pub_raw).astimezone(TZ_TAIPEI)
            except Exception:
                pass
        if pub_dt and pub_dt < cutoff:
            continue

        items.append({
            "topic": topic_name,
            "title": title,
            "pub_date": pub_dt.strftime("%m/%d %H:%M") if pub_dt else "近期",
            "sort_ts": pub_dt.timestamp() if pub_dt else 0,
            "link": link,
        })

    items.sort(key=lambda x: x["sort_ts"], reverse=True)
    return items[:max_items]


def collect_all_news() -> dict[str, list[dict]]:
    grouped = {}
    for idx, t in enumerate(TOPICS):
        if idx > 0:
            time.sleep(1.5)
        try:
            grouped[t["name"]] = fetch_topic_news(t["name"], t["query"], max_items=4)
        except Exception as exc:
            print(f"[WARN] 抓取 {t['name']} 失敗: {exc}", file=sys.stderr)
            grouped[t["name"]] = []
    return grouped


def build_fallback_message(grouped: dict[str, list[dict]], today_str: str) -> str:
    lines = [f"📰 【教育跨界動態早報】{today_str}", "（以下為今日精選頭條清單）", ""]
    for topic_name, items in grouped.items():
        lines.append(f"▸ {topic_name}")
        if not items:
            lines.append("• 今日尚無相關新頭條")
        else:
            for it in items[:2]:
                lines.append(f"• {it['title']} ({it['pub_date']})")
                lines.append(f"  {it['link']}")
        lines.append("")
    return "\n".join(lines).strip()


def summarize_with_gemini(grouped: dict[str, list[dict]], today_str: str, api_key: str) -> str:
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    news_lines = []
    for topic_name, items in grouped.items():
        news_lines.append(f"## {topic_name}")
        for idx, it in enumerate(items[:3], 1):
            news_lines.append(f"{idx}. {it['title']} ({it['pub_date']}) | {it['link']}")

    prompt = f"""請將以下 {today_str} 的新聞整理成適合 LINE 手機閱讀的繁體中文「每日教育動態早報」。
規則：
1. 依四大分類各挑 1~2 則最重點新聞，格式：
   • 【精簡標題】
     重點：1句話說明內容與對教育現場的影響。
     連結：原網址
2. 結尾加 1 句「💡 今日觀察」。
3. 總字數 1,000 字內，勿使用 ** 粗體符號。

素材：
{chr(10).join(news_lines)}"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "maxOutputTokens": 1500,
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }

    req_url = f"{endpoint}?{urllib.parse.urlencode({'key': api_key})}"
    req = urllib.request.Request(
        req_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    parts = data["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts).strip()
    return f"📰 【每日教育跨界動態早報】{today_str}\n\n" + text


def push_to_line(text: str, channel_token: str, user_id: str) -> None:
    chunks = [text[i:i + 4500] for i in range(0, len(text), 4500)][:5]
    messages = [{"type": "text", "text": c} for c in chunks]
    req = urllib.request.Request(
        "https://api.line.me/v2/bot/message/push",
        data=json.dumps({"to": user_id, "messages": messages}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {channel_token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"LINE API 錯誤 {resp.status}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"LINE API 錯誤 {exc.code}: {exc.read().decode('utf-8', 'replace')}") from exc


def main() -> int:
    today_str = datetime.now(TZ_TAIPEI).strftime("%Y/%m/%d (%a)")
    grouped = collect_all_news()

    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    if gemini_key:
        try:
            message = summarize_with_gemini(grouped, today_str, gemini_key)
        except Exception as exc:
            print(f"[WARN] Gemini 摘要失敗，改用備援清單: {exc}", file=sys.stderr)
            message = build_fallback_message(grouped, today_str)
    else:
        message = build_fallback_message(grouped, today_str)

    line_token = os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    line_user_id = os.getenv("LINE_USER_ID", "").strip()
    if not line_token or not line_user_id:
        print("[ERROR] 缺少 LINE_CHANNEL_ACCESS_TOKEN 或 LINE_USER_ID", file=sys.stderr)
        return 1

    push_to_line(message, line_token, line_user_id)
    print(f"[OK] 已成功推播 {today_str} 早報至 LINE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
