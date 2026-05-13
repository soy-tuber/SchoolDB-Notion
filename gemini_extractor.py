"""Gemini API でニュース + イベントを構造化抽出 (Windows runtime).

1リクエストで2配列を返す:
- news: お知らせ全般
- events: 日付つき future event (文化祭/体育祭/説明会等)
"""

from __future__ import annotations

import json
import os

from bs4 import BeautifulSoup
from google import genai
from google.genai import types

DEFAULT_MODEL = "gemini-2.5-flash"

EVENT_TYPES = [
    "文化祭", "体育祭", "学校見学会", "オープンスクール", "学校説明会",
    "個別相談会", "入試", "入学式", "卒業式", "部活動体験", "帰国生入試", "その他",
]
EVENT_TARGETS = ["受験生", "保護者", "在校生", "一般", "受験生+保護者"]

_client: genai.Client | None = None


def get_client() -> genai.Client:
    global _client
    if _client is None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY not set (.env を確認)")
        _client = genai.Client(api_key=api_key)
    return _client


def extract_news_and_events(
    html: str, school_name: str, model: str = DEFAULT_MODEL
) -> dict:
    """1リクエストで news と events を抽出。

    Returns:
        {"news": [...], "events": [...]}
        news: [{title, date(YYYY-MM-DD|null), category, url}]
        events: [{name, date(YYYY-MM-DD|null), type, target, registration_required, url}]
    """
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "iframe", "header", "footer", "nav"]):
        tag.decompose()
    text = soup.get_text(separator="\n", strip=True)[:4000]

    types_list = " / ".join(EVENT_TYPES)
    targets_list = " / ".join(EVENT_TARGETS)

    prompt = f"""以下は{school_name}の公式サイトです。掲載情報から JSON オブジェクトを返してください。

出力スキーマ:
{{
  "news": [
    {{"title": "実際のタイトル", "date": "YYYY-MM-DD or null", "category": "news|exam|event|club|admission|other", "url": "URL or null"}}
  ],
  "events": [
    {{"name": "イベント名", "date": "YYYY-MM-DD or null", "type": "種別", "target": "対象", "registration_required": true|false, "url": "URL or null"}}
  ]
}}

【news 抽出ルール】最大10件
- お知らせ・ニュース・最近の更新・行事レポート(過去/現在)を集める
- date はページに明記されている日付のみ。なければ null。推測禁止
- category: 入試/出願/合格発表/募集要項 → "exam", 部活/大会 → "club", 卒業式/入学式/文化祭/体育祭(過去レポート) → "event", 入学関連 → "admission", それ以外 → "news", 判断不可 → "other"
- メニュー項目、ナビ、著作権、連絡先、外部メディア(TBS等)、タイトル4文字以下はスキップ

【events 抽出ルール】最大10件
- **これから開催されるイベント** (文化祭/体育祭/説明会/見学会/オープンスクール/入試など) で **日付が決まっている** ものだけ
- type は次のいずれか: {types_list}
- target は次のいずれか: {targets_list}
- registration_required: 申込制なら true、自由参加なら false、不明なら true
- 過去のレポート (「開催されました」「行いました」) は events に入れない (news側に入る)
- date 不明のものは events に入れない (news側に入る)
- 名前 + 日付の組で識別される自然なイベントだけ

出力は JSON オブジェクトのみ。説明文・コードブロック記号は禁止。

---
{text}
"""
    try:
        client = get_client()
        resp = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json",
            ),
        )
        raw = (resp.text or "").strip()
        if not raw:
            return {"news": [], "events": []}
        data = json.loads(raw)
        return {
            "news": data.get("news") if isinstance(data.get("news"), list) else [],
            "events": data.get("events") if isinstance(data.get("events"), list) else [],
        }
    except Exception as e:
        print(f"  [gemini] extract error ({school_name}): {e}")
        return {"news": [], "events": []}
