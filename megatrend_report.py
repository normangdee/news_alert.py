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
from google import genai
from google.genai import errors as genai_errors

REGIME_SYMBOLS = [
    ("^TNX", "미국 10년물 국채금리", "%"),
    ("^TYX", "미국 30년물 국채금리", "%"),
    ("^IRX", "미국 13주 단기금리", "%"),
    ("DX-Y.NYB", "달러 인덱스 (DXY)", ""),
    ("CL=F", "WTI 원유 선물", "$"),
    ("GC=F", "국제 금 선물", "$"),
    ("HYG", "하이일드 크레딧 프록시", "$"),
]

PILLAR_KEYS = [
    "기술 (Compute & Autonomy)",
    "환경 (Energy & Grid Bottlenecks)",
    "지정학 (Resilience & Sovereignty)",
    "인구 (Longevity & Labor Substitution)",
    "문화 (Attention & Real Experiences)",
]

PILLARS = [
    (
        "기술 (Compute & Autonomy)",
        ["SMH", "IGV"],
        [
            "AI datacenter capex power optical interconnect",
            "semiconductor equipment lithography packaging backlog",
            "enterprise agentic AI capex guidance ROI",
        ],
    ),
    (
        "환경 (Energy & Grid Bottlenecks)",
        ["XLE", "URA"],
        [
            "grid transformer nuclear SMR utility capex plan",
            "copper uranium critical minerals supply deficit",
            "power interconnection queue permitting policy",
        ],
    ),
    (
        "지정학 (Resilience & Sovereignty)",
        ["ITA", "REMX"],
        [
            "defense procurement multi-year backlog drones",
            "export controls tariffs industrial policy reshoring",
            "sovereign cloud subsea cable cybersecurity",
        ],
    ),
    (
        "인구 (Longevity & Labor Substitution)",
        ["XLV", "BOTZ"],
        [
            "aging demographics labor shortage robotics adoption",
            "biopharma GLP-1 cardiometabolic trial demand",
            "healthcare automation hospital capex pressure",
        ],
    ),
    (
        "문화 (Attention & Real Experiences)",
        ["XLY", "LYV"],
        [
            "creator economy AI media monetization shifts",
            "experiential travel sports IP rights pricing",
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
    url = f"https://news.google.com/rss/search?q={q}+when:3d&hl=en-US&gl=US&ceid=US:en"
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


def load_json_safe(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json_safe(path: str, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def append_monthly_history(kst_date: str, record: dict):
    ym = kst_date[:7]
    hist_path = f".cache/history/{ym}.json"
    history = load_json_safe(hist_path, [])
    if not isinstance(history, list):
        history = []
    history = [row for row in history if row.get("date") != kst_date]
    history.append({"date": kst_date, **record})
    save_json_safe(hist_path, history[-90:])
    return history[-5:]


def parse_json_loose(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("빈 응답")

    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        cleaned = cleaned.replace("“", '"').replace("”", '"').replace("’", "'")
        return json.loads(cleaned)


def call_gemini_with_retry(client: genai.Client, prompt: str, temperature: float):
    resp = None
    last_err = None
    for attempt in range(3):
        try:
            resp = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "temperature": temperature,
                    "max_output_tokens": 8192,
                },
            )
            return resp
        except genai_errors.ServerError as e:
            last_err = e
            wait_sec = 5 * (attempt + 1)
            print(f"[Gemini 503 재시도] ({attempt + 1}/3), {wait_sec}초 대기")
            time.sleep(wait_sec)
    raise last_err


def generate_report_json(payload: dict) -> dict:
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY가 비어 있습니다.")

    client = genai.Client(api_key=api_key)
    schema_pillars = {
        k: {
            "surge_demand": "",
            "next_bottleneck": "",
            "horizon_1_3m": "",
            "horizon_6_18m": "",
            "horizon_18_24m_plus": "",
            "signal_strength": "상|중|하",
            "divergence_signal": "조기축적|동행|과열경계",
            "invalidation_trigger": "",
        }
        for k in PILLAR_KEYS
    }
    schema_hint = {
        "headline_thesis": "",
        "most_urgent_theme": {
            "pillar": "반드시 5개 키 중 하나",
            "urgency_score_1_to_10": 0,
            "why_now": "",
            "structural_horizon_6_24m": "",
            "immediate_action_focus": "",
            "watch_out": "",
        },
        "regime_assessment": {"stance": "", "winners": [], "headwinds": []},
        "pillars": schema_pillars,
        "top_intersections": [
            {
                "pair": "",
                "conviction_1_to_10": 0,
                "why_capital_moves": "",
                "catalyst": "",
                "kill_switch": "",
            }
        ],
        "hypothesis_audit": {
            "prior_thesis_status": "유지|수정|무효화경계|초기",
            "triggered_kill_switches": [],
        },
        "delta_vs_yesterday": {"new_signals": [], "fading_signals": []},
        "contrarian_bear_case": "",
    }

    prompt = (
        "당신은 개별 종목 추천·워치리스트를 철저히 배제하고, 전 지구적 구조 변화, 실물 병목, "
        "CapEx 사이클, 6개월~2년 중기 수요 폭발과 자본 회전을 포착하는 최상위 매크로 전략가입니다.\n"
        "반드시 pillars 객체 안에 아래 5개 키를 모두 포함하세요(생략·통합·키 이름 변경 금지):\n"
        + json.dumps(PILLAR_KEYS, ensure_ascii=False)
        + "\n규칙:\n"
        "1) 입력 데이터(regime, pillars의 proxies)에 없는 구체적 금리·가격·지수 수치는 지어내지 마세요.\n"
        "2) 6~18개월 및 18~24개월+ 전망은 단기 뉴스 과잉 해석을 피하고, 선행 지표가 부족하면 '선행지표 보강 필요'를 명시하세요.\n"
        "3) most_urgent_theme.pillar에는 5개 키 중 오늘 가장 시급하고 중대한 테마 1개를 선정하세요.\n"
        "4) recent_history와 previous_snapshot을 대조해 가설 유지/수정/무효화 경계(hypothesis_audit)를 평가하세요.\n"
        "5) 근거 중심의 한국어 JSON만 출력하세요.\n"
        f"스키마: {json.dumps(schema_hint, ensure_ascii=False)}\n"
        f"입력 데이터: {json.dumps(payload, ensure_ascii=False)}"
    )

    resp = call_gemini_with_retry(client, prompt, temperature=0.3)
    try:
        data = parse_json_loose(resp.text)
    except Exception as parse_err:
        print(f"[JSON 파싱 실패 → 재시도] {parse_err}")
        retry_prompt = (
            prompt
            + "\n중요: 반드시 유효한 RFC 8259 JSON만 출력하고, 문자열 내부 큰따옴표는 이스케이프하세요."
        )
        retry_resp = call_gemini_with_retry(client, retry_prompt, temperature=0.1)
        data = parse_json_loose(retry_resp.text)

    pillars_obj = data.setdefault("pillars", {})
    for key in PILLAR_KEYS:
        item = pillars_obj.get(key)
        if not isinstance(item, dict):
            item = {}
        pillars_obj[key] = {
            "surge_demand": item.get("surge_demand") or "당일 추가 시그널 제한적",
            "next_bottleneck": item.get("next_bottleneck") or "확인 필요",
            "horizon_1_3m": item.get("horizon_1_3m") or "관망",
            "horizon_6_18m": item.get("horizon_6_18m") or "선행지표 보강 필요",
            "horizon_18_24m_plus": item.get("horizon_18_24m_plus") or "선행지표 보강 필요",
            "signal_strength": item.get("signal_strength") or "중",
            "divergence_signal": item.get("divergence_signal") or "동행",
            "invalidation_trigger": item.get("invalidation_trigger") or "주요 지표 급변 시 재평가",
        }

    urgent = data.get("most_urgent_theme")
    if not isinstance(urgent, dict):
        urgent = {}
    urgent_pillar = urgent.get("pillar")
    if urgent_pillar not in PILLAR_KEYS:
        urgent_pillar = PILLAR_KEYS[1]
    data["most_urgent_theme"] = {
        "pillar": urgent_pillar,
        "urgency_score_1_to_10": urgent.get("urgency_score_1_to_10", 8),
        "why_now": urgent.get("why_now") or "당일 병목·수요 신호 기준 최우선 관찰 대상",
        "structural_horizon_6_24m": urgent.get("structural_horizon_6_24m") or "CapEx·인허가·수주 병목 추적",
        "immediate_action_focus": urgent.get("immediate_action_focus") or "핵심 병목 수주·정책 발표 추적",
        "watch_out": urgent.get("watch_out") or "금리·크레딧·정책 변수 급변 시 재점검",
    }

    audit = data.get("hypothesis_audit")
    if not isinstance(audit, dict):
        audit = {}
    data["hypothesis_audit"] = {
        "prior_thesis_status": audit.get("prior_thesis_status") or "초기",
        "triggered_kill_switches": audit.get("triggered_kill_switches") or [],
    }
    return data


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
    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%Y-%m-%d")

    regime = []
    failed_feeds = []
    for sym, name, unit in REGIME_SYMBOLS:
        p, chg = fetch_price(sym)
        if p is not None:
            regime.append({"name": name, "unit": unit, "price": p, "change_pct": chg})
        else:
            failed_feeds.append(sym)

    pillars_data = []
    for pillar, proxies, queries in PILLARS:
        proxy_rows = []
        for s in proxies:
            p, chg = fetch_price(s)
            if p is not None:
                proxy_rows.append({"symbol": s, "price": p, "change_pct": chg})
            else:
                failed_feeds.append(s)
        headlines = []
        for q in queries:
            hs = fetch_headlines(q, limit=2)
            if not hs:
                failed_feeds.append(f"RSS:{q[:24]}")
            headlines.extend(hs)
        pillars_data.append(
            {
                "pillar": pillar,
                "proxies": proxy_rows,
                "headlines": list(dict.fromkeys(headlines))[:6],
            }
        )

    prev_snapshot = load_json_safe(".cache/prev_thesis.json", {})
    recent_history = load_json_safe(f".cache/history/{today[:7]}.json", [])
    if isinstance(recent_history, list):
        recent_history = recent_history[-5:]
    else:
        recent_history = []

    report = generate_report_json(
        {
            "date": today,
            "regime": regime,
            "pillars": pillars_data,
            "previous_snapshot": prev_snapshot,
            "recent_history": recent_history,
        }
    )

    urgent = report["most_urgent_theme"]
    subject = (
        f"[글로벌 자본·수요 레이더 {today}] 최우선: {urgent['pillar']} "
        f"| {report.get('headline_thesis', '메가트렌드 브리프')[:45]}"
    )

    regime_feed_html = "".join(
        f"<li>{r['name']}: <b>{r['price']}{r['unit']}</b> ({r['change_pct']:+}%)</li>"
        for r in regime
    )

    reg = report.get("regime_assessment", {})
    pillars_obj = report.get("pillars", {})
    inflection_html = []
    for key in PILLAR_KEYS:
        item = pillars_obj.get(key, {})
        badge = " ★ 최우선" if key == urgent["pillar"] else ""
        border = "#b91c1c" if key == urgent["pillar"] else "#2b6cb0"
        inflection_html.append(
            f"<div style='margin-bottom:14px;padding:10px;border-left:4px solid {border};'>"
            f"<b>{key}{badge}</b> "
            f"<span>[{item.get('divergence_signal','')} / 신호강도 {item.get('signal_strength','')}]</span><br>"
            f"<b>급증 수요:</b> {item.get('surge_demand','')}<br>"
            f"<b>다음 병목:</b> {item.get('next_bottleneck','')}<br>"
            f"<b>1~3개월:</b> {item.get('horizon_1_3m','')}<br>"
            f"<b>6~18개월:</b> {item.get('horizon_6_18m','')}<br>"
            f"<b>18~24개월+:</b> {item.get('horizon_18_24m_plus','')}<br>"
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

    urgent_box = (
        f"<div style='margin:12px 0 18px;padding:14px;background:#fef2f2;border:1px solid #fca5a5;border-radius:6px;'>"
        f"<div style='font-size:12px;font-weight:700;color:#991b1b;'>오늘 가장 시급하고 중대한 테마 결론</div>"
        f"<div style='font-size:18px;font-weight:700;margin:4px 0;'>{urgent['pillar']} "
        f"(시급도 {urgent['urgency_score_1_to_10']}/10)</div>"
        f"<p style='margin:6px 0;'><b>왜 지금인가:</b> {urgent['why_now']}</p>"
        f"<p style='margin:6px 0;'><b>6~24개월 구조 전망:</b> {urgent['structural_horizon_6_24m']}</p>"
        f"<p style='margin:6px 0;'><b>집중 관전 포인트:</b> {urgent['immediate_action_focus']}</p>"
        f"<p style='margin:6px 0;'><b>경계 변수:</b> {urgent['watch_out']}</p>"
        f"</div>"
    )

    audit = report.get("hypothesis_audit", {})
    delta = report.get("delta_vs_yesterday", {})
    feed_note = (
        f"<p style='color:#6b7280;font-size:12px;'>수집 누락({len(failed_feeds)}): "
        f"{', '.join(list(dict.fromkeys(failed_feeds))[:8]) or '없음'}</p>"
    )

    html = (
        f"<h2>{report.get('headline_thesis','')}</h2>"
        f"{urgent_box}"
        f"<p><b>수집된 레짐·크레딧 지표(참고):</b></p><ul>{regime_feed_html}</ul>"
        f"<p><b>레짐 판단:</b> {reg.get('stance','')}<br>"
        f"<b>순풍:</b> {', '.join(reg.get('winners', []))} | "
        f"<b>역풍:</b> {', '.join(reg.get('headwinds', []))}</p>"
        f"<h3>핵심 교차점 (자본 유입 우선순위)</h3><ul>{''.join(inter_html)}</ul>"
        f"<h3>5대 축 수요 변곡 &amp; 병목 전이 (단기~2년)</h3>{''.join(inflection_html)}"
        f"<hr><p><b>가설 점검:</b> {audit.get('prior_thesis_status','')} "
        f"(발동 경계: {', '.join(audit.get('triggered_kill_switches', [])) or '없음'})<br>"
        f"<b>전일 대비 신규 신호:</b> {', '.join(delta.get('new_signals', []))}<br>"
        f"<b>약화 신호:</b> {', '.join(delta.get('fading_signals', []))}</p>"
        f"<p><b>반증·리스크 시나리오:</b> {report.get('contrarian_bear_case','')}</p>"
        f"{feed_note}"
    )

    send_mail(subject, html)
    snapshot_payload = {
        "date": today,
        "headline_thesis": report.get("headline_thesis", ""),
        "most_urgent_theme": urgent,
        "top_intersections": report.get("top_intersections", []),
        "hypothesis_audit": audit,
    }
    save_json_safe(".cache/prev_thesis.json", snapshot_payload)
    append_monthly_history(today, snapshot_payload)
    print("발송 완료")


if __name__ == "__main__":
    main()
