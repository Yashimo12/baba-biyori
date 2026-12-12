#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
馬場日和（公開版）ジェネレータ

JRA公式サイトと Open-Meteo からサーバ側でデータを取得し、state.json に
マージ保存したうえで、静的ページ index.html を生成する。
取得失敗時は前回データを保持し、その旨をページに明記する（仕様の
「取得失敗時のルール」に従う）。

使い方:
  python3 generate.py            # 取得→生成→(git commit/push)
  BABABIYORI_NO_PUBLISH=1 python3 generate.py   # 公開しない

環境変数による差し替え（障害試験用）:
  BABABIYORI_JRA_BABA_BASE  馬場ページのベースURL
  BABABIYORI_OPEN_METEO_URL Open-Meteo のURL
  BABABIYORI_ACCESSJ_URL    kaisai_info のURL
"""
import codecs
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "state.json")
OUT_PATH = os.path.join(HERE, "index.html")

JRA_BABA_BASE = os.environ.get("BABABIYORI_JRA_BABA_BASE", "https://www.jra.go.jp/keiba/baba")
ACCESSJ_URL = os.environ.get("BABABIYORI_ACCESSJ_URL", "https://www.jra.go.jp/JRADB/accessJ.html")
ACCESSD_URL = "https://www.jra.go.jp/JRADB/accessD.html"
UA = {"User-Agent": "Mozilla/5.0 (baba-biyori-public generator; +https://yashimo12.github.io/baba-biyori/)"}

COURSES = [
    ("札幌", 43.0776, 141.4239),
    ("函館", 41.7811, 140.7747),
    ("福島", 37.7652, 140.4821),
    ("新潟", 37.9483, 139.1844),
    ("東京", 35.6617, 139.4850),
    ("中山", 35.7261, 139.9636),
    ("中京", 35.0722, 136.8781),
    ("京都", 34.9069, 135.7269),
    ("阪神", 34.7031, 135.3628),
    ("小倉", 33.8436, 130.8767),
]
COURSE_NAMES = [c[0] for c in COURSES]

OPEN_METEO_URL = os.environ.get("BABABIYORI_OPEN_METEO_URL") or (
    "https://api.open-meteo.com/v1/forecast?"
    + urllib.parse.urlencode({
        "latitude": ",".join(str(c[1]) for c in COURSES),
        "longitude": ",".join(str(c[2]) for c in COURSES),
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,pressure_msl,wind_speed_10m,wind_direction_10m,precipitation",
        "hourly": "temperature_2m,weather_code,precipitation_probability",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Tokyo",
        "forecast_days": "3",
    })
)

# WMO weather code -> (日本語ラベル, アイコン種別)
WMO = {
    0: ("晴れ", "clear"), 1: ("晴れ時々くもり", "partly"), 2: ("くもり時々晴れ", "partly"),
    3: ("くもり", "cloudy"), 45: ("霧", "fog"), 48: ("霧", "fog"),
    51: ("小雨", "rain"), 53: ("小雨", "rain"), 55: ("小雨", "rain"),
    56: ("雨", "rain"), 57: ("雨", "rain"), 61: ("雨", "rain"), 63: ("雨", "rain"),
    65: ("雨", "rain"), 66: ("雨", "rain"), 67: ("雨", "rain"),
    71: ("雪", "snow"), 73: ("雪", "snow"), 75: ("雪", "snow"), 77: ("雪", "snow"),
    80: ("にわか雨", "rain"), 81: ("にわか雨", "rain"), 82: ("にわか雨", "rain"),
    85: ("雪", "snow"), 86: ("雪", "snow"),
    95: ("雷雨", "thunder"), 96: ("雷雨", "thunder"), 99: ("雷雨", "thunder"),
}
WEEKDAYS = ["月曜", "火曜", "水曜", "木曜", "金曜", "土曜", "日曜"]


def wmo(code):
    return WMO.get(int(code), ("不明", "cloudy"))


def fetch_bytes(url, data=None, sjis=False, timeout=30, retries=3):
    """取得。403/5xx はバックオフして再試行する（JRA は一時的に 403 を返すことがある）。"""
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            if sjis:
                return codecs.decode(raw, "shift_jis", errors="replace")
            return raw.decode("utf-8", errors="replace")
        except Exception as e:
            last = e
            code = getattr(e, "code", None)
            if code is not None and 400 <= code < 500 and code != 403:
                raise
            if attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
    raise last


def now_jst():
    return datetime.now(JST)


def iso(dt):
    return dt.isoformat(timespec="seconds")


# ---------------------------------------------------------------- weather
def fetch_weather():
    """Open-Meteo を1回で全場分取る。{場名: weather dict} を返す。"""
    text = fetch_bytes(OPEN_METEO_URL)
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    out = {}
    now = now_jst()
    cur_hour_key = now.strftime("%Y-%m-%dT%H:00")
    for course, loc in zip(COURSES, data):
        name = course[0]
        cur = loc.get("current", {})
        hourly = loc.get("hourly", {})
        daily = loc.get("daily", {})
        h_times = hourly.get("time", [])
        # 現在時刻のインデックス
        idx = None
        for i, t in enumerate(h_times):
            if t[:13] == cur_hour_key[:13]:
                idx = i
                break
        if idx is None:
            idx = 0
        probs = hourly.get("precipitation_probability", [])
        cur_prob = probs[idx] if idx < len(probs) else None
        strip = []
        h_temps = hourly.get("temperature_2m", [])
        h_codes = hourly.get("weather_code", [])
        for k in range(idx, min(idx + 12, len(h_times))):
            label, kind = wmo(h_codes[k]) if k < len(h_codes) else ("不明", "cloudy")
            strip.append({
                "time": h_times[k],
                "hour_label": f"{int(h_times[k][11:13])}時",
                "temp": h_temps[k] if k < len(h_temps) else None,
                "prob": probs[k] if k < len(probs) else None,
                "label": label, "kind": kind,
            })
        days = []
        d_times = daily.get("time", [])
        d_codes = daily.get("weather_code", [])
        d_max = daily.get("temperature_2m_max", [])
        d_min = daily.get("temperature_2m_min", [])
        for k in range(min(3, len(d_times))):
            label, kind = wmo(d_codes[k]) if k < len(d_codes) else ("不明", "cloudy")
            d = datetime.strptime(d_times[k], "%Y-%m-%d")
            days.append({
                "date": d_times[k],
                "date_label": f"{d.month}月{d.day}日（{WEEKDAYS[d.weekday()][:1]}）",
                "label": label, "kind": kind,
                "tmax": d_max[k] if k < len(d_max) else None,
                "tmin": d_min[k] if k < len(d_min) else None,
            })
        label, kind = wmo(cur.get("weather_code", 3))
        out[name] = {
            "label": label, "kind": kind,
            "temp": cur.get("temperature_2m"),
            "feels": cur.get("apparent_temperature"),
            "humidity": cur.get("relative_humidity_2m"),
            "pressure": cur.get("pressure_msl"),
            "wind_speed": cur.get("wind_speed_10m"),
            "wind_dir": cur.get("wind_direction_10m"),
            "precip": cur.get("precipitation"),
            "cur_prob": cur_prob,
            "strip": strip,
            "days": days,
            "hourly": [
                {"time": h_times[k], "code": h_codes[k] if k < len(h_codes) else None}
                for k in range(len(h_times))
            ],
        }
    return out


# ---------------------------------------------------------------- JRA baba
def parse_baba_page(text):
    """馬場情報ページ1枚を解析する。"""
    m = re.search(r'data-current-course="([A-Z])"', text)
    letter = m.group(1) if m else None
    m = re.search(
        r"<h2>第(\d+)回(.+?)競馬第(\d+)日<span class=\"date\">（(\d+)年(\d+)月(\d+)日（(.+?)））</span></h2>",
        text)
    if not m:
        return None
    kai, jyoname, day = m.group(1), m.group(2), m.group(3)
    y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
    youbi = m.group(7)
    seg = text
    i = text.find('id="course_condition"')
    j = text.find('id="cushion_data"')
    if i >= 0:
        seg = text[i:j if j > i else i + 6000]
    tm = re.search(r"馬場状態<span class=\"time\">（(.+?)）</span>", seg)
    cond_time = tm.group(1) if tm else ""
    wm = re.search(r"天候：<strong>(.+?)</strong>", seg)
    weather = wm.group(1) if wm else ""
    def surface(cls):
        k = seg.find(f'class="cell {cls}"')
        if k < 0:
            return ""
        pm = re.search(r"<p>(.+?)</p>", seg[k:k + 800])
        return pm.group(1) if pm else ""
    return {
        "letter": letter, "course": jyoname,
        "heading": f"第{kai}回{jyoname}競馬第{day}日",
        "kai": kai, "day": day,
        "date": f"{y:04d}{mo:02d}{d:02d}",
        "date_label": f"{y}年{mo}月{d}日（{youbi}）",
        "cond_time": cond_time,
        "weather": weather,
        "turf": surface("turf"), "dirt": surface("dirt"),
    }


def parse_fragment(text, kind):
    """_data_cushion / _data_moist 断片を {場名: {...}} にする。"""
    out = {}
    for m in re.finditer(r'<div id="rc([A-Z])" title="(.+?)">', text):
        letter, course = m.group(1), m.group(2)
        start = m.end()
        nxt = text.find('<div id="rc', start)
        block = text[start:nxt if nxt >= 0 else len(text)]
        um = re.search(r'<div class="unit">(.*?)<div class="unit">', block, re.S)
        unit = um.group(1) if um else block
        tm = re.search(r'<div class="time">(.+?)</div>', unit)
        time_str = tm.group(1) if tm else ""
        if kind == "cushion":
            vm = re.search(r'<div class="cushion">(.+?)</div>', unit)
            out[course] = {"letter": letter, "time": time_str,
                           "value": vm.group(1) if vm else ""}
        else:
            def vals(cls):
                k = unit.find(f'<div class="{cls}">')
                if k < 0:
                    return ("", "")
                seg = unit[k:k + 400]
                mg = re.search(r'class="mg"[^>]*>([^<]+)</span>', seg)
                m4 = re.search(r'class="m4c"[^>]*>([^<]+)</span>', seg)
                return (mg.group(1) if mg else "", m4.group(1) if m4 else "")
            tg, t4 = vals("turf")
            dg, d4 = vals("dirt")
            out[course] = {"letter": letter, "time": time_str,
                           "turf_goal": tg, "turf_4c": t4,
                           "dirt_goal": dg, "dirt_4c": d4}
    return out


def frag_date(time_str):
    """'12月12日（土曜）7時30分' -> (12, 12) / None"""
    m = re.match(r"(\d+)月(\d+)日", time_str or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def fetch_kaisai_info():
    """kaisai_info を {場名: [エントリ,...(開催日昇順)]} で返す。
    当日分と翌日分が同居するため、場ごとに複数エントリを持ちうる。"""
    text = fetch_bytes(ACCESSJ_URL, data=b"CNAME=pw01iwtS3/CD", sjis=True)
    data = json.loads(text)
    out = {}
    for e in data.get("kaisai_info", []):
        out.setdefault(e.get("jyoname", ""), []).append(e)
    for v in out.values():
        v.sort(key=lambda e: e.get("kaisai_ymd", ""))
    return out


COURSE_CODES = {"札幌": "01", "函館": "02", "福島": "03", "新潟": "04", "東京": "05",
                "中山": "06", "中京": "07", "京都": "08", "阪神": "09", "小倉": "10"}

_selection_cache = None


def find_race_list_cname(course, ymd):
    """出馬表の選択ページ（pw01dli00/F3）を辿り、場コードと日付が合う
    一覧CNAME（pw01drl00...）を返す。見つからなければ None。"""
    global _selection_cache
    if _selection_cache is None:
        _selection_cache = fetch_bytes(
            ACCESSD_URL, data=b"CNAME=pw01dli00/F3", sjis=True)
    cc = COURSE_CODES.get(course, "")
    for cn in sorted(set(re.findall(r"pw01drl00[0-9A-Za-z/]+", _selection_cache))):
        m = re.match(r"pw01drl00(\d{2})\d{4}\d{2}\d{2}(\d{8})/", cn)
        if m and m.group(1) == cc and m.group(2) == ymd:
            return cn
    return None


# ---------------------------------------------------------------- races
def fetch_races_for(link_para):
    """出馬表一覧CNAMEから詳細CNAMEを辿り、全レースを取る。"""
    text = fetch_bytes(ACCESSD_URL, data=("CNAME=" + link_para).encode(), sjis=True)
    cnames = sorted(set(re.findall(r"pw01dde01[0-9A-Za-z/]+", text)))
    races = []
    for cn in cnames:
        rm = re.search(r"pw01dde01\d{2}\d{4}\d{2}\d{2}(\d{2})\d{8}/", cn)
        rno = int(rm.group(1)) if rm else len(races) + 1
        time.sleep(0.3)
        try:
            d = fetch_bytes(ACCESSD_URL, data=("CNAME=" + cn).encode(), sjis=True)
        except Exception:
            continue
        pm = re.search(r"発走時刻[：:]\s*<strong>(\d+)時(\d+)分</strong>", d)
        post = f"{int(pm.group(1))}:{int(pm.group(2)):02d}" if pm else ""
        nm = re.search(r'<span class="race_name">([^<]+)</span>', d)
        name = nm.group(1) if nm else ""
        cm = re.search(r'class="cell course">(.*?)</div>', d, re.S)
        dist, surf = None, ""
        if cm:
            seg = re.sub(r"<[^>]+>", " ", cm.group(1))
            dm = re.search(r"([\d,]+)\s*メートル", seg)
            if dm:
                dist = int(dm.group(1).replace(",", ""))
            sm = re.search(r"（(芝|ダート)", seg)
            if sm:
                surf = sm.group(1)
        races.append({"no": rno, "time": post, "name": name,
                      "surface": surf, "distance": dist})
    races.sort(key=lambda r: r["no"])
    return races


# ---------------------------------------------------------------- state
def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"weather": {"fetched_at": None, "courses": {}},
            "baba": {"fetched_at": None, "courses": {}},
            "races": {"courses": {}}}


def save_state(state):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- icons
def icon_svg(kind, size=40):
    """天気アイコン。部分ごとに色分け（太陽=オレンジ/降水=水色/雲=緑）。"""
    sun = ('<g stroke="var(--sun)" stroke-width="2.4" stroke-linecap="round">'
           '<line x1="20" y1="2" x2="20" y2="7"/><line x1="20" y1="33" x2="20" y2="38"/>'
           '<line x1="2" y1="20" x2="7" y2="20"/><line x1="33" y1="20" x2="38" y2="20"/>'
           '<line x1="7" y1="7" x2="10.5" y2="10.5"/><line x1="29.5" y1="29.5" x2="33" y2="33"/>'
           '<line x1="33" y1="7" x2="29.5" y2="10.5"/><line x1="10.5" y1="29.5" x2="7" y2="33"/></g>'
           '<circle cx="20" cy="20" r="7.5" fill="var(--sun)"/>')
    cloud = '<path d="M11 30 a8 8 0 1 1 1.6-15.8 A10 10 0 0 1 32 17 a7.5 7.5 0 0 1 -1 13 Z" fill="var(--cloud)"/>'
    cloud_small = '<path d="M14 32 a7 7 0 1 1 1.4-13.8 A9 9 0 0 1 33 19 a6.5 6.5 0 0 1 -1 13 Z" fill="var(--cloud)"/>'
    sun_small = ('<circle cx="13" cy="13" r="5.5" fill="var(--sun)"/>'
                 '<g stroke="var(--sun)" stroke-width="2.2" stroke-linecap="round">'
                 '<line x1="13" y1="2" x2="13" y2="5"/><line x1="2" y1="13" x2="5" y2="13"/>'
                 '<line x1="5" y1="5" x2="7" y2="7"/><line x1="21" y1="5" x2="19" y2="7"/></g>')
    drops = ('<g stroke="var(--precip)" stroke-width="2.6" stroke-linecap="round">'
             '<line x1="14" y1="33" x2="12.5" y2="37.5"/><line x1="21" y1="33" x2="19.5" y2="37.5"/>'
             '<line x1="28" y1="33" x2="26.5" y2="37.5"/></g>')
    flakes = ('<g fill="var(--precip)"><circle cx="14" cy="35" r="2.1"/><circle cx="21" cy="37" r="2.1"/>'
              '<circle cx="28" cy="35" r="2.1"/></g>')
    bolt = '<path d="M21 28 L14 38 h5 L17.5 46 L27 34 h-5.5 L24 28 Z" fill="var(--cloud)"/>'
    fog = ('<g stroke="var(--cloud)" stroke-width="2.4" stroke-linecap="round">'
           '<line x1="9" y1="33" x2="31" y2="33"/><line x1="12" y1="38" x2="28" y2="38"/></g>')
    body = {
        "clear": sun,
        "partly": sun_small + cloud_small,
        "cloudy": cloud,
        "fog": cloud + fog,
        "rain": cloud + drops,
        "snow": cloud + flakes,
        "thunder": cloud + bolt,
    }.get(kind, cloud)
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 40 48" '
            f'aria-hidden="true">{body}</svg>')


# ---------------------------------------------------------------- render
def fmt_num(v, digits=0):
    if v is None or v == "":
        return "―"
    try:
        return f"{float(v):.{digits}f}"
    except Exception:
        return str(v)


def wind_label(deg):
    if deg is None:
        return ""
    dirs = ["北", "北北東", "北東", "東北東", "東", "東南東", "南東", "南南東",
            "南", "南南西", "南西", "西南西", "西", "西北西", "北西", "北北西"]
    return dirs[int((float(deg) + 11.25) // 22.5) % 16]


def esc(s):
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def render(state, status):
    now = now_jst()
    weather = state["weather"]["courses"]
    baba = state["baba"]["courses"]
    races_map = state["races"]["courses"]
    meeting = [n for n in COURSE_NAMES if n in baba]
    default_course = meeting[0] if meeting else "東京"

    def hhmm(ts):
        if not ts:
            return "--:--"
        try:
            return datetime.fromisoformat(ts).strftime("%H:%M")
        except Exception:
            return "--:--"

    w_ok = len(weather)
    b_ok = len(meeting)
    b_total = max(int(state["baba"].get("total") or 0), b_ok)
    fetch_line = (f"データ取得：{w_ok}/10 {hhmm(state['weather']['fetched_at'])}"
                  f"／馬場情報：{b_ok}/{max(b_total, b_ok)} {hhmm(state['baba']['fetched_at'])}")

    banners = []
    if status.get("weather_stale"):
        banners.append("天気の取得に失敗したため、前回取得した天気を表示しています")
    if status.get("baba_stale"):
        banners.append("JRA馬場情報の取得に失敗したため、前回取得した馬場情報を表示しています")

    chips = []
    for n in COURSE_NAMES:
        badge = '<span class="kaisai-badge">開催中</span>' if n in meeting else ""
        chips.append(f'<button type="button" class="chip" data-course="{esc(n)}">{esc(n)}{badge}</button>')
    chips_html = "\n".join(chips)

    # --- 詳細天気（全場分を描き、JSで切替）
    detail_sections = []
    for n in COURSE_NAMES:
        w = weather.get(n)
        if not w:
            detail_sections.append(
                f'<section class="course-detail" data-detail="{esc(n)}" hidden>'
                f'<div class="card"><p class="muted">{esc(n)}の天気はまだ取得できていません。</p></div></section>')
            continue
        strip_cells = []
        for s in w["strip"]:
            prob = s["prob"]
            bar_h = 0 if prob is None else max(2, min(34, round(prob * 0.34)))
            strip_cells.append(
                '<div class="strip-cell">'
                f'<div class="strip-hour">{esc(s["hour_label"])}</div>'
                f'{icon_svg(s["kind"], 22)}'
                f'<div class="strip-temp">{fmt_num(s["temp"])}°</div>'
                f'<div class="strip-bar-wrap"><div class="strip-bar" style="height:{bar_h}px"></div></div>'
                f'<div class="strip-prob">{fmt_num(prob)}%</div>'
                '</div>')
        days_cells = []
        for d in w["days"]:
            days_cells.append(
                '<div class="day-cell">'
                f'<div class="day-date">{esc(d["date_label"])}</div>'
                f'{icon_svg(d["kind"], 30)}'
                f'<div class="day-label">{esc(d["label"])}</div>'
                f'<div class="day-temp"><span class="tmax">{fmt_num(d["tmax"])}°</span>'
                f'<span class="muted"> / </span><span class="tmin">{fmt_num(d["tmin"])}°</span></div>'
                '</div>')
        detail_sections.append(f'''
<section class="course-detail" data-detail="{esc(n)}" hidden>
  <div class="card now-card">
    <div class="now-main">
      <div class="now-icon">{icon_svg(w["kind"], 64)}</div>
      <div>
        <div class="now-label">{esc(n)}　{esc(w["label"])}</div>
        <div class="now-temp">{fmt_num(w["temp"])}<span class="unit">°C</span></div>
      </div>
    </div>
    <dl class="now-grid">
      <div><dt>体感</dt><dd>{fmt_num(w["feels"])}°C</dd></div>
      <div><dt>湿度</dt><dd>{fmt_num(w["humidity"])}%</dd></div>
      <div><dt>風</dt><dd>{esc(wind_label(w["wind_dir"]))} {fmt_num(w["wind_speed"], 1)}m/s</dd></div>
      <div><dt>気圧</dt><dd>{fmt_num(w["pressure"])}hPa</dd></div>
      <div><dt>降水量</dt><dd>{fmt_num(w["precip"], 1)}mm</dd></div>
    </dl>
  </div>
  <div class="card">
    <h3 class="card-title">降水確率（今〜12時間）</h3>
    <div class="strip">{''.join(strip_cells)}</div>
  </div>
  <div class="card">
    <h3 class="card-title">3日予報</h3>
    <div class="days">{''.join(days_cells)}</div>
  </div>
</section>''')

    # --- 馬場情報パネル（開催場のみ）
    panels = []
    for n in meeting:
        b = baba[n]
        w = weather.get(n)
        races = races_map.get(n, {}).get("races", [])
        race_rows = []
        for r in races:
            baba_val = b["turf"] if r["surface"] == "芝" else b["dirt"] if r["surface"] == "ダート" else ""
            wlabel, wnote = "", ""
            if w:
                target = None
                if r["time"]:
                    hh = r["time"].split(":")[0].zfill(2)
                    for h in w["hourly"]:
                        if h["time"][11:13] == hh and h["time"][:10] == f"{b['date'][:4]}-{b['date'][4:6]}-{b['date'][6:8]}":
                            target = h
                            break
                if target is not None and target["code"] is not None:
                    wlabel = wmo(target["code"])[0]
                else:
                    # 当日分で代替
                    for d in w["days"]:
                        if d["date"] == f"{b['date'][:4]}-{b['date'][4:6]}-{b['date'][6:8]}":
                            wlabel = d["label"]
                            wnote = "（当日）"
                            break
                    if not wlabel:
                        wlabel = w["label"]
                        wnote = "（当日）"
            dist = f"{r['distance']:,}m" if r.get("distance") else ""
            surf_dist = f"{esc(r['surface'])}{dist}" if r["surface"] else dist
            race_rows.append(
                '<div class="race-row">'
                f'<span class="race-no">{r["no"]}R</span>'
                f'<span class="race-time">{esc(r["time"])}</span>'
                f'<span class="race-name">{esc(r["name"])}</span>'
                f'<span class="race-course">{esc(surf_dist)}</span>'
                f'<span class="badge baba-badge">馬場 {esc(baba_val)}</span>'
                f'<span class="badge tenki-badge">天気 {esc(wlabel)}{esc(wnote)}</span>'
                '</div>')
        cushion = b.get("cushion") or {}
        moist = b.get("moist") or {}
        cushion_html = ""
        if cushion.get("value"):
            prev = ' <span class="prev-mark">前日測定</span>' if cushion.get("prev_day") else ""
            cushion_html = (f'<div class="baba-row"><span class="baba-key">クッション値</span>'
                            f'<span class="baba-val">{esc(cushion["value"])}</span>'
                            f'<span class="baba-time">（{esc(cushion.get("time", ""))}測定）{prev}</span></div>')
        moist_html = ""
        if moist.get("turf_goal") or moist.get("dirt_goal"):
            prev = ' <span class="prev-mark">前日測定</span>' if moist.get("prev_day") else ""
            moist_html = (
                '<div class="baba-row moist"><span class="baba-key">含水率</span>'
                '<span class="baba-val">'
                f'芝 ゴール前 {esc(moist.get("turf_goal", ""))}%／4コーナー {esc(moist.get("turf_4c", ""))}%<br>'
                f'ダート ゴール前 {esc(moist.get("dirt_goal", ""))}%／4コーナー {esc(moist.get("dirt_4c", ""))}%'
                f'</span><span class="baba-time">（{esc(moist.get("time", ""))}測定）{prev}</span></div>')
        stale_note = ""
        if n in status.get("races_stale_courses", []):
            stale_note = '<p class="stale-note">レース情報の取得に失敗したため、前回取得したレース情報を表示しています</p>'
        panels.append(f'''
<article class="card baba-panel" data-panel="{esc(n)}">
  <div class="baba-head">
    <h3>{esc(b["heading"])}</h3>
    <div class="baba-date">{esc(b["date_label"])}</div>
  </div>
  <div class="baba-row"><span class="baba-key">天候</span><span class="baba-val">{esc(b["weather"])}</span>
    <span class="baba-time">（{esc(b["cond_time"])}）</span></div>
  <div class="baba-row"><span class="baba-key">芝</span><span class="baba-val strong">{esc(b["turf"])}</span>
    <span class="baba-key">ダート</span><span class="baba-val strong">{esc(b["dirt"])}</span></div>
  {cushion_html}
  {moist_html}
  {stale_note}
  <div class="races">{''.join(race_rows) if race_rows else '<p class="muted">レース情報は未掲載です。</p>'}</div>
</article>''')

    # --- 全場の現在天気
    rows = []
    for n in COURSE_NAMES:
        w = weather.get(n)
        if not w:
            rows.append(f'<button type="button" class="wx-row" data-course="{esc(n)}">'
                        f'<span class="wx-name">{esc(n)}</span><span class="muted">未取得</span></button>')
            continue
        rows.append(
            f'<button type="button" class="wx-row" data-course="{esc(n)}">'
            f'<span class="wx-name">{esc(n)}</span>'
            f'<span class="wx-icon">{icon_svg(w["kind"], 26)}</span>'
            f'<span class="wx-label">{esc(w["label"])}</span>'
            f'<span class="wx-temp">{fmt_num(w["temp"])}°C</span>'
            f'<span class="wx-prob">{fmt_num(w["cur_prob"])}%</span>'
            '</button>')

    banner_html = "".join(f'<div class="banner">{esc(b)}</div>' for b in banners)
    generated = now.strftime("%Y年%m月%d日 %H:%M")

    return f'''<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>馬場日和｜JRA全10場の天気と馬場</title>
<style>
:root {{
  --bg:#eef2ee; --card:#fffefb; --text:#23282b; --sub:#68706f; --border:#dddcd2;
  --accent:#1f6f43; --sun:#ea7a08; --precip:#1d9fd8; --cloud:#1f6f43;
  --baba-badge:#2e7d46; --tenki-badge:#2b6cb0;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg:#0d1411; --card:#1e211e; --text:#e8ebe9; --sub:#9aa39e; --border:#3a3f3a;
    --accent:#4caf7d; --sun:#ffa02e; --precip:#4cc3f0; --cloud:#4caf7d;
    --baba-badge:#3d9e5f; --tenki-badge:#4a90c4;
  }}
}}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--text);
  font-family:-apple-system,BlinkMacSystemFont,"Hiragino Kaku Gothic ProN","Hiragino Sans","Noto Sans JP",sans-serif;
  font-size:15px; line-height:1.55; }}
.wrap {{ max-width:760px; margin:0 auto; padding:20px 14px 40px; }}
h1.title {{ font-family:'Hiragino Mincho ProN','Yu Mincho','YuMincho',serif;
  font-size:36px; font-weight:700; margin:6px 0 2px; }}
.subtitle {{ font-size:14px; color:var(--sub); margin:0 0 14px; }}
.meta-line {{ display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom:12px; }}
.fetch-times {{ font-size:12px; color:var(--sub); }}
button.refresh {{ font-size:13px; padding:6px 14px; border-radius:999px; border:1px solid var(--border);
  background:var(--card); color:var(--text); cursor:pointer; }}
.banner {{ background:#fdf3e3; color:#7a5200; border:1px solid #e8cf9a; border-radius:10px;
  padding:8px 12px; font-size:13px; margin-bottom:10px; }}
@media (prefers-color-scheme: dark) {{ .banner {{ background:#3a2f14; color:#f0d48a; border-color:#6b5518; }} }}
.chips {{ display:flex; flex-wrap:wrap; gap:8px; margin-bottom:16px; }}
.chip {{ font-size:14px; font-weight:500; padding:8px 14px; border-radius:999px;
  border:1px solid var(--border); background:var(--card); color:var(--text); cursor:pointer;
  display:inline-flex; align-items:center; gap:6px; }}
.chip.selected {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
.kaisai-badge {{ font-size:10px; font-weight:700; padding:2px 7px; border-radius:999px;
  background:#1f6f43; color:#fff; }}
.chip.selected .kaisai-badge {{ background:#fff; color:#1f6f43; }}
.card {{ background:var(--card); border:1px solid var(--border); border-radius:14px;
  padding:14px 16px; margin-bottom:12px; }}
.card-title {{ font-size:14px; margin:0 0 10px; color:var(--sub); font-weight:600; }}
.now-card .now-main {{ display:flex; align-items:center; gap:14px; }}
.now-label {{ font-size:15px; font-weight:600; }}
.now-temp {{ font-size:34px; font-weight:700; line-height:1.1; }}
.now-temp .unit {{ font-size:16px; }}
.now-grid {{ display:flex; flex-wrap:wrap; gap:8px 22px; margin:12px 0 0; }}
.now-grid div {{ display:flex; gap:6px; }}
.now-grid dt {{ color:var(--sub); font-size:13px; }}
.now-grid dd {{ margin:0; font-weight:600; font-size:14px; }}
.strip {{ display:flex; gap:4px; overflow-x:auto; }}
.strip-cell {{ flex:1 0 44px; text-align:center; }}
.strip-hour {{ font-size:11px; color:var(--sub); }}
.strip-temp {{ font-size:12px; font-weight:600; }}
.strip-bar-wrap {{ height:36px; display:flex; align-items:flex-end; justify-content:center; }}
.strip-bar {{ width:16px; background:var(--precip); border-radius:3px 3px 0 0; min-height:2px; }}
.strip-prob {{ font-size:11px; color:var(--sub); }}
.days {{ display:flex; gap:8px; }}
.day-cell {{ flex:1; text-align:center; border:1px solid var(--border); border-radius:10px; padding:8px 4px; }}
.day-date {{ font-size:12px; color:var(--sub); }}
.day-label {{ font-size:13px; font-weight:600; }}
.day-temp {{ font-size:13px; }}
.tmax {{ color:#c2502a; font-weight:700; }} .tmin {{ color:#2b6cb0; font-weight:700; }}
@media (prefers-color-scheme: dark) {{ .tmax {{ color:#ff9a70; }} .tmin {{ color:#7db8e8; }} }}
h2.section {{ font-size:17px; margin:20px 0 10px; }}
.baba-head h3 {{ margin:0; font-size:16px; }}
.baba-date {{ color:var(--sub); font-size:13px; }}
.baba-row {{ display:flex; gap:10px; align-items:baseline; flex-wrap:wrap; margin-top:8px; font-size:14px; }}
.baba-key {{ color:var(--sub); font-size:13px; min-width:3.2em; }}
.baba-val.strong {{ font-weight:700; font-size:16px; }}
.baba-time {{ color:var(--sub); font-size:12px; }}
.prev-mark {{ color:#b3541e; font-weight:700; }}
.stale-note {{ color:#b3541e; font-size:12px; }}
.races {{ margin-top:12px; border-top:1px solid var(--border); }}
.race-row {{ display:flex; align-items:center; gap:8px; flex-wrap:wrap;
  padding:7px 0; border-bottom:1px solid var(--border); font-size:13px; }}
.race-row:last-child {{ border-bottom:none; }}
.race-no {{ font-weight:700; min-width:2.4em; }}
.race-time {{ color:var(--sub); min-width:3.2em; }}
.race-name {{ font-weight:600; }}
.race-course {{ color:var(--sub); }}
.badge {{ font-size:11px; font-weight:700; padding:2px 8px; border-radius:999px; color:#fff; }}
.baba-badge {{ background:var(--baba-badge); }}
.tenki-badge {{ background:var(--tenki-badge); }}
.wx-list {{ display:flex; flex-direction:column; }}
.wx-row {{ display:flex; align-items:center; gap:10px; width:100%; text-align:left;
  background:none; border:none; border-bottom:1px solid var(--border); padding:9px 2px;
  font-size:14px; color:var(--text); cursor:pointer; }}
.wx-row:last-child {{ border-bottom:none; }}
.wx-name {{ font-weight:700; min-width:3em; }}
.wx-label {{ flex:1; }}
.wx-prob {{ font-weight:700; color:var(--precip); min-width:3em; text-align:right; }}
.note {{ font-size:12px; color:var(--sub); margin-top:8px; }}
footer {{ margin-top:22px; font-size:12px; color:var(--sub); }}
.muted {{ color:var(--sub); }}
</style>
</head>
<body>
<div class="wrap">
  <h1 class="title">馬場日和</h1>
  <p class="subtitle">JRA全10場の天気と馬場を、レースの朝の1画面に。</p>
  <div class="meta-line">
    <span class="fetch-times">{esc(fetch_line)}（{esc(generated)} 生成）</span>
    <button type="button" class="refresh" onclick="location.reload()">更新</button>
  </div>
  {banner_html}
  <nav class="chips" id="chips">{chips_html}</nav>
  <div id="details">
{''.join(detail_sections)}
  </div>
  <h2 class="section">馬場情報</h2>
  <div id="baba-panels">
{''.join(panels) if panels else '<div class="card"><p class="muted">開催場の馬場情報は未掲載です。</p></div>'}
  </div>
  <h2 class="section">全場の現在天気</h2>
  <div class="card">
    <div class="wx-list">{''.join(rows)}</div>
    <p class="note">右端は各場の現在の降水確率です。</p>
  </div>
  <footer>
    天気データ出典：Open-Meteo（CC BY 4.0）／馬場情報・レース情報出典：JRA公式サイト<br>
    このページは定期的に自動生成されるスナップショットです。
  </footer>
</div>
<script>
var DEFAULT_COURSE = {json.dumps(default_course)};
function selectCourse(name) {{
  document.querySelectorAll('.chip').forEach(function(c) {{
    c.classList.toggle('selected', c.dataset.course === name);
  }});
  document.querySelectorAll('.course-detail').forEach(function(s) {{
    s.hidden = s.dataset.detail !== name;
  }});
  var wrap = document.getElementById('baba-panels');
  var panel = wrap.querySelector('[data-panel="' + name + '"]');
  if (panel) {{ wrap.prepend(panel); }}
}}
document.querySelectorAll('[data-course]').forEach(function(el) {{
  el.addEventListener('click', function() {{ selectCourse(el.dataset.course); }});
}});
selectCourse(DEFAULT_COURSE);
</script>
</body>
</html>
'''


# ---------------------------------------------------------------- main
def main():
    state = load_state()
    status = {"weather_stale": False, "baba_stale": False, "races_stale_courses": []}
    now = now_jst()

    # --- 天気（独立取得）
    try:
        w = fetch_weather()
        if w:
            merged = dict(state["weather"]["courses"])
            merged.update(w)
            state["weather"]["courses"] = merged
            state["weather"]["fetched_at"] = iso(now)
        else:
            status["weather_stale"] = True
    except Exception as e:
        print(f"[warn] weather fetch failed: {e}", file=sys.stderr)
        status["weather_stale"] = True

    # --- kaisai_info
    kaisai = {}
    try:
        kaisai = fetch_kaisai_info()
    except Exception as e:
        print(f"[warn] kaisai_info failed: {e}", file=sys.stderr)

    # --- 馬場情報（静的ページ3枚＋断片2つ）
    baba_new = {}
    letters = {}
    pages_ok = 0
    for idx in ["index.html", "index2.html", "index3.html"]:
        time.sleep(0.4)
        try:
            text = fetch_bytes(f"{JRA_BABA_BASE}/{idx}", sjis=True)
            parsed = parse_baba_page(text)
            if parsed:
                baba_new[parsed["course"]] = parsed
                letters[parsed["course"]] = parsed["letter"]
                pages_ok += 1
        except Exception as e:
            print(f"[warn] baba page {idx} failed: {e}", file=sys.stderr)
    cushion_map, moist_map = {}, {}
    cb = int(time.time() * 1000)
    for kind, target in [("cushion", cushion_map), ("moist", moist_map)]:
        time.sleep(0.4)
        try:
            text = fetch_bytes(f"{JRA_BABA_BASE}/_data_{kind}.html?_={cb}", sjis=True)
            target.update(parse_fragment(text, kind))
        except Exception as e:
            print(f"[warn] fragment {kind} failed: {e}", file=sys.stderr)

    if baba_new:
        merged = dict(state["baba"]["courses"])
        for course, b in baba_new.items():
            entry = dict(b)
            # 静的見出しの日付以降で最も早い kaisai エントリを当日分として使う
            kin = None
            for e in kaisai.get(course, []):
                if e.get("kaisai_ymd", "") >= b["date"]:
                    kin = e
                    break
            if kin:
                k_ymd = kin.get("kaisai_ymd", "")
                if k_ymd and k_ymd >= b["date"]:
                    # 空値では上書きしない（翌日分など未発表のことがある）
                    if kin.get("weather"):
                        entry["weather"] = kin["weather"]
                    if kin.get("ba_s"):
                        entry["turf"] = kin["ba_s"]
                    if kin.get("ba_d"):
                        entry["dirt"] = kin["ba_d"]
                    kd = datetime.strptime(k_ymd, "%Y%m%d")
                    youbi = kin.get("youbi", "")
                    entry["cond_time"] = f"{kd.month}月{kd.day}日（{youbi}）現在"
                    if k_ymd > b["date"]:
                        entry["heading"] = f"第{kin.get('kai')}回{course}競馬第{kin.get('day')}日"
                        entry["date"] = k_ymd
                        entry["date_label"] = f"{kd.year}年{kd.month}月{kd.day}日（{youbi}）"
            # 断片（測定日つき）
            meeting_md = (int(entry["date"][4:6]), int(entry["date"][6:8]))
            cu = cushion_map.get(course)
            if cu:
                fd = frag_date(cu["time"])
                entry["cushion"] = {"value": cu["value"], "time": cu["time"],
                                    "prev_day": bool(fd and fd < meeting_md)}
            elif course in merged and "cushion" in merged[course]:
                entry["cushion"] = merged[course]["cushion"]
            mo = moist_map.get(course)
            if mo:
                fd = frag_date(mo["time"])
                entry["moist"] = {**mo, "prev_day": bool(fd and fd < meeting_md)}
            elif course in merged and "moist" in merged[course]:
                entry["moist"] = merged[course]["moist"]
            merged[course] = entry
        state["baba"]["courses"] = merged
        state["baba"]["fetched_at"] = iso(now)
        state["baba"]["total"] = len(baba_new)
    else:
        status["baba_stale"] = True

    # --- レース（場ごとに独立。対象日はマージ後の馬場情報の日付）
    for course in list(state["baba"]["courses"].keys()):
        target_date = state["baba"]["courses"][course].get("date", "")
        if not target_date:
            continue
        link = None
        for e in kaisai.get(course, []):
            if e.get("kaisai_ymd") == target_date and e.get("decided_link_para"):
                link = e["decided_link_para"]
                break
        if not link:
            try:
                link = find_race_list_cname(course, target_date)
            except Exception as e:
                print(f"[warn] race list select {course} failed: {e}", file=sys.stderr)
        if not link:
            if course in state["races"]["courses"]:
                status["races_stale_courses"].append(course)
            continue
        time.sleep(0.4)
        try:
            races = fetch_races_for(link)
            if races:
                state["races"]["courses"][course] = {
                    "fetched_at": iso(now), "date": target_date,
                    "races": races}
            elif course in state["races"]["courses"]:
                status["races_stale_courses"].append(course)
        except Exception as e:
            print(f"[warn] races {course} failed: {e}", file=sys.stderr)
            if course in state["races"]["courses"]:
                status["races_stale_courses"].append(course)

    save_state(state)
    html = render(state, status)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"generated {OUT_PATH} ({len(html)} bytes)")

    if os.environ.get("BABABIYORI_NO_PUBLISH"):
        print("publish skipped (BABABIYORI_NO_PUBLISH)")
        return
    publish()


def publish():
    def git(*args):
        return subprocess.run(["git", "-C", HERE] + list(args),
                              capture_output=True, text=True)
    git("add", "index.html", "generate.py", "README.md", ".gitignore")
    r = git("diff", "--cached", "--quiet")
    if r.returncode == 0:
        print("no changes to publish")
        return
    git("commit", "-m", f"snapshot {now_jst().strftime('%Y-%m-%d %H:%M')} JST")
    r = git("push", "origin", "main")
    if r.returncode != 0:
        print(f"[warn] git push failed: {r.stderr.strip()}", file=sys.stderr)
    else:
        print("published to GitHub Pages source")


if __name__ == "__main__":
    main()
