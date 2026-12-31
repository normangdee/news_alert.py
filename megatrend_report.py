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

CISA_KEV_URL = (
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
)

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


def fetch_json(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_price(symbol: str):
    q = urllib.parse.quote(symbol)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?range=5d&interval=1d"
    try:
        data = fetch_json(url, timeout=10)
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


def fetch_external_hooks(failed_feeds: list) -> dict:
    """외부 실시간 텔레메트리 플러그인 훅 (기본: CISA KEV + 선택적 커스텀 JSON 피드)."""
    hooks = {"cisa_kev_7d_count": 0, "cisa_kev_sample": [], "custom_hooks": []}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    try:
        data = fetch_json(CISA_KEV_URL, timeout=20)
        vulns = data.get("vulnerabilities", [])
        recent = [
            {
                "cve": v.get("cveID"),
                "vendor": v.get("vendorProject"),
                "date_added": v.get("dateAdded"),
            }
            for v in vulns
            if (v.get("dateAdded") or "") >= cutoff
        ]
        recent.sort(key=lambda x: x.get("date_added") or "", reverse=True)
        hooks["cisa_kev_7d_count"] = len(recent)
        hooks["cisa_kev_sample"] = recent[:6]
    except Exception as e:
        failed_feeds.append("HOOK:CISA_KEV")
        print(f"[외부 훅 실패] CISA KEV: {e}")

    custom_url = (os.environ.get("EXTERNAL_HOOKS_JSON_URL") or "").strip()
    if custom_url:
        try:
            custom_data = fetch_json(custom_url, timeout=15)
            hooks["custom_hooks"] = custom_data if isinstance(custom_data, list) else [custom_data]
        except Exception as e:
            failed_feeds.append("HOOK:CUSTOM_JSON")
            print(f"[외부 훅 실패] CUSTOM_JSON: {e}")
    return hooks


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


def update_calibration(today: str, pillar: str, verdict: str):
    cal_path = ".cache/calibration.json"
    cal = load_json_safe(cal_path, {"evaluated": 0, "hits": 0.0, "logs": []})
    if verdict == "적중확인":
        cal["evaluated"] += 1
        cal["hits"] += 1.0
    elif verdict == "부분일치":
        cal["evaluated"] += 1
        cal["hits"] += 0.5
    elif verdict == "이탈경계":
        cal["evaluated"] += 1
    cal["logs"] = (cal.get("logs", []) + [{"date": today, "pillar": pillar, "verdict": verdict}])[-90:]
    save_json_safe(cal_path, cal)
    rate = round((cal["hits"] / cal["evaluated"]) * 100, 1) if cal["evaluated"] else None
    return cal["evaluated"], rate


def parse_json_loose(raw_text: str) -> dict:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("빈 응답")
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", text)
        cleaned = cleaned.replace("“", '"').replace("”", '"').replace("’", "'")
        return json.loads(cleaned)


def call_gemini_json(client: genai.Client, prompt: str, schema: dict | None, temperature: float) -> dict:
    last_err = None
    for attempt in range(3):
        try:
            config = {
                "response_mime_type": "application/json",
                "temperature": temperature,
                "max_output_tokens": 8192,
            }
            if schema is not None:
                config["response_schema"] = schema
            resp = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=config,
            )
            return parse_json_loose(resp.text)
        except genai_errors.ServerError as e:
            last_err = e
            time.sleep(5 * (attempt + 1))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2)
    raise last_err


