import os
import json
import time
import smtplib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

# =========================================================
# 1. 글로벌 매크로 기준 지표 (5대 변화 전체에 영향을 주는 유동성·비용)
# =========================================================
MACRO_INDICATORS = [
    {"symbol": "^TNX", "name": "미국 10년물 국채금리", "unit": "%"},
    {"symbol": "DX-Y.NYB", "name": "달러 인덱스 (DXY)", "unit": ""},
    {"symbol": "CL=F", "name": "WTI 원유 선물", "unit": "$"},
    {"symbol": "GC=F", "name": "국제 금 선물", "unit": "$"},
]

# =========================================================
# 2. 최상위 대분류: 전 세계 5대 메가트렌드 (세부 통찰 + 대표 ETF + 뉴스 쿼리)
# =========================================================
MEGA_TRENDS = [
    {
        "category": "1. 기술의 변화",
        "subtitle": "AI·산업 패러다임 전환 — 도구의 진화와 지능의 외주화",
        "insight": (
            "과거의 기계가 인간의 '근육'을 대체했다면, 지금의 AI는 인간의 '대뇌 피질'을 외주화합니다. "
            "단순 효율 개선이 아니라 승자와 퇴장 기업을 가르는 자연선택의 도구입니다. "
            "소프트웨어 자체를 넘어 데이터센터 네트워크, 컴퓨팅 인프라, AI 시대의 문지기(사이버보안)에 자본이 집중됩니다."
        ),
        "checkpoint": "빅테크의 AI CapEx(설비투자)가 계속 확대되는가? AI 악용 공격 증가로 보안 예산이 구조적으로 늘고 있는가?",
        "etfs": [
            {"symbol": "SMH", "name": "반도체/AI 인프라 (SMH)"},
            {"symbol": "BUG", "name": "사이버보안 (BUG)"},
        ],
        "queries": [
            {"q": "AI infrastructure data center chip capex", "lang": "en"},
            {"q": "cybersecurity breach zero trust enterprise", "lang": "en"},
        ],
    },
    {
        "category": "2. 문화의 변화",
        "subtitle": "소비 습관·욕망·트렌드 이동 — 생존에서 의미와 건강 수명으로",
        "insight": (
            "인간은 의식주가 해결되면 곧바로 '소속감, 정체성, 위안, 그리고 노화 지연'을 소비합니다. "
            "대중적 유행은 초개인화된 마이크로 부족으로 쪼개지고 있으며, 지갑은 필수재가 아니라 "
            "'불안을 해소하고(보안·보험) 내 몸과 마음의 시간을 되돌리는(웰니스·바이오)' 결핍 영역으로 흐릅니다."
        ),
        "checkpoint": "소비자들이 경기 둔화 속에서도 지출을 줄이지 않는 영역(비만·항노화·경험 소비·프리미엄 헬스케어)이 어디인가?",
        "etfs": [
            {"symbol": "XLY", "name": "글로벌 임의소비재 (XLY)"},
            {"symbol": "IBB", "name": "바이오/헬스케어 (IBB)"},
        ],
        "queries": [
            {"q": "consumer spending trend wellness longevity", "lang": "en"},
            {"q": "GLP-1 biotech healthcare consumer demand", "lang": "en"},
        ],
    },
    {
        "category": "3. 환경의 변화",
        "subtitle": "기후·에너지·규제 — 행성의 한계가 부른 강제 비용 전환",
        "insight": (
            "환경 변화는 도덕적 캠페인이 아니라 '열역학적 비용 청구서이자 자본의 강제 재배치'입니다. "
            "이상 기후와 AI 데이터센터의 전력 수요 폭발이 맞물리며 값싼 화석연료 성장 시대가 저물고 있습니다. "
            "안정적인 전력(원전/SMR), 전력망 확충, 에너지 효율 플랜트에 각국 정부와 자본이 필수로 투자할 수밖에 없습니다."
        ),
        "checkpoint": "전력망 병목과 전기요금 상승이 실제 기업의 설비투자(원전·그리드·효율 플랜트)로 이어지고 있는가?",
        "etfs": [
            {"symbol": "XLE", "name": "전통 에너지 (XLE)"},
            {"symbol": "GRID", "name": "전력망/인프라 (GRID)"},
        ],
        "queries": [
            {"q": "power grid nuclear SMR energy transition", "lang": "en"},
            {"q": "climate regulation carbon electricity demand", "lang": "en"},
        ],
    },
    {
        "category": "4. 인구 구조의 변화",
        "subtitle": "고령화·출산율·세대 교체 — 향후 20~30년의 가장 확실한 상수",
        "insight": (
            "기술이나 유행은 예측이 빗나갈 수 있지만, 인구 구조는 이미 태어난 사람들의 숫자이기에 가장 확실한 미래입니다. "
            "역피라미드 사회 진입으로 인한 만성적인 노동력 부족은 'AI·로봇 자동화'를 강제하고, "
            "노년층 급증은 경기와 무관하게 '바이오 신약·의료기기·실버 인프라(리츠)'로 거대한 부를 이동시킵니다."
        ),
        "checkpoint": "노동력 부족이 임금 상승과 자동화 투자로 연결되는가? 고령층 의료·주거 인프라의 가동률과 단가가 상승하는가?",
        "etfs": [
            {"symbol": "XLV", "name": "글로벌 헬스케어 (XLV)"},
            {"symbol": "ROBO", "name": "로보틱스/자동화 (ROBO)"},
        ],
        "queries": [
            {"q": "aging population senior housing healthcare", "lang": "en"},
            {"q": "labor shortage robotics automation demographics", "lang": "en"},
        ],
    },
    {
        "category": "5. 지정학적 변화",
        "subtitle": "세계 패권·공급망 재편·안보 — 효율성의 종말과 지리의 복수",
        "insight": (
            "'가장 싼 곳에서 만든다'는 30년 자유무역 시대가 끝나고, '믿을 수 있는 우리 편(동맹국)에서 만든다'는 "
            "블록화와 안보 중심으로 회귀했습니다. 관세 장벽과 해상 물류 리스크가 상시화되면서 공장, 항만, 국방, "
            "사이버 국경을 다시 짓고 이중으로 구축하는 과정에서 막대한 자본지출(CapEx)이 발생합니다."
        ),
        "checkpoint": "관세·수출통제·해협 리스크가 어느 산업의 비용을 높이고, 반대로 어느 인프라·해운·방산·보안 기업에 수주를 몰아주는가?",
        "etfs": [
            {"symbol": "ITA", "name": "방산/안보 (ITA)"},
            {"symbol": "PAVE", "name": "미국 인프라 (PAVE)"},
        ],
        "queries": [
            {"q": "supply chain reshoring tariff trade war", "lang": "en"},
            {"q": "shipping strait geopolitics defense spending", "lang": "en"},
        ],
    },
]


