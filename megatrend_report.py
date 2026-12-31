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

MACRO_SYMBOLS = [
    ("^TNX", "미국 10년물 국채금리", "%"),
    ("DX-Y.NYB", "달러 인덱스 (DXY)", ""),
    ("CL=F", "WTI 원유 선물", "$"),
    ("GC=F", "국제 금 선물", "$"),
]

MEGA_TRENDS = [
    ("1. 기술의 변화", ["SMH", "BUG"], ["AI infrastructure capex", "cybersecurity enterprise"]),
    ("2. 문화의 변화", ["XLY", "IBB"], ["consumer wellness spending", "GLP-1 biotech"]),
    ("3. 환경의 변화", ["XLE", "GRID"], ["power grid nuclear SMR", "energy transition"]),
    ("4. 인구 구조의 변화", ["XLV", "ROBO"], ["aging population healthcare", "robotics automation"]),
    ("5. 지정학적 변화", ["ITA", "PAVE"], ["supply chain reshoring", "defense spending"]),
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
        closes = [c for c in data["chart"]["result"][0]["indicators"]["quote"][0].get("close", []) if c is not None]
        prev = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
        if price is not None and prev:
            return round(price, 2), round(((price - prev) / prev) * 100, 2)
    except Exception as e:
        print(f"[지표 실패] {symbol}: {e}")
    return None, None


def fetch_headlines(query: str, limit: int = 3):
    q = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={q}+when:1d&hl=en-US&gl=US&ceid=US:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            root = ET.fromstring(r.read())
        return [(el.text or "").strip() for el in root.findall("./channel/item/title")[:limit] if el.text]
    except Exception as e:
        print(f"[뉴스 실패] {query}: {e}")
        return []


def generate_report_json(payload: dict) -> dict:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY가 비어 있습니다.")

    client = genai.Client(api_key=api_key)
    prompt = (
        "글로벌 탑다운 전략가로서 아래 매크로/ETF/뉴스 데이터를 바탕으로 한국어 JSON 보고서를 작성하세요.\n"
        '스키마: {"title":"","executive_summary":"","trends":[{"category":"","core_diagnosis":"","capital_flow":"","value_chain":"","risk_check":""}],"intersections":"","overall_risks":""}\n'
        + json.dumps(payload, ensure_ascii=False)
    )
    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={"response_mime_type": "application/json", "temperature": 0.4},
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
    macro = []
    for sym, name, unit in MACRO_SYMBOLS:
        p, chg = fetch_price(sym)
        if p is not None:
            macro.append({"name": name, "unit": unit, "price": p, "change_pct": chg})

    sections = []
    for cat, etfs, queries in MEGA_TRENDS:
        etf_rows = []
        for s in etfs:
            p, chg = fetch_price(s)
            if p is not None:
                etf_rows.append({"symbol": s, "price": p, "change_pct": chg})
        headlines = []
        for q in queries:
            headlines.extend(fetch_headlines(q, limit=2))
        sections.append({"category": cat, "etfs": etf_rows, "headlines": headlines[:4]})

    report = generate_report_json({"macro": macro, "sections": sections})
    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%m/%d")
    subject = f"[탑다운 심층 보고서 {today}] {report.get('title', '5대 메가트렌드')}"

    cards = []
    for t in report.get("trends", []):
        cards.append(
            f"<h3>{t.get('category','')}</h3>"
            f"<p><b>진단:</b> {t.get('core_diagnosis','')}</p>"
            f"<p><b>자본 흐름:</b> {t.get('capital_flow','')}</p>"
            f"<p><b>밸류체인:</b> {t.get('value_chain','')}</p>"
            f"<p><b>리스크:</b> {t.get('risk_check','')}</p>"
        )
    html = (
        f"<h2>{report.get('title','')}</h2>"
        f"<p><b>총평:</b> {report.get('executive_summary','')}</p>"
        + "".join(cards)
        + f"<hr><p><b>교차점:</b> {report.get('intersections','')}</p>"
        + f"<p><b>경계 리스크:</b> {report.get('overall_risks','')}</p>"
    )
    send_mail(subject, html)
    print("발송 완료")


if __name__ == "__main__":
    main()