def extract_divergences(client: genai.Client, payload: dict) -> dict:
    """1단계: 전망 금지, 어제 가설·금리·프록시·외부 훅 사이의 괴리만 추출."""
    schema = {
        "type": "OBJECT",
        "properties": {
            "divergence_score_0_to_10": {"type": "INTEGER"},
            "price_vs_structural_gaps": {"type": "ARRAY", "items": {"type": "STRING"}},
            "hypothesis_conflicts": {"type": "ARRAY", "items": {"type": "STRING"}},
            "hook_anomalies": {"type": "ARRAY", "items": {"type": "STRING"}},
            "quiet_summary": {"type": "STRING"},
        },
        "required": [
            "divergence_score_0_to_10",
            "price_vs_structural_gaps",
            "hypothesis_conflicts",
            "hook_anomalies",
            "quiet_summary",
        ],
    }
    prompt = (
        "당신은 미래 전망을 쓰지 않는 '괴리 추출기'입니다. "
        "previous_snapshot, regime, pillars proxies, external_hooks를 대조해 "
        "어제와 달라진 점, 주가 하락과 실물/훅 신호의 괴리, 무효화 충돌만 뽑으세요. "
        "입력에 없는 수치는 지어내지 마세요.\n"
        f"입력: {json.dumps(payload, ensure_ascii=False)}"
    )
    try:
        out = call_gemini_json(client, prompt, schema, temperature=0.15)
    except Exception as e:
        print(f"[1단계 괴리 추출 폴백]: {e}")
        out = {}

    score = out.get("divergence_score_0_to_10", 5)
    if not isinstance(score, int):
        score = 5
    return {
        "divergence_score_0_to_10": max(0, min(10, score)),
        "price_vs_structural_gaps": out.get("price_vs_structural_gaps") or [],
        "hypothesis_conflicts": out.get("hypothesis_conflicts") or [],
        "hook_anomalies": out.get("hook_anomalies") or [],
        "quiet_summary": out.get("quiet_summary") or "주요 레짐·훅 괴리 점검 완료",
    }


