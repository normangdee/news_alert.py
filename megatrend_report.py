import json
import os
import smtplib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from google import genai

REGIME_SYMBOLS = [
    ("^TNX", "미국 10년물 국채금리", "%"),
    ("DX-Y.NYB", "달러 인덱스 (DXY)", ""),
    ("CL=F", "WTI 원유 선물", "$"),
    ("GC=F", "국제 금 선물", "$"),
]

# 대표 지수/프록시는 '참고용 온도계'로만 쓰고, 핵심은 병목·수요·정책 쿼리
PILLARS = [
    (
        "기술 (Compute & Autonomy)",
        ["SMH", "IGV"],
        [
            "AI datacenter capex power optical interconnect",
            "semiconductor equipment lithography packaging shortage",
            "enterprise agentic AI software ROI budget",
        ],
    ),
    (
        "환경 (Energy & Grid Bottlenecks)",
        ["XLE", "URA"],
        [
            "grid transformer nuclear SMR utility capex",
            "copper uranium critical minerals supply deficit",
            "industrial electrification permitting policy",
        ],
    ),
    (
        "지정학 (Resilience & Sovereignty)",
        ["ITA", "REMX"],
        [
            "defense procurement munitions drones export controls",
            "friend-shoring supply chain tariffs industrial policy",
            "sovereign cloud subsea cable cybersecurity",
        ],
    ),
    (
        "인구 (Longevity & Labor Substitution)",
        ["XLV", "BOTZ"],
        [
            "aging demographics labor shortage robotics adoption",
            "biopharma GLP-1 cardiometabolic clinical demand",
            "healthcare automation hospital cost pressure",
        ],
    ),
    (
        "문화 (Attention & Real Experiences)",
        ["XLY", "CPIT"],
        [
            "creator economy AI media monetization shifts",
            "experiential travel sports IP pricing power",
            "consumer bifurcation value vs premium",
        ],
    ),
]


