import os
import json
import time
import smtplib
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import urllib.request

# =========================================================
# 1. 감시할 종목 설정 (보유 종목 20개)
# =========================================================
WATCHLIST = [
    # --- 한국 종목 (4개) ---
    {"name": "삼성E&A", "lang": "ko"},
    {"name": "HMM", "lang": "ko"},
    {"name": "파수AI", "lang": "ko"},
    {"name": "지니언스", "lang": "ko"},
    # --- 미국 바이오 / 헬스케어 / 리츠 (7개) ---
    {"name": "Vericel VCEL", "lang": "en"},
    {"name": "Welltower WELL", "lang": "en"},
    {"name": "IBB ETF Biotechnology", "lang": "en"},
    {"name": "Regeneron REGN", "lang": "en"},
    {"name": "Sanofi SNY", "lang": "en"},
    {"name": "BeOne Medicines ONC", "lang": "en"},
    {"name": "Agilent Technologies", "lang": "en"},
    # --- 미국 사이버보안 / 네트워크 (9개) ---
    {"name": "BUG ETF Cybersecurity", "lang": "en"},
    {"name": "Palo Alto Networks PANW", "lang": "en"},
    {"name": "A10 Networks ATEN", "lang": "en"},
    {"name": "BlackBerry BB stock", "lang": "en"},
    {"name": "F5 Networks FFIV", "lang": "en"},
    {"name": "Fortinet FTNT", "lang": "en"},
    {"name": "Arista Networks ANET", "lang": "en"},
    {"name": "Okta OKTA", "lang": "en"},
    {"name": "Rubrik RBRK", "lang": "en"},
]

# 2. 악재 / 호재 / 공시·리포트 키워드 사전
BAD_KEYWORDS_KO = [
    "악재", "유상증자", "전환사채", "CB", "횡령", "배임", "압수수색", "소송",
    "리콜", "목표가 하향", "투자의견 하향", "실적 쇼크", "어닝 쇼크", "적자전환",
    "영업손실", "거래정지", "감사의견", "상장폐지", "계약 해지", "하락", "급락", "규제"
]
GOOD_KEYWORDS_KO = [
    "호재", "수주", "공급계약", "단일판매", "목표가 상향", "투자의견 상향",
    "어닝 서프라이즈", "실적 개선", "사상 최대", "흑자전환", "자사주 소각",
    "자사주 매입", "무상증자", "배당 확대", "특허", "FDA 승인", "급등", "리포트"
]
BAD_KEYWORDS_EN = [
    "lawsuit", "downgrade", "recall", "SEC investigation", "guidance cut",
    "miss", "plunge", "probe", "antitrust", "ban", "delay", "shortage", "slump"
]
GOOD_KEYWORDS_EN = [
    "upgrade", "beat", "contract", "record revenue", "buyback", "surge",
    "approval", "partnership", "raise guidance", "outperform", "target raised"
]


