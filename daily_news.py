"""每日教育跨界動態早報：抓新聞 → Gemini 摘要 → 推送到 LINE"""
import json
import os
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote
from datetime import datetime, timedelta, timezone

import requests

# (標籤, 搜尋條件, 標題必須包含的字, 最多幾則, 顏色)
TAGS = [
    ("AI教育", "AI 教育", None, 2, "#3B5BDB"),
    ("108課綱", "108課綱", None, 1, "#0B7285"),
    ("雙語教育", "雙語教育", None, 1, "#2B8A3E"),
    ("台語", "台語 (教育 OR 學校 OR 課程 OR 認證)", None, 1, "#E67700"),
    ("閩南語", "閩南語 (教育 OR 學校 OR 課程 OR 認證)", None, 1, "#862E9C"),
    ("產學合作", "產學合作", None, 1, "#5F3DC4"),
    ("翰林", "翰林 (出版 OR 教育 OR 教材 OR 課本)", "翰林", 1, "#C92A2A"),
    ("康軒", "康軒", "康軒", 1, "#D9480F"),
    ("南一", "南一 (書局 OR 出版 OR 教材 OR 課本)", "南一", 1, "#A61E4D"),
    ("奇鼎", "奇鼎 (教育 OR 出版 OR 教材)", "奇鼎", 1, "#495057"),
]
MODEL = "gemini-flash-latest"


def fetch_news():
    news, seen = [], set()
    for tag, query, must, *_ in TAGS:
        r = requests.get(
            "https://news.google.com/rss/search",
            params={"q": f"{query} when:1d", "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"},
            timeout=30,
        )
        r.raise_for_status()
        found = 0
        for item in ET.fromstring(r.content).findall("./channel/item"):
            title = item.findtext("title")
            # 去掉「台南一中」這類誤判
            plain = title.replace("台南一", "").replace("臺南一", "")
            if title in seen or (must and must not in plain):
                continue
            seen.add(title)
            news.append({"tag": tag, "title": title, "link": item.findtext("link")})
            found += 1
            if found == 8:
                break
        print(f"#{tag}：候選 {found} 則")
    return news


def summarize(news):
    titles = "\n".join(f"{n}. [#{x['tag']}] {x['title']}" for n, x in enumerate(news, 1))
    limits = "、".join(f"#{t[0]} 最多 {t[3]} 則" for t in TAGS)
    prompt = (
        "以下是今天的新聞標題，方括號是搜尋標籤。請依各標籤上限挑選教育工作者最該關注的新聞："
        f"{limits}。排除與教育無關或與標籤不符的同名內容，重複事件只選一則，沒有合適的就不選。"
        "用台灣繁體中文各寫一句 50 字以內的重點，只能根據標題，不可自行補充細節。\n"
        '只回傳 JSON 陣列：[{"id": 編號, "summary": "重點"}]\n\n' + titles
    )
    for attempt in range(3):
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
            headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=120,
        )
        if r.status_code not in (429, 500, 503) or attempt == 2:
            break
        time.sleep(30)
    print("Gemini 回應狀態：", r.status_code)
    if not r.ok:
        print(r.text)
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"]["parts"]
    return json.loads("".join(p.get("text", "") for p in parts))


def text(value, **style):
    return {"type": "text", "text": value, "wrap": True, **style}


def bubble(item, summary, color):
    url = item["link"]
    if len(url) > 1000:  # LINE 按鈕網址上限 1000 字
        url = "https://news.google.com/search?q=" + quote(item["title"][:60])
    return {
        "type": "bubble",
        "header": {
            "type": "box", "layout": "vertical", "backgroundColor": color,
            "contents": [text(f"#{item['tag']}", color="#FFFFFF", weight="bold", size="lg")],
        },
        "body": {
            "type": "box", "layout": "vertical", "spacing": "md",
            "contents": [
                text(summary, weight="bold", size="md"),
                text(item["title"], size="xs", color="#868E96", maxLines=3),
            ],
        },
        "footer": {
            "type": "box", "layout": "vertical",
            "contents": [{
                "type": "button", "style": "primary", "color": color,
                "action": {"type": "uri", "label": "閱讀全文", "uri": url},
            }],
        },
    }


def build_message(news, picks):
    chosen = {}
    for p in picks:
        index = int(p["id"]) - 1
        if 0 <= index < len(news):
            chosen.setdefault(news[index]["tag"], []).append((news[index], p["summary"]))
    bubbles = [
        bubble(item, summary, color)
        for tag, _, _, limit, color in TAGS
        for item, summary in chosen.get(tag, [])[:limit]
    ]
    if not bubbles:
        return {"type": "text", "text": "📰 今天沒有符合標籤的新聞。"}
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d")
    return {
        "type": "flex",
        "altText": f"每日教育跨界動態早報 {today}（{len(bubbles[:12])} 則）",
        "contents": {"type": "carousel", "contents": bubbles[:12]},
    }


def push_line(message):
    r = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers={"Authorization": f"Bearer {os.environ['LINE_CHANNEL_ACCESS_TOKEN'].strip()}"},
        json={
            "to": os.environ["LINE_USER_ID"].strip(),
            "messages": [message],
        },
        timeout=30,
    )
    print("LINE 回應：", r.status_code, r.text)
    r.raise_for_status()


def main():
    news = fetch_news()
    picks = summarize(news) if news else []
    push_line(build_message(news, picks))


if __name__ == "__main__":
    main()