def synthesize_report(client: genai.Client, payload: dict, divergences: dict) -> dict:
    """2단계: 1단계 괴리 + 외부 훅을 근거로 5대 축·최우선 테마·6~24개월 전망 합성."""
    pillar_prop = {
        "type": "OBJECT",
        "properties": {
            "surge_demand": {"type": "STRING"},
            "next_bottleneck": {"type": "STRING"},
            "horizon_1_3m": {"type": "STRING"},
            "horizon_6_18m": {"type": "STRING"},
            "horizon_18_24m_plus": {"type": "STRING"},
            "cycle_state": {
                "type": "STRING",
                "enum": ["조기축적", "동행", "과열경계", "조정·재평가", "병목전이"],
            },
            "signal_strength": {"type": "STRING", "enum": ["상", "중", "하"]},
            "invalidation_trigger": {"type": "STRING"},
        },
        "required": [
            "surge_demand",
            "next_bottleneck",
            "horizon_1_3m",
            "horizon_6_18m",
            "horizon_18_24m_plus",
            "cycle_state",
            "signal_strength",
            "invalidation_trigger",
        ],
    }
    schema = {
        "type": "OBJECT",
        "properties": {
            "headline_thesis": {"type": "STRING"},
            "most_urgent_theme": {
                "type": "OBJECT",
                "properties": {
                    "pillar": {"type": "STRING", "enum": PILLAR_KEYS},
                    "urgency_score_1_to_10": {"type": "INTEGER"},
                    "why_now": {"type": "STRING"},
                    "structural_horizon_6_24m": {"type": "STRING"},
                    "immediate_action_focus": {"type": "STRING"},
                    "watch_out": {"type": "STRING"},
                },
                "required": [
                    "pillar",
                    "urgency_score_1_to_10",
                    "why_now",
                    "structural_horizon_6_24m",
                    "immediate_action_focus",
                    "watch_out",
                ],
            },
            "regime_assessment": {
                "type": "OBJECT",
                "properties": {
                    "stance": {"type": "STRING"},
                    "winners": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "headwinds": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["stance", "winners", "headwinds"],
            },
            "pillars": {
                "type": "OBJECT",
                "properties": {k: pillar_prop for k in PILLAR_KEYS},
                "required": PILLAR_KEYS,
            },
            "top_intersections": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "pair": {"type": "STRING"},
                        "conviction_1_to_10": {"type": "INTEGER"},
                        "why_capital_moves": {"type": "STRING"},
                        "catalyst": {"type": "STRING"},
                        "kill_switch": {"type": "STRING"},
                    },
                    "required": ["pair", "conviction_1_to_10", "why_capital_moves", "catalyst", "kill_switch"],
                },
            },
            "hypothesis_audit": {
                "type": "OBJECT",
                "properties": {
                    "prior_thesis_status": {
                        "type": "STRING",
                        "enum": ["적중확인", "부분일치", "미검증초기", "이탈경계"],
                    },
                    "evidence": {"type": "STRING"},
                    "triggered_kill_switches": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["prior_thesis_status", "evidence", "triggered_kill_switches"],
            },
            "contrarian_bear_case": {"type": "STRING"},
        },
        "required": [
            "headline_thesis",
            "most_urgent_theme",
            "regime_assessment",
            "pillars",
            "top_intersections",
            "hypothesis_audit",
            "contrarian_bear_case",
        ],
    }

    prompt = (
        "당신은 개별 종목 추천·워치리스트를 철저히 배제하고, 5대 고정 축의 실물 병목, CapEx 사이클, "
        "6~24개월 자본 회전을 포착하는 매크로 전략가입니다.\n"
        "규칙:\n"
        "1) 프록시 ETF 하락만으로 메가트렌드 종료를 선언하지 말고 cycle_state(조정·재평가/병목전이 등)로 분리하세요.\n"
        "2) 1단계 divergences와 external_hooks에 근거가 약한 6~18개월·18~24개월+ 칸은 '선행지표 보강 필요'를 명시하세요.\n"
        "3) 입력에 없는 구체적 금리·가격·CVE 수치를 지어내지 마세요.\n"
        f"1단계 괴리: {json.dumps(divergences, ensure_ascii=False)}\n"
        f"입력 데이터: {json.dumps(payload, ensure_ascii=False)}"
    )
    data = call_gemini_json(client, prompt, schema, temperature=0.25)

    urgent = data.get("most_urgent_theme") or {}
    if urgent.get("pillar") not in PILLAR_KEYS:
        urgent["pillar"] = PILLAR_KEYS[1]
    data["most_urgent_theme"] = urgent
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
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY가 비어 있습니다.")

    kst = timezone(timedelta(hours=9))
    today = datetime.now(kst).strftime("%Y-%m-%d")
    threshold = int(os.environ.get("ALERT_DIVERGENCE_THRESHOLD", "4"))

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

    external_hooks = fetch_external_hooks(failed_feeds)
    prev_snapshot = load_json_safe(".cache/prev_thesis.json", {})
    recent_history = load_json_safe(f".cache/history/{today[:7]}.json", [])
    if isinstance(recent_history, list):
        recent_history = recent_history[-5:]
    else:
        recent_history = []

    payload = {
        "date": today,
        "regime": regime,
        "pillars": pillars_data,
        "external_hooks": external_hooks,
        "previous_snapshot": prev_snapshot,
        "recent_history": recent_history,
    }

    client = genai.Client(api_key=api_key)
    divergences = extract_divergences(client, payload)
    div_score = divergences["divergence_score_0_to_10"]

    if div_score < threshold and prev_snapshot.get("most_urgent_theme"):
        urgent = prev_snapshot["most_urgent_theme"]
        subject = f"[레이더 경보-조용 {today}] 괴리 {div_score}/10 | 기존 최우선 유지: {urgent.get('pillar','')}"
        html = (
            f"<h3>오늘의 구조 괴리: {div_score}/10 (임계치 {threshold} 미만 → 축약 발송)</h3>"
            f"<p>{divergences['quiet_summary']}</p>"
            f"<p><b>유지 중인 최우선 테마:</b> {urgent.get('pillar','')}</p>"
            f"<p><b>외부 훅 요약:</b> 최근 7일 CISA KEV {external_hooks['cisa_kev_7d_count']}건</p>"
            f"<p style='color:#6b7280;font-size:12px;'>수집 누락({len(failed_feeds)}): {', '.join(list(dict.fromkeys(failed_feeds))[:8]) or '없음'}</p>"
        )
        send_mail(subject, html)
        append_monthly_history(today, {"mode": "quiet", "divergence_score": div_score, "most_urgent_theme": urgent})
        print(f"축약 발송 완료 (괴리 {div_score}/10)")
        return

    report = synthesize_report(client, payload, divergences)
    urgent = report["most_urgent_theme"]
    audit = report["hypothesis_audit"]
    eval_cnt, hit_rate = update_calibration(today, urgent["pillar"], audit["prior_thesis_status"])
    cal_text = f"{hit_rate}% (n={eval_cnt})" if hit_rate is not None else "표본 축적 중"

    subject = (
        f"[글로벌 자본·수요 레이더 {today}] 괴리 {div_score}/10 · 최우선: {urgent['pillar']} "
        f"| {report.get('headline_thesis', '')[:42]}"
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
            f"<b>{key}{badge}</b> [{item.get('cycle_state','')} / 강도 {item.get('signal_strength','')}]<br>"
            f"<b>급증 수요:</b> {item.get('surge_demand','')}<br>"
            f"<b>다음 병목:</b> {item.get('next_bottleneck','')}<br>"
            f"<b>1~3개월:</b> {item.get('horizon_1_3m','')}<br>"
            f"<b>6~18개월:</b> {item.get('horizon_6_18m','')}<br>"
            f"<b>18~24개월+:</b> {item.get('horizon_18_24m_plus','')}<br>"
            f"<b>무효화 조건:</b> {item.get('invalidation_trigger','')}"
            f"</div>"
        )

    inter_html = "".join(
        f"<li><b>{x.get('pair','')}</b> (확신도 {x.get('conviction_1_to_10','')}/10): "
        f"{x.get('why_capital_moves','')} <i>[촉매: {x.get('catalyst','')} / 킬스위치: {x.get('kill_switch','')}]</i></li>"
        for x in report.get("top_intersections", [])
    )

    div_html = (
        f"<ul>"
        f"<li>가격 vs 실물 괴리: {', '.join(divergences['price_vs_structural_gaps']) or '없음'}</li>"
        f"<li>가설 충돌: {', '.join(divergences['hypothesis_conflicts']) or '없음'}</li>"
        f"<li>외부 훅 이상치: {', '.join(divergences['hook_anomalies']) or '없음'}</li>"
        f"</ul>"
    )

    urgent_box = (
        f"<div style='margin:12px 0 18px;padding:14px;background:#fef2f2;border:1px solid #fca5a5;border-radius:6px;'>"
        f"<div style='font-size:12px;font-weight:700;color:#991b1b;'>오늘 가장 시급하고 중대한 테마 결론 (괴리 {div_score}/10)</div>"
        f"<div style='font-size:18px;font-weight:700;margin:4px 0;'>{urgent['pillar']} "
        f"(시급도 {urgent.get('urgency_score_1_to_10', 8)}/10)</div>"
        f"<p style='margin:6px 0;'><b>왜 지금인가:</b> {urgent.get('why_now','')}</p>"
        f"<p style='margin:6px 0;'><b>6~24개월 구조 전망:</b> {urgent.get('structural_horizon_6_24m','')}</p>"
        f"<p style='margin:6px 0;'><b>집중 관전 포인트:</b> {urgent.get('immediate_action_focus','')}</p>"
        f"<p style='margin:6px 0;'><b>경계 변수:</b> {urgent.get('watch_out','')}</p>"
        f"</div>"
    )

    html = (
        f"<h2>{report.get('headline_thesis','')}</h2>"
        f"{urgent_box}"
        f"<h3>1단계 괴리 추출</h3>{div_html}"
        f"<p><b>수집된 레짐·크레딧 지표(참고):</b></p><ul>{regime_feed_html}</ul>"
        f"<p><b>레짐 판단:</b> {reg.get('stance','')} | "
        f"<b>순풍:</b> {', '.join(reg.get('winners', []))} | "
        f"<b>역풍:</b> {', '.join(reg.get('headwinds', []))}</p>"
        f"<h3>핵심 교차점</h3><ul>{inter_html}</ul>"
        f"<h3>5대 축 수요 변곡 &amp; 병목 전이 (단기~2년)</h3>{''.join(inflection_html)}"
        f"<hr><p><b>가설 점검:</b> {audit.get('prior_thesis_status','')} — {audit.get('evidence','')} "
        f"(누적 적중률: <b>{cal_text}</b>)</p>"
        f"<p><b>반증·리스크 시나리오:</b> {report.get('contrarian_bear_case','')}</p>"
        f"<p style='color:#6b7280;font-size:12px;'>외부 훅: 7일 KEV {external_hooks['cisa_kev_7d_count']}건 | "
        f"수집 누락({len(failed_feeds)}): {', '.join(list(dict.fromkeys(failed_feeds))[:8]) or '없음'}</p>"
    )

    send_mail(subject, html)
    snapshot_payload = {
        "date": today,
        "mode": "full",
        "divergence_score": div_score,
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