# =========================================================
# 3. 영문 -> 한글 자동 번역 함수 (속도 제한 방지 + 이중 번역기)
# =========================================================
def translate_en_to_ko(text: str) -> str:
    encoded = urllib.parse.quote(text)

    # 1차: 구글 무료 번역 (최대 2회 시도)
    for attempt in range(2):
        try:
            url = (
                f"https://translate.googleapis.com/translate_a/single"
                f"?client=gtx&sl=en&tl=ko&dt=t&q={encoded}"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            translated = "".join(part[0] for part in data[0] if part[0]).strip()
            if translated:
                time.sleep(1.0)  # 연속 요청 차단 방지 (1초 대기)
                return translated
        except Exception as e:
            print(f"[구글 번역 재시도 {attempt+1}] {text[:25]}... -> {e}")
            time.sleep(2.0)

    # 2차: MyMemory 무료 번역 (구글 실패 시 자동 백업)
    try:
        backup_url = f"https://api.mymemory.translated.net/get?q={encoded}&langpair=en|ko"
        req = urllib.request.Request(backup_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        translated = data.get("responseData", {}).get("translatedText", "").strip()
        if translated:
            time.sleep(1.0)
            return translated
    except Exception as e:
        print(f"[백업 번역 실패] {text[:25]}... -> {e}")

    return ""


# =========================================================
# 4. 구글 뉴스 RSS 수집 및 분류 함수
# =========================================================
def fetch_google_news(query: str, lang: str = "ko", max_items: int = 12):
    encoded = urllib.parse.quote(query)
    if lang == "ko":
        url = f"https://news.google.com/rss/search?q={encoded}+when:1d&hl=ko&gl=KR&ceid=KR:ko"
    else:
        url = f"https://news.google.com/rss/search?q={encoded}+when:1d&hl=en-US&gl=US&ceid=US:en"

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
    except Exception as e:
        print(f"[에러] {query} 수집 실패: {e}")
        return []

    items = []
    for item in root.findall("./channel/item")[:max_items]:
        title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        pub_date = item.findtext("pubDate", "").strip()
        items.append({"title": title, "link": link, "pub_date": pub_date})
    return items


def classify_article(title: str, lang: str):
    t_lower = title.lower()
    bad_list = BAD_KEYWORDS_KO if lang == "ko" else BAD_KEYWORDS_EN
    good_list = GOOD_KEYWORDS_KO if lang == "ko" else GOOD_KEYWORDS_EN

    matched_bad = [k for k in bad_list if k.lower() in t_lower]
    matched_good = [k for k in good_list if k.lower() in t_lower]

    if matched_bad:
        return "🔴 악재", matched_bad
    if matched_good:
        return "🟢 호재/리포트", matched_good
    return None, []


def format_article_li(a: dict) -> str:
    kws = ", ".join(a["keywords"])
    if a.get("title_ko"):
        return (
            f"<li style='margin-bottom:8px;'>"
            f"<a href='{a['link']}' style='font-weight:bold; text-decoration:none; color:#1a0dab;'>{a['title_ko']}</a> "
            f"<span style='color:#888; font-size:12px;'>[{kws}]</span><br>"
            f"<span style='color:#666; font-size:12px;'>원문: {a['title']}</span>"
            f"</li>"
        )
    else:
        return (
            f"<li style='margin-bottom:6px;'>"
            f"<a href='{a['link']}' style='text-decoration:none; color:#1a0dab;'>{a['title']}</a> "
            f"<span style='color:#888; font-size:12px;'>[{kws}]</span>"
            f"</li>"
        )


def build_email_html(results):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M")

    html = [
        f"<h2>📢 보유 종목 호재·악재·공시 브리핑 ({now_str} KST)</h2>",
        "<p style='color:#555;'>최근 24시간 내 감지된 주요 기사 및 리포트입니다. (해외 기사는 한글 자동 번역 포함)</p><hr>"
    ]

    for stock_name, bad_items, good_items in results:
        html.append(f"<h3>📌 {stock_name}</h3>")
        if bad_items:
            html.append("<h4 style='color:#d93025; margin-bottom:4px;'>🔴 악재 주의</h4><ul>")
            for a in bad_items:
                html.append(format_article_li(a))
            html.append("</ul>")
        if good_items:
            html.append("<h4 style='color:#188038; margin-bottom:4px;'>🟢 호재 / 리포트 / 공시</h4><ul>")
            for a in good_items:
                html.append(format_article_li(a))
            html.append("</ul>")
        html.append("<hr>")

    return "\n".join(html)


def send_naver_mail(subject: str, html_body: str):
    naver_user = os.environ.get("NAVER_USER")
    naver_password = os.environ.get("NAVER_PASS")
    to_email = os.environ.get("TO_EMAIL", naver_user)

    if not naver_user or not naver_password:
        raise ValueError("GitHub Secrets에 NAVER_USER, NAVER_PASS가 설정되지 않았습니다.")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = naver_user
    msg["To"] = to_email
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.naver.com", 465) as server:
        server.login(naver_user, naver_password)
        server.sendmail(naver_user, [to_email], msg.as_string())
    print("✅ 네이버 메일 발송 완료!")


def main():
    results = []
    total_bad = 0
    total_good = 0

    for stock in WATCHLIST:
        name = stock["name"]
        lang = stock["lang"]
        articles = fetch_google_news(name, lang=lang, max_items=12)

        bad_items, good_items = [], []
        seen_titles = set()
        for a in articles:
            if a["title"] in seen_titles:
                continue
            seen_titles.add(a["title"])
            label, kws = classify_article(a["title"], lang)
            if label:
                entry = {**a, "keywords": kws}
                if lang == "en":
                    entry["title_ko"] = translate_en_to_ko(a["title"])
                if label == "🔴 악재":
                    bad_items.append(entry)
                elif label == "🟢 호재/리포트":
                    good_items.append(entry)

        if bad_items or good_items:
            results.append((name, bad_items, good_items))
            total_bad += len(bad_items)
            total_good += len(good_items)

    if not results:
        print("오늘 감지된 호재/악재 기사가 없습니다. 메일을 보내지 않습니다.")
        return

    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%m/%d")
    subject = f"[주식알림 {today}] 악재 {total_bad}건 / 호재·리포트 {total_good}건 감지"
    html_body = build_email_html(results)
    send_naver_mail(subject, html_body)


if __name__ == "__main__":
    main()
