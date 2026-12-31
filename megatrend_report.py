import json
import os
import re
import smtplib
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

MACRO_INDICATORS = [
    {"symbol": "^TNX", "name": "미국 10년물 국채금리", "unit": "%"},
    {"symbol": "DX-Y.NYB", "name": "달러 인덱스 (DXY)", "unit": ""},
    {"symbol": "CL=F", "name": "WTI 원유 선물", "unit": "$"},
    {"symbol": "GC=F", "name": "국제 금 선물", "unit": "$"},
]

TRUSTED_SOURCES = [
    "reuters", "bloomberg", "wall street journal", "wsj", "financial times",
    "cnbc", "barron's", "economist", "associated press", "ap news", "bbc", "nikkei",
]

MEGA_TRENDS = [
    {
        "category": "1. 기술의 변화",
        "subtitle": "AI·산업 패러다임 전환 — 승자와 퇴장 기업을 가르는 핵심 동력",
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
        "subtitle": "기후·에너지·규제 — 비용과 투자 우선순위를 바꾸는 요인",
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
        "subtitle": "고령화·출산율·세대 교체 — 장기 소비 지형과 노동력",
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
        "subtitle": "세계 패권 이동·공급망 재편·정책·무역 환경 변화",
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

NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def sanitize_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    md_match = re.match(r"^\[([^\]]+)\]\([^)]+\)$", cleaned)
    if md_match:
        cleaned = md_match.group(1).strip()
    cleaned = cleaned.strip("[]\"'` \r\n\t")
    if not cleaned.startswith(("https://", "http://")):
        raise ValueError(f"잘못된 URL 형식입니다: {cleaned[:40]}")
    return cleaned


def clear_proxy_env():
    for key in [
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "ftp_proxy",
    ]:
        os.environ.pop(key, None)


def clean_api_key() -> str:
    raw = os.environ.get("GEMINI_API_KEY", "")
    raw = raw.strip().strip("[]\"'` \r\n\t")
    if "key=" in raw:
        raw = raw.split("key=", 1)[-1]
    match = re.search(r"(AIza[0-9A-Za-z\-_]{20,})", raw)
    if match:
        return match.group(1)
    if not raw or raw.startswith("http"):
        raise ValueError("GEMINI_API_KEY 형식이 올바르지 않습니다. Secrets에 순수 키 값만 넣어주세요.")
    return raw


def fetch_live_price(symbol: str):
    encoded_sym = urllib.parse.quote(symbol)
    url = sanitize_url(
        "https" + "://query1.finance.yahoo.com/v8/finance/chart/"
        f"{encoded_sym}?range=5d&interval=1d"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with NO_PROXY_OPENER.open(req, timeout=10) as resp:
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


def fetch_news(query: str, max_items: int = 4):
    encoded = urllib.parse.quote(query)
    url = sanitize_url(
        "https" + "://news.google.com/rss/search?q="
        f"{encoded}+when:1d&hl=en-US&gl=US&ceid=US:en"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with NO_PROXY_OPENER.open(req, timeout=15) as resp:
            root = ET.fromstring(resp.read())
    except Exception as e:
        print(f"[뉴스 수집 실패] {query}: {e}")
        return []
    finally:
        time.sleep(0.8)

    items = []
    for item in root.findall("./channel/item")[:8]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        if title and link:
            is_trusted = any(src in title.lower() for src in TRUSTED_SOURCES)
            items.append({"title": title, "link": link, "trusted": is_trusted})

    items.sort(key=lambda x: not x["trusted"])
    return items[:max_items]


def extract_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return json.loads(cleaned)


def generate_deep_report(macro_data, sections_raw):
    api_key = clean_api_key()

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
당신은 지구학자, 과학자, 인류학자, 그리고 글로벌 헤지펀드 수석 탑다운 전략가의 통찰을 겸비한 분석가입니다.
아래는 오늘 수집된 실시간 매크로 지표, 5대 메가트렌드별 대표 ETF 등락, 그리고 최근 뉴스 헤드라인입니다(일부 RSS가 429로 비어 있을 수 있으니 지표와 구조적 맥락을 함께 종합하세요).

[데이터]
{json.dumps(prompt_data, ensure_ascii=False, indent=2)}

단순 링크 요약이나 짜깁기가 아니라, 탑다운 주식 투자자가 읽고 의사결정에 활용할 수 있는 완성된 일일 심층 전략 보고서를 작성하세요.
반드시 순수 JSON으로만 응답하세요:
{{
  "title": "오늘의 시장 본질을 관통하는 보고서 부제",
  "executive_summary": "5대 변화가 어떻게 맞물려 돌아가는지 꿰뚫는 총평 (4~5문장)",
  "trends": [
    {{
      "category": "1. 기술의 변화",
      "core_diagnosis": "핵심 진단 (2~3문장)",
      "capital_flow": "자본의 흐름과 병목 분석 (2~3문장)",
      "value_chain": "주목할 세부 밸류체인·산업군",
      "risk_check": "반대 변수 및 핵심 리스크 (1~2문장)"
    }}
  ],
  "intersections": "5대 변화 중 오늘 특히 강하게 겹치는 교차점 2~3가지",
  "overall_risks": "포트폴리오 관점에서 경계해야 할 거시적 리스크 2~3가지"
}}
- trends에는 1. 기술의 변화, 2. 문화의 변화, 3. 환경의 변화, 4. 인구 구조의 변화, 5. 지정학적 변화를 모두 포함하세요.
- 개별 종목 매수/매도 단정 추천은 피하고 한국어로 작성하세요.
"""

    url = sanitize_url(
        "https" + "://[generativelanguage.googleapis.com/v1beta/models/](https://generativelanguage.googleapis.com/v1beta/models/)"
        "gemini-2.5-flash:generateContent"
    )
    print(f"[Gemini 요청] url={url} key_prefix={api_key[:6]}...")
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.45,
            "responseMimeType": "application/json",
        },
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    with NO_PROXY_OPENER.open(req, timeout=90) as resp:
        result = json.loads(resp.read().decode("utf-8"))
    text = result["candidates"][0]["content"]["parts"][0]["text"]
    return extract_json(text)


def build_html_report(macro_data, sections, report):
    kst = timezone(timedelta(hours=9))
    now_str = datetime.now(kst).strftime("%Y-%m-%d %H:%M")
    ai_map = {t.get("category", ""): t for t in report.get("trends", [])}

    html = [
        "<div style='font-family:Apple SD Gothic Neo, Malgun Gothic, Arial, sans-serif; line-height:1.7; color:#1f2937; max-width:780px; margin:0 auto;'>",
        "<div style='border-bottom:3px solid #0b57d0; padding-bottom:12px; margin-bottom:18px;'>",
        "<p style='color:#0b57d0; font-size:12px; font-weight:bold; margin:0;'>TOP-DOWN STRATEGIC REPORT</p>",
        "<h1 style='color:#111827; font-size:22px; margin:4px 0 6px;'>🌍 지구촌 5대 구조적 변화 심층 보고서</h1>",
        f"<p style='color:#4b5563; font-size:14px; font-weight:bold; margin:0 0 4px;'>{report.get('title', '')}</p>",
        f"<p style='color:#6b7280; font-size:12px; margin:0;'>발행 시각: {now_str} KST</p>",
        "</div>",
    ]

    if macro_data:
        chips = []
        for m in macro_data:
            pct = m["change_pct"]
            color = "#d93025" if pct > 0 else ("#1a73e8" if pct < 0 else "#555")
            sign = "+" if pct > 0 else ""
            val = f"{m['unit']}{m['price']}" if m["unit"] == "$" else f"{m['price']}{m['unit']}"
            chips.append(
                f"<span style='display:inline-block; background:#f8fafc; border:1px solid #cbd5e1; "
                f"border-radius:6px; padding:4px 10px; margin:2px 6px 2px 0; font-size:12px;'>"
                f"<b>{m['name']}:</b> {val} <span style='color:{color}; font-weight:bold;'>({sign}{pct}%)</span></span>"
            )
        html.append(f"<div style='margin-bottom:18px;'>{''.join(chips)}</div>")

    html.append(
        "<div style='background:#eef4ff; border-left:5px solid #0b57d0; border-radius:4px; padding:14px 18px; margin-bottom:24px;'>"
        "<h2 style='margin:0 0 6px; color:#0b57d0; font-size:15px;'>Executive Summary (오늘의 거시적 총평)</h2>"
        f"<p style='margin:0; font-size:14px; color:#1e293b;'>{report.get('executive_summary', '')}</p>"
        "</div>"
    )

    for sec in sections:
        ai_item = ai_map.get(sec["category"], {})
        html.append(
            "<div style='border:1px solid #e2e8f0; border-radius:8px; padding:18px; margin-bottom:18px; background:#ffffff;'>"
            f"<h2 style='color:#0b57d0; margin:0 0 2px; font-size:18px;'>{sec['category']}</h2>"
            f"<p style='color:#64748b; font-size:12.5px; margin:0 0 10px;'>{sec['subtitle']}</p>"
        )

        if sec["etf_data"]:
            etf_chips = []
            for e in sec["etf_data"]:
                pct = e["change_pct"]
                color = "#d93025" if pct > 0 else ("#1a73e8" if pct < 0 else "#555")
                sign = "+" if pct > 0 else ""
                etf_chips.append(
                    f"<span style='display:inline-block; background:#f8fafc; border:1px solid #e2e8f0; "
                    f"border-radius:4px; padding:3px 8px; margin-right:8px; font-size:12px;'>"
                    f"<b>{e['name']}:</b> ${e['price']} <span style='color:{color}; font-weight:bold;'>({sign}{pct}%)</span></span>"
                )
            html.append(f"<div style='margin-bottom:12px;'>{''.join(etf_chips)}</div>")

        html.append(
            f"<p style='margin:6px 0; font-size:13.5px;'><b>▪ 핵심 진단:</b> {ai_item.get('core_diagnosis', '')}</p>"
            f"<p style='margin:6px 0; font-size:13.5px;'><b>▪ 자본의 흐름과 병목:</b> {ai_item.get('capital_flow', '')}</p>"
            f"<p style='margin:6px 0; font-size:13.5px; color:#065f46; background:#ecfdf5; padding:8px 10px; border-radius:4px;'>"
            f"<b>▪ 주목할 밸류체인:</b> {ai_item.get('value_chain', '')}</p>"
            f"<p style='margin:6px 0 0; font-size:13px; color:#991b1b; background:#fef2f2; padding:8px 10px; border-radius:4px;'>"
            f"<b>▪ 리스크 체크:</b> {ai_item.get('risk_check', '')}</p>"
            "</div>"
        )

    html.append(
        "<div style='background:#f8fafc; border:1px solid #cbd5e1; border-radius:8px; padding:16px 18px; margin-top:20px;'>"
        "<h2 style='margin:0 0 8px; color:#0f172a; font-size:16px;'>종합 결론: 5대 변화의 교차점 및 경계 리스크</h2>"
        f"<p style='margin:0 0 8px; font-size:13.5px;'><b>🎯 핵심 교차점:</b> {report.get('intersections', '')}</p>"
        f"<p style='margin:0; font-size:13.5px;'><b>⚠️ 거시적 경계 리스크:</b> {report.get('overall_risks', '')}</p>"
        "</div>"
    )

    html.append(
        "<p style='color:#94a3b8; font-size:11px; margin-top:16px;'>※ 본 보고서는 투자 자문이 아닌 객관적 거시·구조 분석 보조 자료입니다.</p></div>"
    )
    return "\n".join(html)


def send_naver_mail(subject: str, html_body: str):
    naver_user = os.environ.get("NAVER_USER")
    naver_password = os.environ.get("NAVER_PASS")
    to_email = os.environ.get("TO_EMAIL") or naver_user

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
    print("✅ 완성형 AI 심층 전략 보고서 발송 완료!")


def main():
    clear_proxy_env()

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

    report = generate_deep_report(macro_data, sections)

    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%m/%d")
    subject = f"[탑다운 심층 보고서 {today}] {report.get('title', '5대 메가트렌드 전략 분석')}"
    html_body = build_html_report(macro_data, sections, report)
    send_naver_mail(subject, html_body)


if __name__ == "__main__":
    main()
