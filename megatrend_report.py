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
# 1. 글로벌 매크로 기준 지표
# =========================================================
MACRO_INDICATORS = [
    {"symbol": "^TNX", "name": "미국 10년물 국채금리", "unit": "%"},
    {"symbol": "DX-Y.NYB", "name": "달러 인덱스 (DXY)", "unit": ""},
    {"symbol": "CL=F", "name": "WTI 원유 선물", "unit": "$"},
    {"symbol": "GC=F", "name": "국제 금 선물", "unit": "$"},
]

# 신뢰도 높은 글로벌 매체 우선 정렬용 키워드
TRUSTED_SOURCES = [
    "reuters", "bloomberg", "wall street journal", "wsj", "financial times",
    "cnbc", "barron's", "economist", "associated press", "ap news", "bbc", "nikkei"
]

# =========================================================
# 2. 최상위 대분류: 전 세계 5대 메가트렌드
# =========================================================
MEGA_TRENDS = [
    {
        "category": "1. 기술의 변화",
        "subtitle": "AI·산업 패러다임 전환 — 도구의 진화와 지능의 외주화",
        "etfs": [
            {"symbol": "SMH", "name": "반도체/AI 인프라 (SMH)"},
            {"symbol": "BUG", "name": "사이버보안 (BUG)"},
        ],
        "queries": [
            "AI infrastructure data center chip capex",
            "cybersecurity breach zero trust enterprise",
        ],
    },
    {
        "category": "2. 문화의 변화",
        "subtitle": "소비 습관·욕망·트렌드 이동 — 생존에서 의미와 건강 수명으로",
        "etfs": [
            {"symbol": "XLY", "name": "글로벌 임의소비재 (XLY)"},
            {"symbol": "IBB", "name": "바이오/헬스케어 (IBB)"},
        ],
        "queries": [
            "consumer spending trend wellness longevity",
            "GLP-1 biotech healthcare consumer demand",
        ],
    },
    {
        "category": "3. 환경의 변화",
        "subtitle": "기후·에너지·규제 — 행성의 한계가 부른 강제 비용 전환",
        "etfs": [
            {"symbol": "XLE", "name": "전통 에너지 (XLE)"},
            {"symbol": "GRID", "name": "전력망/인프라 (GRID)"},
        ],
        "queries": [
            "power grid nuclear SMR energy transition",
            "climate regulation carbon electricity demand",
        ],
    },
    {
        "category": "4. 인구 구조의 변화",
        "subtitle": "고령화·출산율·세대 교체 — 향후 20~30년의 가장 확실한 상수",
        "etfs": [
            {"symbol": "XLV", "name": "글로벌 헬스케어 (XLV)"},
            {"symbol": "ROBO", "name": "로보틱스/자동화 (ROBO)"},
        ],
        "queries": [
            "aging population senior housing healthcare",
            "labor shortage robotics automation demographics",
        ],
    },
    {
        "category": "5. 지정학적 변화",
        "subtitle": "세계 패권·공급망 재편·안보 — 효율성의 종말과 지리의 복수",
        "etfs": [
            {"symbol": "ITA", "name": "방산/안보 (ITA)"},
            {"symbol": "PAVE", "name": "미국 인프라 (PAVE)"},
        ],
        "queries": [
            "supply chain reshoring tariff trade war",
            "shipping strait geopolitics defense spending",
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
# 4. 구글 뉴스 RSS 수집 (신뢰 매체 우선 정렬)
# =========================================================
def fetch_news(query: str, max_items: int = 5):
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}+when:1d&hl=en-US&gl=US&ceid=US:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            root = ET.fromstring(resp.read())
    except Exception as e:
        print(f"[뉴스 수집 실패] {query}: {e}")
        return []

    items = []
    for item in root.findall("./channel/item")[:10]:
        title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        if title and link:
            is_trusted = any(src in title.lower() for src in TRUSTED_SOURCES)
            items.append({"title": title, "link": link, "trusted": is_trusted})

    # 신뢰 매체 기사를 앞으로 우선 정렬
    items.sort(key=lambda x: not x["trusted"])
    return items[:max_items]


# =========================================================
# 5. Gemini AI 탑다운 심층 분석 엔진
# =========================================================
def generate_ai_analysis(macro_data, sections_raw):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("[알림] GEMINI_API_KEY가 없어 AI 심층 분석을 건너뜁니다.")
        return None

    # AI에게 전달할 오늘의 실시간 시장 데이터 + 뉴스 요약
    prompt_data = {
        "macro": macro_data,
        "megatrends": [
            {
                "category": s["category"],
                "etfs": s["etf_data"],
                "headlines": [a["title"] for a in s["articles"]],
            }
            for s in sections_raw
        ],
    }

    prompt = f"""
당신은 지구학자, 과학자, 인류학자, 그리고 글로벌 헤지펀드 수석 탑다운 전략가의 통찰을 겸비한 최고 수준의 분석가입니다.
아래는 오늘 수집된 실시간 글로벌 매크로 지표와 전 세계 5대 메가트렌드별 대표 ETF 등락, 그리고 최근 24시간 글로벌 뉴스 헤드라인입니다.

[오늘의 실시간 데이터]
{json.dumps(prompt_data, ensure_ascii=False, indent=2)}

위 데이터를 바탕으로 **탑다운 주식 투자자**를 위한 깊이 있고 객관적인 일일 심층 보고서를 작성해 주세요.
반드시 아래 JSON 형식으로만 응답하세요 (마크다운 ```json 코드블록 없이 순수 JSON만 출력):

{{
  "executive_summary": "오늘 글로벌 자본의 큰 흐름과 5대 변화의 상호작용을 꿰뚫는 핵심 요약 (3~4문장)",
  "trends": [
    {{
      "category": "1. 기술의 변화",
      "daily_insight": "오늘 뉴스와 ETF 등락이 의미하는 구조적 신호 (2~3문장, 고정된 일반론 금지, 오늘 데이터 기반 해석)",
      "value_chain": "오늘의 흐름에서 주목할 세부 밸류체인/산업군 (예: AI 데이터센터 전력망, 제로트러스트 보안 등 구체적 영역)",
      "risk_check": "투자자가 주의해야 할 반대 시나리오나 리스크 요인 (1~2문장)"
    }}
  ]
}}
- trends 배열에는 반드시 5대 메가트렌드('1. 기술의 변화', '2. 문화의 변화', '3. 환경의 변화', '4. 인구 구조의 변화', '5. 지정학적 변화')가 모두 포함되어야 합니다.
- 특정 개별 종목 매수/매도 추천은 하지 말고, 객관적 산업·자본·리스크 분석에 집중하세요.
- 모든 문장은 한국어로 자연스럽고 날카롭게 작성하세요.
"""

    url = f"[https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=](https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key=){api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        text = result["candidates"][0]["content"]["parts"][0]["text"].strip()
        return json.loads(text)
    except Exception as e:
        print(f"[Gemini API 분석 실패] {e}")
        return None


# =========================================================
# 6. 이메일 HTML 리포트 생성
# =========================================================
def build_html_report(macro_data, sections, ai_result):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M")

    # AI 분석 결과를 category별 딕셔너리로 매핑
    ai_map = {}
    if ai_result and "trends" in ai_result:
        for t in ai_result["trends"]:
            ai_map[t.get("category", "")] = t

    html = [
        "<div style='font-family:Arial, sans-serif; line-height:1.65; color:#222; max-width:760px;'>",
        "<h2 style='color:#0b57d0; margin-bottom:4px;'>🌍 [AI 수석 전략가] 탑다운 5대 메가트렌드 심층 보고서</h2>",
        f"<p style='color:#666; font-size:13px; margin-top:0;'>기준 시각: {now_str} KST | 실시간 지표 + 글로벌 신뢰 매체 뉴스 + Gemini 심층 해석</p>",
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

    # AI 총평 (Executive Summary)
    if ai_result and ai_result.get("executive_summary"):
        html.append(
            "<div style='background:#eef4ff; border:1px solid #bdd3f8; border-radius:8px; padding:14px 16px; margin-bottom:20px;'>"
            "<h3 style='margin:0 0 6px; color:#0b57d0; font-size:15px;'>🧠 오늘의 글로벌 총평 (Executive Summary)</h3>"
            f"<p style='margin:0; font-size:13.5px; color:#1f2937;'>{ai_result['executive_summary']}</p>"
            "</div>"
        )

    # 5대 메가트렌드 대분류 카드
    for sec in sections:
        ai_item = ai_map.get(sec["category"], {})
        html.append(
            "<div style='border:1px solid #d0d7de; border-radius:8px; padding:16px; margin-bottom:20px; background:#ffffff;'>"
            f"<h2 style='color:#0b57d0; margin:0 0 2px; font-size:19px;'>{sec['category']}</h2>"
            f"<p style='color:#555; font-size:12.5px; font-weight:bold; margin:0 0 12px;'>{sec['subtitle']}</p>"
        )

        # 실시간 자본 흐름 (대표 ETF)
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

        # Gemini AI 심층 해석 블록
        if ai_item:
            html.append(
                "<div style='background:#f4f7fc; border-left:4px solid #0b57d0; padding:10px 12px; font-size:13px; margin-bottom:10px;'>"
                f"<b>💡 오늘의 핵심 해석:</b> {ai_item.get('daily_insight', '')}"
                "</div>"
                "<div style='background:#ecfdf5; border-left:4px solid #10b981; padding:8px 12px; font-size:12.5px; margin-bottom:10px;'>"
                f"<b>🔎 주목할 밸류체인:</b> {ai_item.get('value_chain', '')}"
                "</div>"
                "<div style='background:#fef2f2; border-left:4px solid #ef4444; padding:8px 12px; font-size:12.5px; margin-bottom:12px;'>"
                f"<b>⚠️ 리스크 체크:</b> {ai_item.get('risk_check', '')}"
                "</div>"
            )

        # 근거 글로벌 뉴스 원문 링크
        html.append("<div style='font-size:12.5px; font-weight:bold; margin-bottom:6px;'>📰 분석 근거 글로벌 뉴스 (원문 링크)</div>")
        html.append("<ul style='padding-left:18px; margin:0;'>")
        for a in sec["articles"]:
            badge = "<span style='color:#0b57d0; font-size:11px; font-weight:bold;'>[주요매체]</span> " if a.get("trusted") else ""
            html.append(
                f"<li style='margin-bottom:5px; font-size:12px;'>{badge}"
                f"<a href='{a['link']}' style='color:#1a0dab; text-decoration:none;'>{a['title']}</a></li>"
            )
        html.append("</ul></div>")

    html.append(
        "<p style='color:#777; font-size:11px;'>※ 본 보고서는 투자 자문이 아닌 객관적 정보 분석 및 리서치 보조 자료입니다.</p></div>"
    )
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
    print("✅ AI 심층 5대 메가트렌드 보고서 발송 완료!")


def main():
    macro_data = []
    for m in MACRO_INDICATORS:
        price, change_pct = fetch_live_price(m["symbol"])
        if price is not None:
            macro_data.append({**m, "price": price, "change_pct": change_pct})

    sections = []
    for trend in MEGA_TRENDS:
        etf_data = []
        for etf in trend["etfs"]:
            price, change_pct = fetch_live_price(etf["symbol"])
            if price is not None:
                etf_data.append({**etf, "price": price, "change_pct": change_pct})

        articles = []
        seen = set()
        for q in trend["queries"]:
            for item in fetch_news(q, max_items=3):
                if item["title"] in seen:
                    continue
                seen.add(item["title"])
                articles.append(item)

        sections.append({
            "category": trend["category"],
            "subtitle": trend["subtitle"],
            "etf_data": etf_data,
            "articles": articles[:4],
        })

    # Gemini AI 심층 분석 생성
    ai_result = generate_ai_analysis(macro_data, sections)

    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%m/%d")
    subject = f"[AI 탑다운 리포트 {today}] 지구촌 5대 메가트렌드 심층 분석"
    html_body = build_html_report(macro_data, sections, ai_result)
    send_naver_mail(subject, html_body)


if __name__ == "__main__":
    main()