def fetch_price(symbol: str):
    q = urllib.parse.quote(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        meta = data["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice")
        closes = [
            c
            for c in data["chart"]["result"][0]["indicators"]["quote"][0].get("close", [])
            if c is not None
        ]
        prev = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
        if price is not None and prev:
            return round(price, 2), round(((price - prev) / prev) * 100, 2)
    except Exception as e:
        print(f"[지표 실패] {symbol}: {e}")
    return None, None


def fetch_headlines(query: str, limit: int = 3):
    q = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={q}+when:2d&hl=en-US&gl=US&ceid=US:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            root = ET.fromstring(r.read())
        return [
            (el.text or "").strip()
            for el in root.findall("./channel/item/title")[:limit]
            if el.text
        ]
    except Exception as e:
        print(f"[뉴스 실패] {query}: {e}")
        return []


def load_previous_snapshot(path: str = ".cache/prev_thesis.json") -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_snapshot(data: dict, path: str = ".cache/prev_thesis.json"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def generate_report_json(payload: dict) -> dict:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY가 비어 있습니다.")

    client = genai.Client(api_key=api_key)
    schema_hint = {
        "headline_thesis": "",
        "regime_assessment": {"stance": "", "winners": [], "headwinds": []},
        "demand_inflections": [
            {
                "pillar": "",
                "surge_demand": "",
                "next_bottleneck": "",
                "horizon_1_3m": "",
                "horizon_6_18m": "",
                "divergence_signal": "조기축적|동행|과열경계",
                "invalidation_trigger": "",
            }
        ],
        "top_intersections": [
            {
                "pair": "",
                "conviction_1_to_10": 0,
                "why_capital_moves": "",
                "catalyst": "",
                "kill_switch": "",
            }
        ],
        "delta_vs_yesterday": {"new_signals": [], "fading_signals": []},
        "contrarian_bear_case": "",
    }

    prompt = (
        "당신은 개별 종목 추천을 배제하고 전 지구적 구조 변화, 실물 병목, 자본지출(CapEx) 사이클, "
        "수요 급증 변곡점을 포착하는 최상위 매크로·테마 전략가입니다.\n"
        "제공된 레짐 지표, 프록시 온도계, 헤드라인, 전일 스냅샷을 바탕으로 과장된 수사 없이 "
        "근거 중심의 한국어 JSON 보고서를 작성하세요. "
        "단정적 매수/매도 지시는 피하고, 병목 전이·교차점·괴리·무효화 조건을 명확히 적으세요.\n"
        f"스키마: {json.dumps(schema_hint, ensure_ascii=False)}\n"
        f"입력 데이터: {json.dumps(payload, ensure_ascii=False)}"
    )

    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={"response_mime_type": "application/json", "temperature": 0.35},
    )
    return json.loads(resp.text)


def send_mail(subject: str, html_body: str):
    user = (os.environ.get("NAVER_USER") or "").strip()
    pw = (os.environ.get("NAVER_PASS") or "").strip()
    to_addr = (os.environ.get("TO_EMAIL") or user).strip()
    if not user or not pw:
        raise ValueError("NAVER_USER 또는 NAVER_PASS가 없습니다.")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.naver.com", 465) as server:
        server.login(user, pw)
        server.sendmail(user, [to_addr], msg.as_string())


def main():
    regime = []
    for sym, name, unit in REGIME_SYMBOLS:
        p, chg = fetch_price(sym)
        if p is not None:
            regime.append({"name": name, "unit": unit, "price": p, "change_pct": chg})

    pillars_data = []
    for pillar, proxies, queries in PILLARS:
        proxy_rows = []
        for s in proxies:
            p, chg = fetch_price(s)
            if p is not None:
                proxy_rows.append({"symbol": s, "price": p, "change_pct": chg})
        headlines = []
        for q in queries:
            headlines.extend(fetch_headlines(q, limit=2))
        pillars_data.append(
            {
                "pillar": pillar,
                "proxies": proxy_rows,
                "headlines": list(dict.fromkeys(headlines))[:6],
            }
        )

    prev_snapshot = load_previous_snapshot()
    report = generate_report_json(
        {
            "regime": regime,
            "pillars": pillars_data,
            "previous_snapshot": prev_snapshot,
        }
    )

    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%Y-%m-%d")
    subject = f"[글로벌 자본·수요 레이더 {today}] {report.get('headline_thesis', '메가트렌드 브리프')[:60]}"

    reg = report.get("regime_assessment", {})
    inflection_html = []
    for item in report.get("demand_inflections", []):
        inflection_html.append(
            f"<div style='margin-bottom:14px;padding:10px;border-left:3px solid #2b6cb0;'>"
            f"<b>{item.get('pillar','')}</b> "
            f"<span>[{item.get('divergence_signal','')}]</span><br>"
            f"<b>급증 수요:</b> {item.get('surge_demand','')}<br>"
            f"<b>다음 병목:</b> {item.get('next_bottleneck','')}<br>"
            f"<b>1~3개월:</b> {item.get('horizon_1_3m','')} | <b>6~18개월:</b> {item.get('horizon_6_18m','')}<br>"
            f"<b>무효화 조건:</b> {item.get('invalidation_trigger','')}"
            f"</div>"
        )

    inter_html = []
    for x in report.get("top_intersections", []):
        inter_html.append(
            f"<li><b>{x.get('pair','')}</b> (확신도 {x.get('conviction_1_to_10','')}/10): "
            f"{x.get('why_capital_moves','')} "
            f"<i>[촉매: {x.get('catalyst','')} / 킬스위치: {x.get('kill_switch','')}]</i></li>"
        )

    delta = report.get("delta_vs_yesterday", {})
    html = (
        f"<h2>{report.get('headline_thesis','')}</h2>"
        f"<p><b>레짐 판단:</b> {reg.get('stance','')}<br>"
        f"<b>순풍:</b> {', '.join(reg.get('winners', []))} | "
        f"<b>역풍:</b> {', '.join(reg.get('headwinds', []))}</p>"
        f"<h3>핵심 교차점 (자본 유입 우선순위)</h3><ul>{''.join(inter_html)}</ul>"
        f"<h3>축별 수요 변곡 &amp; 병목 전이</h3>{''.join(inflection_html)}"
        f"<hr><p><b>전일 대비 신규 신호:</b> {', '.join(delta.get('new_signals', []))}<br>"
        f"<b>약화 신호:</b> {', '.join(delta.get('fading_signals', []))}</p>"
        f"<p><b>반증·리스크 시나리오:</b> {report.get('contrarian_bear_case','')}</p>"
    )

    send_mail(subject, html)
    save_snapshot(
        {
            "date": today,
            "headline_thesis": report.get("headline_thesis", ""),
            "top_intersections": report.get("top_intersections", []),
        }
    )
    print("발송 완료")


if __name__ == "__main__":
    main()