# =========================================================
# 3. 실시간 지표 수집 (Yahoo Finance 무료 API)
# =========================================================
def fetch_live_price(symbol: str):
    encoded_sym = urllib.parse.quote(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_sym}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        result = data["chart"]["result"][0]
        meta = result["meta"]
        price = meta.get("regularMarketPrice")
        closes = [c for c in result["indicators"]["quote"][0].get("close", []) if c is not None]
        prev_close = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
        if price is not None and prev_close:
            change_pct = ((price - prev_close) / prev_close) * 100
            return round(price, 2), round(change_pct, 2)
    except Exception as e:
        print(f"[지표 수집 실패] {symbol}: {e}")
    return None, None


# =========================================================
# 4. 영문 -> 한글 자동 번역 (속도 제한 방지 + 이중 백업)
# =========================================================
def translate_en_to_ko(text: str) -> str:
    encoded = urllib.parse.quote(text)
    for _ in range(2):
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
                time.sleep(0.8)
                return translated
        except Exception:
            time.sleep(1.5)

    try:
        backup_url = f"https://api.mymemory.translated.net/get?q={encoded}&langpair=en|ko"
        req = urllib.request.Request(backup_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        translated = data.get("responseData", {}).get("translatedText", "").strip()
        if translated:
            time.sleep(0.8)
            return translated
    except Exception:
        pass
    return ""


# =========================================================
# 5. 구글 뉴스 RSS 수집 (최근 24시간)
# =========================================================
def fetch_news(query: str, lang: str = "en", max_items: int = 3):
    encoded = urllib.parse.quote(query)
    url = (
        f"https://news.google.com/rss/search?q={encoded}+when:1d&hl=ko&gl=KR&ceid=KR:ko"
        if lang == "ko"
        else f"https://news.google.com/rss/search?q={encoded}+when:1d&hl=en-US&gl=US&ceid=US:en"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            root = ET.fromstring(resp.read())
    except Exception as e:
        print(f"[뉴스 수집 실패] {query}: {e}")
        return []

    items = []
    for item in root.findall("./channel/item")[:max_items]:
        title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        if title and link:
            items.append({"title": title, "link": link})
    return items


# =========================================================
# 6. 이메일 HTML 리포트 생성 (5대 메가트렌드 최상위 대분류 구조)
# =========================================================
def build_html_report(macro_data, sections):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M")

    html = [
        "<div style='font-family:Arial, sans-serif; line-height:1.6; color:#222; max-width:760px;'>",
        "<h2 style='color:#0b57d0; margin-bottom:4px;'>🌍 탑다운 5대 메가트렌드 심층 일일 보고서</h2>",
        f"<p style='color:#666; font-size:13px; margin-top:0;'>기준 시각: {now_str} KST | 5대 구조적 변화 대분류 → 세부 통찰 → 실시간 자본 흐름 → 최신 글로벌 근거 뉴스</p>",
        "<hr style='border:0; border-top:2px solid #0b57d0;'>",
    ]

    # 상단 공통 매크로 바
    if macro_data:
        html.append("<h3 style='font-size:15px; color:#333; margin:12px 0 6px;'>🌐 글로벌 매크로 환경 (유동성·비용 기준선)</h3>")
        chips = []
        for m in macro_data:
            pct = m["change_pct"]
            color = "#d93025" if pct > 0 else ("#1a73e8" if pct < 0 else "#555")
            sign = "+" if pct > 0 else ""
            val = f"{m['unit']}{m['price']}" if m["unit"] == "$" else f"{m['price']}{m['unit']}"
            chips.append(
                f"<span style='display:inline-block; background:#f4f6f8; border:1px solid #ddd; "
                f"border-radius:6px; padding:5px 10px; margin:3px 6px 3px 0; font-size:12px;'>"
                f"<b>{m['name']}:</b> {val} <span style='color:{color}; font-weight:bold;'>({sign}{pct}%)</span></span>"
            )
        html.append(f"<div style='margin-bottom:14px;'>{''.join(chips)}</div>")

    # 5대 메가트렌드 대분류 카드
    for sec in sections:
        html.append(
            "<div style='border:1px solid #d0d7de; border-radius:8px; padding:16px; margin-bottom:20px; background:#ffffff;'>"
        )
        # 대분류 헤더
        html.append(
            f"<h2 style='color:#0b57d0; margin:0 0 2px; font-size:19px;'>{sec['category']}</h2>"
            f"<p style='color:#444; font-size:13px; font-weight:bold; margin:0 0 12px;'>{sec['subtitle']}</p>"
        )
        # 1) 구조적 통찰
        html.append(
            f"<div style='background:#f4f7fc; border-left:4px solid #0b57d0; padding:10px 12px; font-size:13px; margin-bottom:12px;'>"
            f"<b>🧠 핵심 통찰:</b> {sec['insight']}"
            f"</div>"
        )
        # 2) 실시간 자본 흐름 (대표 ETF)
        if sec["etf_data"]:
            etf_chips = []
            for e in sec["etf_data"]:
                pct = e["change_pct"]
                color = "#d93025" if pct > 0 else ("#1a73e8" if pct < 0 else "#555")
                sign = "+" if pct > 0 else ""
                etf_chips.append(
                    f"<span style='display:inline-block; background:#fff; border:1px solid #ccc; "
                    f"border-radius:4px; padding:4px 8px; margin-right:8px; font-size:12px;'>"
                    f"<b>{e['name']}:</b> ${e['price']} <span style='color:{color}; font-weight:bold;'>({sign}{pct}%)</span></span>"
                )
            html.append(f"<div style='margin-bottom:12px; font-size:13px;'><b>📊 실시간 자본 흐름:</b> {''.join(etf_chips)}</div>")

        # 3) 최신 글로벌 근거 뉴스
        html.append("<div style='font-size:13px; font-weight:bold; margin-bottom:6px;'>📰 오늘의 핵심 동향 (한글 자동 번역)</div>")
        html.append("<ul style='padding-left:18px; margin:0 0 12px;'>")
        for a in sec["articles"]:
            if a.get("title_ko"):
                html.append(
                    f"<li style='margin-bottom:8px; font-size:13px;'>"
                    f"<a href='{a['link']}' style='font-weight:bold; color:#1a0dab; text-decoration:none;'>{a['title_ko']}</a><br>"
                    f"<span style='color:#666; font-size:11px;'>원문: {a['title']}</span></li>"
                )
            else:
                html.append(
                    f"<li style='margin-bottom:6px; font-size:13px;'>"
                    f"<a href='{a['link']}' style='color:#1a0dab; text-decoration:none;'>{a['title']}</a></li>"
                )
        html.append("</ul>")

        # 4) 탑다운 투자자 체크포인트
        html.append(
            f"<div style='background:#fff8e1; border-left:4px solid #f9ab00; padding:8px 12px; font-size:12px; color:#333;'>"
            f"<b>🎯 탑다운 체크포인트:</b> {sec['checkpoint']}"
            f"</div>"
        )
        html.append("</div>")

    html.append(
        "<p style='color:#777; font-size:11px;'>※ 본 보고서는 5대 메가트렌
