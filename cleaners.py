"""HTML/title クリーニング規則 + HTTP headers (元 daily_update.py から抽出)"""

from __future__ import annotations

import re

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

# ---- ゴミ判定ルール ----

JUNK_TITLES = {
    "ページの上部へ", "クラブ", "メディア掲載", "説明会情報", "出願者数",
    "合格発表サイト", "一般入試", "ecomame", "留学レポート一覧", "受験生サイト",
    "受験生", "入試特設", "入試関係", "教職員採用", "教職員採用募集",
    "サッカー部", "行事一覧", "学校紹介動画", "大学説明会", "受験の方へ",
    "中学部活紹介", "お知らせ", "・お知らせ", "・説明会",
}

JUNK_PATTERNS = [
    re.compile(r"TBS NEWS DIG|STVニュース|メ〜テレ|日刊スポーツ|THE ANSWER"),
    re.compile(r"ねとらぼ|共同通信|FNNプライム|スポニチ|デイリースポーツ"),
    re.compile(r"ABEMA|Bloomberg|フジテレビ|テレビ朝日|日テレ"),
    re.compile(r"〒\d{3}"),
    re.compile(r"^0\d{1,3}-\d{2,4}-\d{4}"),
    re.compile(r"TEL.*FAX"),
    re.compile(r"Copyright|©"),
    re.compile(r"Top Hosting|Most Visited|Best Web Hosting"),
    re.compile(r"^\d+\s+\S+\s+\S+\s*/\s*"),
    re.compile(r"\(\S\)\s+\d{1,2}:\d{2}\s+\d:\d{2}$"),
]

TITLE_CLEAN_PATTERNS = [
    (re.compile(r"^\.(Sun|Mon|Tue|Wed|Thu|Fri|Sat)\s+"), ""),
    (re.compile(r"\s+MORE\s*(?:JSG Days)?(?:\s+探究)?$"), ""),
    (re.compile(r"\s+#\S+"), ""),
    (re.compile(r"\s+NEW\s*$"), ""),
    (re.compile(r"\s+READ\s*$"), ""),
]

CATEGORY_RULES = [
    (re.compile(r"入試|説明会|出願|合格発表|募集要項|オープンスクール"), "exam"),
    (re.compile(r"部[　 ]|部活|大会|選手権|コンクール|全国大会"), "club"),
    (re.compile(r"卒業式|入学式|始業式|終業式|体育祭|文化祭|修学旅行|研修旅行"), "event"),
    (re.compile(r"採用|募集.*講師|教育実習"), "recruit"),
    (re.compile(r"授業|留学|探究|レポート|研修日記"), "report"),
]


def is_junk(title: str) -> bool:
    if title in JUNK_TITLES:
        return True
    if len(title) <= 4:
        return True
    for pat in JUNK_PATTERNS:
        if pat.search(title):
            return True
    return False


def clean_title(title: str) -> str:
    for pat, repl in TITLE_CLEAN_PATTERNS:
        title = pat.sub(repl, title)
    return title.strip()


def classify(title: str) -> str:
    for pat, cat in CATEGORY_RULES:
        if pat.search(title):
            return cat
    return "news"
