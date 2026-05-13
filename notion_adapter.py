"""Notion API adapter for jr-high-db (Windows runtime).

ウォッチ対象=YES の学校のみを対象。
Notion API 2025-09 (data sources) 対応 / notion-client 3.x。

Required env (.env):
- NOTION_TOKEN

Notion data source IDs (MVP Sandbox 2026-05-10構築):
- 学校:        175ca9bc-2921-432e-bbbf-a74aaa101dfb
- お知らせ:    756725a4-bef6-4c1e-909a-9da141ce206d
- 学校イベント: 0379c7ae-3705-48a7-8097-99bcdd502db7
"""

from __future__ import annotations

import os
from datetime import date as _date

from notion_client import Client

SCHOOLS_DS_ID = "175ca9bc-2921-432e-bbbf-a74aaa101dfb"
UPDATES_DS_ID = "756725a4-bef6-4c1e-909a-9da141ce206d"
EVENTS_DS_ID = "0379c7ae-3705-48a7-8097-99bcdd502db7"

# Notion 学校イベントDB の SELECT オプション (gemini_extractor 側と一致させる)
EVENT_TYPES_VALID = {
    "文化祭", "体育祭", "学校見学会", "オープンスクール", "学校説明会",
    "個別相談会", "入試", "入学式", "卒業式", "部活動体験", "帰国生入試", "その他",
}
EVENT_TARGETS_VALID = {"受験生", "保護者", "在校生", "一般", "受験生+保護者"}

_client: Client | None = None


def get_client() -> Client:
    global _client
    if _client is None:
        token = os.environ.get("NOTION_TOKEN")
        if not token:
            raise RuntimeError("NOTION_TOKEN not set (.env を確認)")
        _client = Client(auth=token)
    return _client


def _title_text(prop: dict) -> str:
    items = prop.get("title") or prop.get("rich_text") or []
    return "".join(t.get("plain_text", "") for t in items)


def _query_data_source(data_source_id: str, filter_obj: dict | None = None) -> list[dict]:
    """data_sources.query をページネーション付きで叩く。"""
    client = get_client()
    results: list[dict] = []
    cursor = None
    while True:
        body: dict = {"page_size": 100}
        if filter_obj is not None:
            body["filter"] = filter_obj
        if cursor:
            body["start_cursor"] = cursor
        # notion-client 3.x: data_sources エンドポイントを直接呼ぶ
        resp = client.request(
            path=f"data_sources/{data_source_id}/query",
            method="POST",
            body=body,
        )
        results.extend(resp.get("results", []))
        if not resp.get("has_more"):
            break
        cursor = resp.get("next_cursor")
    return results


def fetch_watch_targets() -> list[dict]:
    """ウォッチ対象=YES の学校。"""
    pages = _query_data_source(
        SCHOOLS_DS_ID,
        filter_obj={"property": "ウォッチ対象", "checkbox": {"equals": True}},
    )
    out: list[dict] = []
    for page in pages:
        props = page["properties"]
        name = _title_text(props.get("学校名", {}))
        url_prop = props.get("公式URL", {})
        official_url = url_prop.get("url") or ""
        if name and official_url:
            out.append({
                "name": name,
                "official_url": official_url,
                "page_id": page["id"],
            })
    return out


def existing_titles_for_school(school_page_id: str) -> set[str]:
    """重複チェック用、その学校に紐づく既存お知らせのタイトル一覧。"""
    pages = _query_data_source(
        UPDATES_DS_ID,
        filter_obj={"property": "学校", "relation": {"contains": school_page_id}},
    )
    titles: set[str] = set()
    for page in pages:
        t = _title_text(page["properties"].get("タイトル", {}))
        if t:
            titles.add(t)
    return titles


def existing_event_names_for_school(school_page_id: str) -> set[str]:
    """重複チェック用、その学校に紐づく既存イベントの「イベント名」一覧。"""
    pages = _query_data_source(
        EVENTS_DS_ID,
        filter_obj={"property": "学校", "relation": {"contains": school_page_id}},
    )
    names: set[str] = set()
    for page in pages:
        n = _title_text(page["properties"].get("イベント名", {}))
        if n:
            names.add(n)
    return names


def insert_event(
    school_page_id: str,
    name: str,
    event_type: str,
    target: str,
    date: str | None,
    registration_required: bool,
    url: str | None,
) -> None:
    """学校イベント 1件を Notion に作成。"""
    client = get_client()
    et = event_type if event_type in EVENT_TYPES_VALID else "その他"
    tg = target if target in EVENT_TARGETS_VALID else "受験生+保護者"
    props: dict = {
        "イベント名": {"title": [{"text": {"content": name[:200]}}]},
        "学校": {"relation": [{"id": school_page_id}]},
        "種別": {"select": {"name": et}},
        "対象": {"select": {"name": tg}},
        "申込必要": {"checkbox": bool(registration_required)},
        "参加予定": {"checkbox": False},
    }
    if date:
        props["開催日"] = {"date": {"start": date}}
    if url:
        props["申込URL"] = {"url": url}
    client.pages.create(
        parent={"type": "data_source_id", "data_source_id": EVENTS_DS_ID},
        properties=props,
    )


def insert_update(school_page_id: str, title: str, url: str, category: str, published_date: str | None) -> None:
    """お知らせ1件を Notion に作成。"""
    client = get_client()
    props: dict = {
        "タイトル": {"title": [{"text": {"content": title[:200]}}]},
        "学校": {"relation": [{"id": school_page_id}]},
        "カテゴリ": {"select": {"name": category}},
        "確認済": {"checkbox": False},
        "取得日時": {"date": {"start": _date.today().isoformat()}},
    }
    if url:
        props["URL"] = {"url": url}
    if published_date:
        props["公開日"] = {"date": {"start": published_date}}
    # notion-client 3.x: data_source_id を parent に指定
    client.pages.create(
        parent={"type": "data_source_id", "data_source_id": UPDATES_DS_ID},
        properties=props,
    )
