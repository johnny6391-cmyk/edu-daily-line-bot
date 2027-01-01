
"""每日教育跨界動態早報：抓新聞 → Gemini 摘要 → 推送到 LINE"""
import json
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

# 想追蹤的主題，可自行修改
QUERY = "教育 (翰林 OR 康軒 OR 南一 OR AI OR 科技 OR 產業 OR 企業 OR 跨界 OR 跨域) when:1d"
MODEL = "gemini-flash-latest"


def fetch_news(limit=25):
    r = requests.get(
        "https://news.google.com/rss/search",
        params={"q": QUERY, "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"},
        timeout=30,
    )
    r.raise_for_status()
    items = ET.fromstring(r.content).findall("./channel/item")[:limit]
    return [{"title": i.findtext("title"), "link": i.findtext("link")} for i in items]


def summarize(news):
    titles = "\n".join(f"{n}. {x['title']}" for n, x in enumerate(news, 1))
    prompt = (
        "以下是今天的新聞標題。請挑出最值得教育工作者關注的 5 則（重複事件只選一則），"
        "用台灣繁體中文各寫一句 50 字以內的重點。只能根據標題，不可自行補充細節。\n"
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


def build_message(news, picks):
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d")
    message = f"📰 每日教育跨界動態早報 {today}"
    count = 0
    for p in picks:
        index = int(p["id"]) - 1
        if not 0 <= index < len(news):
            continue
        block = f"\n\n{count + 1}. {p['summary']}\n{news[index]['link']}"
        if len(message + block) > 4800:  # LINE 單則文字上限 5000
            break
        message += block
        count += 1
    if count == 0:
        raise RuntimeError("沒有可發送的新聞")
    return message


def push_line(text):
    r = requests.post(
        "https://api.line.me/v2/bot/message/push",
        headers={"Authorization": f"Bearer {os.environ['LINE_CHANNEL_ACCESS_TOKEN'].strip()}"},
        json={
            "to": os.environ["LINE_USER_ID"].strip(),
            "messages": [{"type": "text", "text": text}],
        },
        timeout=30,
    )
    print("LINE 回應：", r.status_code, r.text)
    r.raise_for_status()


def main():
    news = fetch_news()
    print("抓到新聞：", len(news), "則")
    if not news:
        push_line("📰 今天沒有抓到符合主題的新聞。")
        return
    push_line(build_message(news, summarize(news)))


if __name__ == "__main__":
    main()
