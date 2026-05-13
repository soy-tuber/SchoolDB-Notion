"""日次更新パイプライン (Windows + Notion + Gemini版).

- お知らせDB: ニュース/お知らせ全般を投入
- 学校イベントDB: 日付つき future イベントを投入

実行:
    cd C:\\jr-high-db-notion
    uv run python daily_update.py
"""

from __future__ import annotations

import re
import time

import requests
from dotenv import load_dotenv

# .env 読み込み (cwd の .env を探す)
load_dotenv()

import notion_adapter
from cleaners import HEADERS, classify, clean_title, is_junk
from gemini_extractor import extract_news_and_events

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def step_fetch(targets: list[dict]) -> dict[str, str]:
    """各学校の公式URLからHTML取得。 returns {page_id: html}"""
    print(f"[fetch] {len(targets)}校をrequestsで取得開始")
    results: dict[str, str] = {}
    ok = fail = 0
    for t in targets:
        try:
            resp = requests.get(t["official_url"], headers=HEADERS, timeout=15, allow_redirects=True)
            resp.encoding = resp.apparent_encoding
            if resp.status_code == 200 and len(resp.text) > 3000:
                results[t["page_id"]] = resp.text
                ok += 1
            else:
                fail += 1
        except Exception as e:
            print(f"  [fetch] {t['name']} error: {e}")
            fail += 1
        time.sleep(0.5)
    print(f"[fetch] 完了: OK:{ok} FAIL:{fail}")
    return results


def step_extract(htmls: dict[str, str], targets: list[dict]) -> dict[str, dict]:
    """Gemini で news + events を抽出。
    Returns: {pid: {"news": [...], "events": [...]}}
    """
    name_by_pid = {t["page_id"]: t["name"] for t in targets}
    out: dict[str, dict] = {}
    total_news = total_events = 0
    for pid, html in htmls.items():
        result = extract_news_and_events(html, name_by_pid.get(pid, ""))
        out[pid] = result
        total_news += len(result.get("news", []))
        total_events += len(result.get("events", []))
    print(f"[extract] news {total_news}件 / events {total_events}件 抽出")
    return out


def step_save_news(per_school: dict[str, dict]) -> int:
    """お知らせDBへ重複なく投入"""
    pids = list(per_school.keys())
    existing: dict[str, set[str]] = {
        pid: notion_adapter.existing_titles_for_school(pid) for pid in pids
    }

    inserted = 0
    today = time.strftime("%Y-%m-%d")

    for pid, data in per_school.items():
        for u in data.get("news", []):
            if not isinstance(u, dict):
                continue
            title = clean_title(u.get("title", ""))
            if is_junk(title):
                continue

            date = u.get("date")
            if date and not DATE_RE.match(date):
                date = None
            if date and date > today:
                date = None

            category = classify(title)
            if category not in ("news", "exam", "event", "club", "admission", "other"):
                category = "news"
            # Gemini が返した category 優先（タイトルからの推定より精度高い）
            gemini_cat = u.get("category")
            if gemini_cat in ("news", "exam", "event", "club", "admission", "other"):
                category = gemini_cat

            if title in existing[pid]:
                continue

            try:
                notion_adapter.insert_update(
                    school_page_id=pid,
                    title=title,
                    url=u.get("url") or "",
                    category=category,
                    published_date=date,
                )
                existing[pid].add(title)
                inserted += 1
            except Exception as e:
                print(f"  [news] insert error ({title[:30]}...): {e}")

    print(f"[news] 新着{inserted}件を お知らせDB に投入")
    return inserted


def step_save_events(per_school: dict[str, dict]) -> int:
    """学校イベントDBへ重複なく投入 (date明記+future or null)"""
    pids = list(per_school.keys())
    existing: dict[str, set[str]] = {
        pid: notion_adapter.existing_event_names_for_school(pid) for pid in pids
    }

    inserted = 0
    today = time.strftime("%Y-%m-%d")

    for pid, data in per_school.items():
        for ev in data.get("events", []):
            if not isinstance(ev, dict):
                continue
            name = clean_title(ev.get("name", ""))
            if not name or len(name) <= 4:
                continue

            date = ev.get("date")
            if date and not DATE_RE.match(date):
                date = None
            # 過去イベントはスキップ (events DBは未来 only、過去は news 側にある)
            if date and date < today:
                continue
            # date 完全に不明なものはスキップ (Geminiの指示にもあるが念押し)
            if not date:
                continue

            etype = ev.get("type") or "その他"
            target = ev.get("target") or "受験生+保護者"
            reg = bool(ev.get("registration_required", True))
            url = ev.get("url") or None

            # 重複チェック (名前ベース)
            if name in existing[pid]:
                continue

            try:
                notion_adapter.insert_event(
                    school_page_id=pid,
                    name=name,
                    event_type=etype,
                    target=target,
                    date=date,
                    registration_required=reg,
                    url=url,
                )
                existing[pid].add(name)
                inserted += 1
            except Exception as e:
                print(f"  [events] insert error ({name[:30]}...): {e}")

    print(f"[events] 新着{inserted}件を 学校イベントDB に投入")
    return inserted


def main() -> None:
    print("=" * 50)
    print("[daily-notion] パイプライン開始")
    print("=" * 50)

    targets = notion_adapter.fetch_watch_targets()
    if not targets:
        print("[daily-notion] ウォッチ対象0校。終了")
        return
    print(f"[daily-notion] ウォッチ対象 {len(targets)}校: {', '.join(t['name'] for t in targets)}")

    htmls = step_fetch(targets)
    if not htmls:
        print("[daily-notion] HTML取得0件。終了")
        return

    per_school = step_extract(htmls, targets)
    if not per_school:
        print("[daily-notion] 抽出0件。終了")
        return

    n_news = step_save_news(per_school)
    n_events = step_save_events(per_school)
    print(f"\n[daily-notion] 完了: お知らせ {n_news}件 / イベント {n_events}件")


if __name__ == "__main__":
    main()
