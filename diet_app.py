# diet_app.py  (version 52)  - run with:  streamlit run diet_app.py
# 6 pages: Home, Add Food, My Day, Progress, Workout, Profile. 
import csv
import glob
import hashlib
import base64
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import pandas as pd
import streamlit as st

TZ_HOURS = 5.5  # India time (IST). The cloud server runs on UTC, so we shift it.


def now_local():
    return datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=TZ_HOURS)


# Owner-only admin PIN. There is NO built-in PIN on purpose: the GitHub repo is
# public, so admin works ONLY when admin_pin is set in Streamlit Secrets.
ADMIN_PIN = ""
try:
    if "admin_pin" in st.secrets:
        ADMIN_PIN = str(st.secrets["admin_pin"]).strip()
except Exception:
    ADMIN_PIN = ""


_CM = None
_CM_TRIED = False


def name_exists(name):
    """True = this name already has an account, False = free.
    Raises when the check itself failed, so a failure is never read as free."""
    slug_ = make_slug(name)
    if not slug_:
        return False
    if supa_on():
        if db_load(slug_, "name") is not None:
            return True
        return db_load(slug_, "profile") is not None
    if os.path.exists(os.path.join(BASE_DIR, "diet_name_%s.json" % slug_)):
        return True
    return os.path.exists(os.path.join(BASE_DIR, "diet_profile_%s.json" % slug_))


def cookie_manager():
    """The cookie helper, or None when it is not installed or not usable."""
    global _CM, _CM_TRIED
    if _CM_TRIED:
        return _CM
    _CM_TRIED = True
    try:
        import extra_streamlit_components as stx
        _CM = stx.CookieManager(key="mu_cookie")
    except Exception:
        _CM = None
    return _CM


USER_COOKIE = "mu_user"
USER_COOKIE_DAYS = 3650


def cookie_user_get():
    """The name this device remembers, or "" when there is none."""
    cm = cookie_manager()
    if cm is None:
        return ""
    try:
        val = cm.get(cookie=USER_COOKIE)
    except Exception:
        return ""
    if isinstance(val, dict):
        val = val.get(USER_COOKIE) or val.get("value") or ""
    try:
        return clean_name(val or "")
    except Exception:
        return ""


def cookie_user_set(name):
    """Remember the name on this device. False when the browser refuses."""
    cm = cookie_manager()
    if cm is None:
        return False
    try:
        cm.set(USER_COOKIE, str(name), max_age=USER_COOKIE_DAYS * 24 * 3600, path="/")
        return True
    except Exception:
        pass
    try:
        cm.set(USER_COOKIE, str(name), path="/")
        return True
    except Exception:
        return False


def cookie_user_clear():
    cm = cookie_manager()
    if cm is None:
        return
    try:
        cm.delete(USER_COOKIE, path="/")
        return
    except Exception:
        pass
    try:
        cm.remove(USER_COOKIE)
    except Exception:
        pass


def claim_name(name):
    """True = the name is free and now yours, False = already taken.
    Raises when the check itself failed, so a failure is never read as free."""
    slug_ = make_slug(name)
    if supa_on():
        return db_create(slug_, "name", {"name": clean_name(name),
                                         "since": now_local().isoformat(timespec="seconds")})
    name_file = os.path.join(BASE_DIR, "diet_name_%s.json" % slug_)
    if os.path.exists(name_file):
        return False
    try:
        with open(name_file, "w", encoding="utf-8") as f:
            json.dump({"name": clean_name(name),
                       "since": now_local().isoformat(timespec="seconds")}, f)
        return True
    except Exception:
        return False


APP_NAME = "MuscleUp"   # <- change the app name here (one place only)
LOGO_FILE = "logo.png"  # put logo.png in the same folder as this file

def stat_card(label, value, sub=None, pct=None, container=None, show_ring=True):
    """Rounded stat card with an optional progress ring."""
    def _num(s):
        m = re.search(r"-?\d+(?:\.\d+)?", str(s))
        return float(m.group(0)) if m else None
    if pct is None and sub:
        mt = re.match(r"^(?:of|target|max)\s+(-?\d+(?:\.\d+)?)", str(sub))
        if mt:
            t = float(mt.group(1))
            v = _num(value)
            if v is not None and t > 0:
                pct = v / t
    ring = ""
    if show_ring and pct is not None:
        try:
            p = max(0.0, min(1.0, float(pct)))
        except Exception:
            p = 0.0
        ring = ("<div class='mu-ring' style='background:conic-gradient(#22c55e %.1fdeg,"
                "rgba(255,255,255,.07) 0)'><span>%d%%</span></div>" % (360.0 * p, round(p * 100)))
    html = ("<div class='mu-card'>" + ring +
            "<div class='mu-lbl'>%s</div><div class='mu-val'>%s</div>" % (label, value) +
            ("<div class='mu-sub'>%s</div>" % sub if sub else "") + "</div>")
    (container or st).markdown(html, unsafe_allow_html=True)


def mu_hero(greeting, date_line, quote):
    st.markdown(
        "<div class='mu-hero'><div class='mu-kick'>Today</div>"
        "<div class='mu-hello'>%s</div>"
        "<div class='mu-date'>%s</div></div>" % (greeting, date_line),
        unsafe_allow_html=True,
    )


_BANDS = {
    "Add Food": ("b1", "center 42%", "Search, pick a portion, log it"),
    "My Day": ("b2", "center 55%", "Everything you ate today"),
    "Workout": ("b1", "72% 45%", "Today's training"),
    "Progress": ("b2", "28% 45%", "Your numbers over time"),
    "Profile": ("b1", "center 62%", "Your details and targets"),
    "Set up": ("b2", "center 45%", "Four short steps, then you are in"),
}


def mu_band(title, sub=""):
    cls, pos, dsub = _BANDS.get(title, ("b1", "center", ""))
    sub = sub or dsub
    st.markdown(
        "<div class='mu-band %s' style='background-position:%s'>"
        "<div class='mu-bt'>%s</div>%s</div>"
        % (cls, pos, title, ("<div class='mu-bs'>%s</div>" % sub if sub else "")),
        unsafe_allow_html=True,
    )


def mu_home_cards(eaten, target, remaining, peaten, ptarget, bmi, bmi_lbl):
    kc = "%d" % round(eaten)
    tg = "%d" % round(target)
    lf = "%d" % (round(remaining) if remaining >= 0 else 0)
    pr = "%d g" % round(peaten)
    pt = "%d g" % round(ptarget)
    bm = "%.1f" % bmi
    pct = 0.0
    if target:
        pct = max(0.0, min(1.0, float(eaten) / float(target)))
    st.markdown(
        "<div class='mu-grid2'>"
        "<div class='mu-card acc-lime'><div class='mu-lbl'>Calories eaten</div>"
        "<div class='mu-val'>%s</div><div class='mu-hr'></div><div class='mu-sub'>of %s kcal</div>"
        "<div class='mu-bar'><i style='width:%.1f%%'></i></div></div>"
        "<div class='mu-card acc-white'><div class='mu-lbl'>Calories left</div>"
        "<div class='mu-val'>%s</div><div class='mu-hr'></div><div class='mu-sub'>of %s kcal</div></div>"
        "<div class='mu-card acc-green'><div class='mu-lbl'>Protein</div>"
        "<div class='mu-val'>%s</div><div class='mu-hr'></div><div class='mu-sub'>of %s</div></div>"
        "<div class='mu-card acc-white'><div class='mu-lbl'>BMI</div>"
        "<div class='mu-val'>%s</div><div class='mu-hr'></div><div class='mu-sub'>%s</div></div>"
        "</div>" % (kc, tg, pct * 100.0, lf, tg, pr, pt, bm, bmi_lbl),
        unsafe_allow_html=True,
    )


def mu_pill(text):
    st.markdown("<div class='mu-pill'>%s</div>" % text, unsafe_allow_html=True)


def ex_row(idx, name, detail):
    st.markdown(
        "<div class='mu-row'><span class='mu-idx'>%02d</span>"
        "<span class='mu-ex'>%s</span><span class='mu-det'>%s</span></div>" % (idx, name, detail),
        unsafe_allow_html=True,
    )


def mu_table(df):
    """Dark, phone-friendly table (replaces st.dataframe)."""
    try:
        html = df.to_html(index=False, border=0, escape=True)
    except Exception:
        st.text(df.to_string(index=False))
        return
    st.markdown("<div class='mu-tbl'>" + html + "</div>", unsafe_allow_html=True)


st.set_page_config(page_title=APP_NAME, page_icon="💪", layout="centered")

# ------------------------------------------------------------------- look

def _photo_url(name):
    """Return a CSS url() for a photo shipped next to diet_app.py, or none."""
    try:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
        with open(p, "rb") as f:
            return "url('data:image/jpeg;base64,%s')" % base64.b64encode(f.read()).decode()
    except Exception:
        return "none"


PHOTO_HOME = _photo_url("photo_home.jpg")
PHOTO_B1 = _photo_url("photo_band1.jpg")
PHOTO_B2 = _photo_url("photo_band2.jpg")

MU_CSS = """<style>@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root{ --bg:#0b0f14; --card:#141a22; --card2:#171f29; --line:rgba(255,255,255,.07); --txt:#eef2f7; --muted:#8b96a5; --green:#22c55e; --green2:#16a34a;
}
/* strip streamlit chrome */
#MainMenu, header[data-testid="stHeader"], footer, [data-testid="stToolbar"],
[data-testid="stDecoration"], [data-testid="stStatusWidget"], .stDeployButton,
[data-testid="stAppDeployButton"]{display:none !important;}
html, body, .stApp, [data-testid="stAppViewContainer"], .main{ background:var(--bg) !important; color:var(--txt); font-family:'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif !important;
}
*{font-family:'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif !important; -webkit-tap-highlight-color:transparent;}
[data-testid="stIconMaterial"], [data-testid="stIconMaterial"] *{font-family:'Material Symbols Rounded','Material Icons' !important; font-weight:400 !important; font-style:normal !important; letter-spacing:normal !important; text-transform:none !important; line-height:1 !important;}
.block-container{padding:14px 16px 120px !important; max-width:560px;}
[data-testid="stAppViewBlockContainer"]{padding-top:14px !important;}
[data-testid="stVerticalBlock"]{gap:.55rem;}
.stApp .block-container h1{font-size:28px !important; text-transform:none !important; color:#eef2f7 !important; font-weight:800 !important; letter-spacing:-0.02em !important; margin:2px 0 6px !important; color:var(--txt);}
.stApp .block-container h2{font-size:28px !important; font-weight:800 !important; letter-spacing:-0.02em !important; text-transform:none !important; color:#eef2f7 !important; margin:2px 0 8px !important;}
.stApp .block-container h3{font-size:13px !important; font-weight:700 !important; letter-spacing:.08em !important; text-transform:uppercase !important; color:#8b96a5 !important; margin:1rem 0 .35rem !important;}
p, .stMarkdown, label{font-size:15px; color:var(--txt);}
[data-testid="stCaptionContainer"] p, .stCaption p{font-size:13px !important; color:var(--muted) !important;}
hr{border:0; border-top:1px solid var(--line); margin:.6rem 0;}
/* top bar */
.mu-top{display:flex; align-items:center; gap:10px; padding:6px 2px 10px;}
.mu-top .mu-name{font-size:19px; font-weight:800; letter-spacing:-0.03em; color:var(--txt);}
.mu-top .mu-streak{margin-left:auto; background:rgba(34,197,94,.10); color:var(--green); border:1px solid rgba(34,197,94,.22); border-radius:999px; padding:5px 11px; font-size:12px; font-weight:600;}
.mu-brand{display:flex; align-items:center; justify-content:center; gap:10px; margin:18px 0 6px;}
.mu-brand .mu-name{font-size:26px; font-weight:800; letter-spacing:-0.03em; color:var(--txt);}
/* hero */
.mu-hero{margin:2px 0 12px; position:relative; overflow:hidden; border-radius:22px; padding:20px 18px; background:linear-gradient(150deg,#163a27 0%,#101a20 52%,#0c1116 100%); border:1px solid rgba(34,197,94,.20); box-shadow:0 22px 44px -28px rgba(34,197,94,.55);}
.mu-hero:after{content:""; position:absolute; width:230px; height:230px; right:-80px; top:-100px; border-radius:50%; background:radial-gradient(circle, rgba(34,197,94,.38), transparent 68%);}
.mu-hero .mu-hello{font-size:26px; font-weight:800; letter-spacing:-0.03em; line-height:1.15; color:#f4f8f5;}
.mu-hero .mu-quote{margin-top:14px; padding-top:12px; border-top:1px solid rgba(255,255,255,.10); font-size:13px; color:#a9c4b3; line-height:1.4;}
.mu-hero .mu-date{margin-top:6px; font-size:13px; color:#9fb3a8; font-weight:500;}
/* slim quote pill */
.mu-pill{display:block; margin:0 0 4px; background:rgba(34,197,94,.07); border:1px solid rgba(34,197,94,.16); border-radius:999px; padding:10px 16px; color:#a9c4b3; font-size:13px; line-height:1.35;}
[data-testid="stHeading"] p, [data-testid="stHeading"] h2, [data-testid="stHeading"] h3,
[data-testid="stHeadingWithActionElements"] p{font-size:12px !important; font-weight:700 !important; letter-spacing:.09em !important; text-transform:uppercase !important; color:#8b96a5 !important; margin:0 !important;}
/* cards */
.mu-card{background:var(--card); border:1px solid var(--line); border-radius:20px; padding:16px; box-shadow:0 18px 34px -30px rgba(0,0,0,.9); position:relative; overflow:hidden;}
.mu-card .mu-lbl{font-size:13px; color:var(--muted); font-weight:600; letter-spacing:.01em;}
.mu-card .mu-val{font-size:34px; font-weight:800; letter-spacing:-0.03em; margin-top:4px; font-variant-numeric:tabular-nums; color:var(--txt); line-height:1.05;}
.mu-card .mu-sub{font-size:12px; color:var(--muted); margin-top:4px;}
.mu-ring{position:absolute; right:12px; top:12px; width:46px; height:46px; border-radius:50%; display:grid; place-items:center;}
.mu-ring:before{content:""; position:absolute; inset:5px; border-radius:50%; background:var(--card);}
.mu-ring span{position:relative; font-size:11px; font-weight:700; color:var(--txt); font-variant-numeric:tabular-nums;}
/* buttons */
.stButton>button, .stDownloadButton>button{width:100%; border-radius:14px; padding:13px 16px; font-size:15px; font-weight:700; border:1px solid var(--line); background:var(--card2); color:var(--txt); box-shadow:none; transition:none;}
.stButton>button:hover{border-color:rgba(34,197,94,.35); color:var(--txt);}
.stButton>button[kind="primary"], .stFormSubmitButton>button{background:linear-gradient(180deg,#2ee06a,#16a34a); color:#04170b; border:0; box-shadow:0 12px 26px -14px rgba(34,197,94,.85);}
.stButton>button p{font-size:15px !important; font-weight:700 !important;}
/* inputs */
div[data-testid="stTextInput"] input, div[data-testid="stNumberInput"] input,
div[data-testid="stTextArea"] textarea{background:var(--card) !important; color:var(--txt) !important; border:1px solid var(--line) !important; border-radius:14px !important; padding:12px 14px !important; font-size:15px !important;}
div[data-testid="stTextInput"] > div, div[data-testid="stNumberInput"] > div,
div[data-testid="stTextArea"] > div{border:0 !important; background:transparent !important;}
div[data-testid="stNumberInput"] button{background:var(--card2) !important; color:var(--txt) !important; border-color:var(--line) !important;}
div[data-baseweb="select"] > div{background:var(--card) !important; border:1px solid var(--line) !important; border-radius:14px !important; min-height:48px;}
div[data-baseweb="select"] div[role="button"]{background:transparent !important; color:var(--txt) !important;}
div[data-baseweb="popover"] ul, div[data-baseweb="menu"]{background:var(--card2) !important;}
li[role="option"]{background:var(--card2) !important; color:var(--txt) !important;}
li[role="option"]:hover{background:#1f2833 !important;}
[data-testid="stMultiSelect"] [data-baseweb="tag"]{background:rgba(34,197,94,.16) !important; border:1px solid rgba(34,197,94,.35) !important; border-radius:10px !important;}
[data-testid="stMultiSelect"] [data-baseweb="tag"] *{color:#7ff0a6 !important; background:transparent !important;}
[data-testid="stCheckbox"] [data-baseweb="checkbox"] > div:first-child,
[data-testid="stCheckbox"] [data-baseweb="checkbox"] div[role="checkbox"]{ background:var(--card) !important; border-color:var(--line) !important; border-radius:7px !important;}
/* alerts */
[data-testid="stAlert"], div[data-baseweb="notification"]{background:rgba(34,197,94,.06) !important; border:1px solid rgba(34,197,94,.16) !important; border-radius:16px !important; color:#c6dccd !important; box-shadow:none !important;}
[data-testid="stAlert"] p{color:#c6dccd !important; font-size:13px !important;}
[data-testid="stAlert"]{padding:10px 14px !important; border-radius:14px !important; box-shadow:none !important;}
[data-testid="stAlert"]>div{background:transparent !important; border:0 !important; gap:0 !important;}
[data-testid="stAlert"]{min-height:0 !important;}
[data-testid="stAlertContainer"],[data-testid^="stAlertContent"]{padding:0 !important;}
[data-testid="stAlert"] > div{padding:10px 14px !important;}
[data-testid="stAlert"] svg{display:none !important;}
/* progress */
[data-testid="stProgress"] div[role="progressbar"], .stProgress div[role="progressbar"]{ background:rgba(255,255,255,.07) !important; border-radius:999px !important; height:8px !important;}
[data-testid="stProgress"] div[role="progressbar"] > div,
.stProgress div[role="progressbar"] > div{background:rgba(255,255,255,.07) !important; border-radius:999px !important;}
[data-testid="stProgress"] div[role="progressbar"] > div > div,
.stProgress div[role="progressbar"] > div > div{background:linear-gradient(90deg,#16a34a,#2ee06a) !important; border-radius:999px !important;}
.stMainBlockContainer, [data-testid="stMainBlockContainer"]{padding-bottom:120px !important;}
.mu-row{display:flex; align-items:center; gap:10px; background:var(--card); border:1px solid var(--line); border-radius:14px; padding:13px 14px; margin-bottom:8px;}
.mu-row .mu-idx{font-size:11px; color:#6b7684; font-weight:700; min-width:18px; font-variant-numeric:tabular-nums;}
.mu-row .mu-ex{font-size:16px; font-weight:600; color:var(--txt); flex:1; min-width:0; line-height:1.25;}
.mu-row .mu-det{font-size:13px; color:var(--muted); white-space:nowrap; font-variant-numeric:tabular-nums;}
/* tables */
.mu-tbl{width:100%; overflow-x:auto; border-radius:18px; border:1px solid var(--line); background:var(--card); -webkit-overflow-scrolling:touch;}
.mu-tbl table{width:100%; border-collapse:collapse; font-size:13.5px; color:var(--txt); table-layout:auto;}
.mu-tbl thead th{background:transparent; color:var(--muted); font-weight:600; text-align:left; padding:11px 10px; white-space:normal; border-bottom:1px solid var(--line); font-size:11px; text-transform:uppercase; letter-spacing:.04em;}
.mu-tbl tbody td{padding:11px 10px; border-bottom:1px solid rgba(255,255,255,.05); white-space:normal; font-variant-numeric:tabular-nums; line-height:1.3;}
.mu-tbl tbody tr:last-child td{border-bottom:0;}
/* charts */
[data-testid="stVegaLiteChart"]{background:var(--card); border:1px solid var(--line); border-radius:18px; padding:8px 8px 2px; box-sizing:border-box; overflow:visible;}
[data-testid="stVegaLiteChart"] svg{background:transparent !important; max-width:100% !important; overflow:visible !important;}
[data-testid="stVegaLiteChart"] svg text{fill:var(--muted) !important;}
[data-testid="stVegaLiteChart"] svg line{stroke:rgba(255,255,255,.06) !important;}
/* expander */
[data-testid="stExpander"] details{background:var(--card) !important; border:1px solid var(--line) !important; border-radius:16px !important; overflow:hidden;}
[data-testid="stExpander"] summary{background:transparent !important; color:var(--txt) !important; font-size:14px !important; font-weight:600 !important; display:flex !important; align-items:center !important; gap:8px !important; padding:12px 14px !important;}
[data-testid="stExpander"] summary p, [data-testid="stExpander"] summary span{ font-size:14px !important; font-weight:600 !important; line-height:1.2 !important; margin:0 !important; color:#eef2f7 !important; white-space:normal !important;}
[data-testid="stExpander"] summary:hover{color:var(--green) !important;}
/* columns */
[data-testid="stHorizontalBlock"]{flex-wrap:nowrap !important; gap:10px !important;}
[data-testid="stHorizontalBlock"]>div{min-width:0 !important;}
/* floating tab bar */
.st-key-mu_nav{position:fixed; left:50%; transform:translateX(-50%); width:min(calc(100% - 24px), 620px); bottom:12px; z-index:9999; background:rgba(17,22,29,.78); backdrop-filter:blur(18px) saturate(140%); -webkit-backdrop-filter:blur(18px) saturate(140%); border:1px solid rgba(255,255,255,.08); border-radius:22px; padding:6px 6px calc(6px + env(safe-area-inset-bottom)); box-shadow:0 24px 50px -20px rgba(0,0,0,.9);}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]{gap:0 !important; flex-wrap:nowrap !important; align-items:stretch !important;}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div{width:auto !important; flex:1 1 0 !important; min-width:0 !important;}
.st-key-mu_nav .stButton>button{background:transparent !important; border:0 !important; box-shadow:none !important; min-height:52px; padding:6px 0 4px; color:#78838f; font-size:10px; line-height:1.1; border-radius:16px; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:4px;}
.st-key-mu_nav .stButton>button p{font-size:10px !important; font-weight:600 !important; letter-spacing:.01em; color:inherit !important;}
.st-key-mu_nav .stButton>button:before{content:""; width:24px; height:24px; display:block; background-color:currentColor; -webkit-mask-repeat:no-repeat; mask-repeat:no-repeat; -webkit-mask-position:center; mask-position:center; -webkit-mask-size:24px 24px; mask-size:24px 24px;}
.st-key-mu_nav .stButton>button[kind="primary"]{color:var(--green) !important; background:rgba(34,197,94,.13) !important;}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(1) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 10.7 12 3l9 7.7 M5.6 9.4V21h12.8V9.4'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 10.7 12 3l9 7.7 M5.6 9.4V21h12.8V9.4'/%3E%3C/svg%3E");}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(2) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 5v14 M5 12h14'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 5v14 M5 12h14'/%3E%3C/svg%3E");}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(3) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M8 6h13 M8 12h13 M8 18h13 M3.6 6h.01 M3.6 12h.01 M3.6 18h.01'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M8 6h13 M8 12h13 M8 18h13 M3.6 6h.01 M3.6 12h.01 M3.6 18h.01'/%3E%3C/svg%3E");}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(4) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3.5 20.5h17 M7.5 17V10 M12 17V5.5 M16.5 17v-4.5'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3.5 20.5h17 M7.5 17V10 M12 17V5.5 M16.5 17v-4.5'/%3E%3C/svg%3E");}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(5) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4.2 9v6 M7.2 7v10 M16.8 7v10 M19.8 9v6 M7.2 12h9.6'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4.2 9v6 M7.2 7v10 M16.8 7v10 M19.8 9v6 M7.2 12h9.6'/%3E%3C/svg%3E");}
.st-key-mu_nav div[data-testid="stHorizontalBlock"]>div:nth-child(6) .stButton>button:before{-webkit-mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='8' r='3.6'/%3E%3Cpath d='M4.8 20.4c0-3.6 3.2-5.6 7.2-5.6s7.2 2 7.2 5.6'/%3E%3C/svg%3E");mask-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='8' r='3.6'/%3E%3Cpath d='M4.8 20.4c0-3.6 3.2-5.6 7.2-5.6s7.2 2 7.2 5.6'/%3E%3C/svg%3E");}
/* weekly plan rows */
.mu-plan{display:flex; flex-direction:column; gap:8px; margin:4px 0 6px;}
.mu-plan-row{display:flex; gap:12px; align-items:flex-start; background:var(--card); border:1px solid var(--line); border-radius:14px; padding:12px 14px;}
.mu-plan-row.mu-today{border-left:3px solid var(--green); padding-left:12px; background:linear-gradient(90deg, rgba(34,197,94,.10), rgba(34,197,94,0) 62%);}
.mu-plan-d{flex:0 0 86px; width:86px; font-size:14px; font-weight:700; color:var(--txt); line-height:1.3;}
.mu-plan-d span{display:block; margin-top:2px; font-size:10.5px; font-weight:600; letter-spacing:.06em; text-transform:uppercase; color:var(--muted);}
.mu-plan-ex{flex:1; font-size:12.5px; line-height:1.5; color:var(--muted);}</style>"""
st.markdown(MU_CSS, unsafe_allow_html=True)

V43_CSS = """<style>
:root{--bg:#0c0b0a; --card:rgba(20,22,26,.55); --card2:rgba(30,28,25,.72); --line:rgba(255,255,255,.10);
  --txt:#f7f2ec; --muted:#a89d92; --green:#8ee36b; --green2:#63c94a; --lime:#c9f56d;}
.stApp,[data-testid="stAppViewContainer"],.main{background:#0c0b0a !important;}
.block-container{padding:0 16px 190px !important;}
[data-testid="stAppViewBlockContainer"]{padding-top:0 !important;}
.mu-top{padding:12px 2px 10px !important;}
/* frosted cards */
.mu-card{background:rgba(20,22,26,.55) !important; -webkit-backdrop-filter:blur(18px) saturate(135%);
  backdrop-filter:blur(18px) saturate(135%); border:1px solid rgba(255,255,255,.12) !important;
  border-radius:22px !important; box-shadow:0 24px 48px -28px rgba(0,0,0,.95) !important; padding:16px 16px 15px !important;}
.mu-card .mu-lbl{font-size:11.5px; letter-spacing:.09em; text-transform:uppercase; color:#c0b5a9; font-weight:600;}
.mu-card .mu-val{font-size:34px; font-weight:800; letter-spacing:-.035em; margin-top:8px; color:#f7f2ec;}
.mu-card .mu-sub{font-size:12px; color:#a1978c; margin-top:8px;}
.mu-card.acc-lime .mu-val{color:#c9f56d;}
.mu-card.acc-green .mu-val{color:#8ee36b;}
.mu-card.acc-white .mu-val{color:#f7f2ec;}
.mu-hr{height:1px; background:rgba(255,255,255,.10); margin:11px 0 0;}
.mu-card .mu-bar{position:absolute; left:0; right:0; bottom:0; height:3px; background:rgba(255,255,255,.07);}
.mu-card .mu-bar i{display:block; height:100%; background:linear-gradient(90deg,#c9f56d,#63c94a);}
/* photo hero */
.mu-hero{margin:0 -16px 0 !important; padding:0 20px 78px !important; height:410px; border-radius:0 0 30px 30px !important;
  border:0 !important; box-shadow:none !important; display:flex; flex-direction:column; justify-content:flex-end;
  background-image:linear-gradient(180deg, rgba(12,11,10,.20) 0%, rgba(12,11,10,.34) 36%, rgba(12,11,10,.88) 74%, rgba(12,11,10,.99) 100%), __HOME__ !important;
  background-size:cover !important; background-position:center 32% !important; background-repeat:no-repeat !important;}
.mu-hero:after{display:none !important;}
.mu-hero .mu-kick{font-size:10.5px; letter-spacing:.20em; text-transform:uppercase; color:#ffcfae; font-weight:700; margin-bottom:10px;}
.mu-hero .mu-hello{font-size:30px !important; font-weight:800 !important; letter-spacing:-.035em !important; line-height:1.08 !important; color:#fff !important;}
.mu-hero .mu-date{font-size:13px !important; color:rgba(255,255,255,.70) !important; margin-top:7px !important;}
.mu-auth{padding:58px 0 26px; text-align:center;}
.mu-auth .mu-brand{margin:0 0 34px;}
.mu-auth .a-h{font-size:30px; font-weight:800; letter-spacing:-.035em; line-height:1.08; color:#fff;}
.mu-auth .a-s{margin:12px auto 0; max-width:300px; font-size:13.5px; line-height:1.5; color:rgba(255,255,255,.58);}
.st-key-admin_link button{min-height:24px !important; height:24px !important; padding:0 10px !important; font-size:11px !important; line-height:1 !important; color:rgba(255,255,255,.22) !important; background:transparent !important; border:1px solid rgba(255,255,255,.07) !important; box-shadow:none !important;}
div.stButton>button:disabled{opacity:.34 !important; cursor:not-allowed !important; box-shadow:none !important;}
.pickline{display:flex; align-items:baseline; gap:10px; flex-wrap:wrap; margin:2px 0 10px;}
.pickline b{font-size:15px; font-weight:800; color:#c9f56d; letter-spacing:-.01em;}
.pickline span{font-size:12px; color:rgba(255,255,255,.45);}
[class*="st-key-exbox_"] [data-testid="stVerticalBlock"]{gap:.30rem !important;}
[class*="st-key-exbox_"] .stCheckbox label p{font-size:14px !important; font-weight:600 !important;}
[class*="st-key-exbox_"] [data-testid="stCaptionContainer"] p{font-size:11.5px !important;
  color:rgba(255,255,255,.42) !important; margin-top:-4px !important; line-height:1.3 !important;}
.ob-k{font-size:10.5px; letter-spacing:.20em; text-transform:uppercase; color:#c9f56d; font-weight:700;}
.ob-h{font-size:27px; font-weight:800; letter-spacing:-.035em; line-height:1.1; color:#fff; margin-top:8px; padding-bottom:18px;}
.mu-hero .mu-quote{display:none !important;}
.mu-grid2{display:grid; grid-template-columns:1fr 1fr; gap:12px; margin:-52px 0 0; position:relative; z-index:3;}
/* page band */
.mu-band{margin:0 -16px 12px; height:120px; border-radius:0 0 24px 24px; display:flex; flex-direction:column;
  justify-content:flex-end; padding:0 18px 15px; background-size:cover; background-repeat:no-repeat; position:relative; overflow:hidden;}
.mu-band.b1{background-image:linear-gradient(180deg, rgba(12,11,10,.34) 0%, rgba(12,11,10,.88) 100%), __B1__;}
.mu-band.b2{background-image:linear-gradient(180deg, rgba(12,11,10,.34) 0%, rgba(12,11,10,.88) 100%), __B2__;}
.mu-band .mu-bt{font-size:24px; font-weight:800; letter-spacing:-.03em; color:#fff; line-height:1.1;}
.mu-band .mu-bs{font-size:12px; color:rgba(255,255,255,.62); margin-top:4px;}
/* frosted containers */
.st-key-mu_progcard{background:rgba(20,22,26,.55); -webkit-backdrop-filter:blur(16px) saturate(130%); backdrop-filter:blur(16px) saturate(130%);
  border:1px solid rgba(255,255,255,.10); border-radius:22px; padding:14px 16px 16px; margin-top:4px;}
.st-key-mu_progcard h3{color:#c0b5a9 !important;}
[data-testid="stProgress"]>div>div{background:rgba(255,255,255,.09) !important;}
[data-testid="stProgress"]>div>div>div{background:linear-gradient(90deg,#c9f56d,#63c94a) !important;}
.mu-next{background:rgba(20,22,26,.55); -webkit-backdrop-filter:blur(18px) saturate(135%); backdrop-filter:blur(18px) saturate(135%); border:1px solid rgba(255,255,255,.12); border-radius:22px; padding:16px 16px 15px; margin-top:16px; box-shadow:0 24px 48px -28px rgba(0,0,0,.95);}
.mu-next .mu-nl{font-size:11px; letter-spacing:.14em; text-transform:uppercase; color:#c0b5a9; font-weight:700;}
.mu-next .mu-nt{font-size:26px; font-weight:800; letter-spacing:-.03em; color:#fff; margin-top:9px;}
.mu-next .mu-ns{font-size:12.5px; color:#a1978c; margin-top:7px;}
.mu-next .mu-nk{display:inline-block; font-size:10.5px; letter-spacing:.10em; text-transform:uppercase; font-weight:700; color:#c9f56d; margin-top:12px;}
</style>"""

V43_CSS = (V43_CSS.replace("__HOME__", PHOTO_HOME).replace("__B1__", PHOTO_B1).replace("__B2__", PHOTO_B2))
st.markdown(V43_CSS, unsafe_allow_html=True)



BRAND_SVG = (
    '<svg width="34" height="34" viewBox="0 0 24 24" aria-hidden="true">'
    '<rect x="2" y="9.5" width="2.5" height="5" rx="1" fill="#22c55e"/>'
    '<rect x="19.5" y="9.5" width="2.5" height="5" rx="1" fill="#22c55e"/>'
    '<rect x="5" y="7" width="2.5" height="10" rx="1" fill="#22c55e"/>'
    '<rect x="16.5" y="7" width="2.5" height="10" rx="1" fill="#22c55e"/>'
    '<rect x="8" y="10.75" width="8" height="2.5" rx="1.25" fill="#22c55e"/>'
    '</svg>'
)


def mu_brand():
    st.markdown('<div class="mu-brand">' + BRAND_SVG +
                '<span class="mu-name">%s</span></div>' % APP_NAME,
                unsafe_allow_html=True)


def mu_auth(title, sub):
    """Centred brand + headline for the two screens before the app opens."""
    st.markdown(
        '<div class="mu-auth"><div class="mu-brand">' + BRAND_SVG +
        '<span class="mu-name">%s</span></div>'
        '<div class="a-h">%s</div><div class="a-s">%s</div></div>' % (APP_NAME, title, sub),
        unsafe_allow_html=True,
    )



# ------------------------------------------------------------- splash screen
if "splash_done" not in st.session_state:
    st.session_state.splash_done = False

if not st.session_state.splash_done:
    st.markdown(
        "<style>.block-container{padding-top:18vh;}</style>",
        unsafe_allow_html=True,
    )
    splash = st.empty()
    with splash.container():
        logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), LOGO_FILE)
        shown = False
        try:
            if os.path.exists(logo_path):
                left, mid, right = st.columns([1, 2, 1])
                mid.image(logo_path, use_container_width=True)
                shown = True
        except Exception:
            shown = False
        if not shown:
            st.markdown(
                "<div style='text-align:center;padding:26px 0'><svg width='72' height='72' viewBox='0 0 24 24'>"
                "<rect x='2' y='9.5' width='2.5' height='5' rx='1' fill='#22c55e'/>"
                "<rect x='19.5' y='9.5' width='2.5' height='5' rx='1' fill='#22c55e'/>"
                "<rect x='5' y='7' width='2.5' height='10' rx='1' fill='#22c55e'/>"
                "<rect x='16.5' y='7' width='2.5' height='10' rx='1' fill='#22c55e'/>"
                "<rect x='8' y='10.75' width='8' height='2.5' rx='1.25' fill='#22c55e'/></svg></div>",
                unsafe_allow_html=True,
            )
        st.markdown(
            "<div style='text-align:center;font-size:40px;font-weight:800'>%s</div>" % APP_NAME,
            unsafe_allow_html=True,
        )
        st.markdown(
            "<div style='text-align:center;color:gray;margin-top:10px'>Loading...</div>",
            unsafe_allow_html=True,
        )
    time.sleep(2.7)
    splash.empty()
    st.session_state.splash_done = True

# ------------------------------------------------------------- food database
# name | kcal per 100g | protein per 100g | units (unit=grams) | aliases
FOOD_TEXT = """
Egg boiled|155|13|piece=50|egg,eggs,boiled egg,anda
Egg white|52|11|piece=33|egg whites
Omelette (1 egg)|154|11|piece=60|omelet,omlette
Egg bhurji|190|12|plate=150,cup=120|anda bhurji,scrambled egg
Egg curry|130|8|bowl=200,cup=200|anda curry
Chicken breast cooked|165|31|piece=120,plate=150|chicken breast,chicken
Chicken curry|150|14|bowl=200,cup=200,plate=250|chicken gravy
Chicken fry|250|22|piece=80,plate=150|fried chicken
Tandoori chicken|190|25|piece=120,plate=200|chicken tandoori
Chicken tikka|180|24|piece=30,plate=150|tikka
Grilled chicken|165|27|piece=100,plate=150|
Chicken leg piece|215|24|piece=100|chicken leg
Chicken 65|260|20|plate=150,piece=25|
Chicken biryani|180|9|plate=300,cup=180|biryani,chicken biriyani
Egg biryani|170|7|plate=300,cup=180|
Veg biryani|150|3.5|plate=300,cup=180|vegetable biryani
Mutton biryani|200|10|plate=300,cup=180|
Mutton curry|190|16|bowl=200,cup=200|mutton
Fish fry|230|20|piece=80,plate=150|fish
Fish curry|140|15|bowl=200,cup=200|
Prawns curry|120|14|bowl=200|prawn,shrimp
Rice cooked|130|2.7|plate=250,cup=160,bowl=200|white rice,rice,anna,annam
Brown rice cooked|112|2.3|plate=250,cup=160|
Curd rice|120|3.5|plate=250,cup=200|mosaranna,thayir sadam
Lemon rice|160|3|plate=250,cup=200|chitranna
Tomato rice|150|3|plate=250,cup=200|tomato bath
Bisibele bath|140|4|plate=250,cup=200|bisi bele bath
Vangi bath|160|3|plate=250,cup=200|
Pulao|150|3|plate=250,cup=180|pulav,pulaov
Jeera rice|150|3|plate=250,cup=180|
Fried rice veg|165|4|plate=300,cup=180|fried rice
Egg fried rice|180|6|plate=300,cup=180|
Chicken fried rice|185|8|plate=300,cup=180|
Khichdi|120|4|plate=250,bowl=200|
Pongal|140|4|plate=250,cup=200|ven pongal
Roti|297|9|piece=40|chapati,chapathi,phulka
Chapati with oil|330|8|piece=45|
Paratha plain|300|7|piece=80|
Aloo paratha|260|6|piece=110|
Paneer paratha|280|9|piece=110|
Naan|290|9|piece=90|
Butter naan|330|9|piece=100|
Puri|350|7|piece=30|poori
Bhatura|330|8|piece=80|
Dosa plain|168|4|piece=100|dose,dosai
Masala dosa|190|4|piece=180|
Egg dosa|190|8|piece=130|
Rava dosa|180|4|piece=100|
Set dosa|170|4|piece=60|
Neer dosa|130|2.5|piece=50|
Idli|130|4|piece=40|idly
Vada medu|260|8|piece=50|vade,medu vada
Upma|130|3|plate=200,cup=200|uppittu
Poha|130|3|plate=200,cup=180|avalakki
Uttapam|180|5|piece=120|
Ragi mudde|118|2.5|piece=150,ball=150|ragi ball,ragi balls,ragi
Ragi dosa|150|3.5|piece=90|
Ragi roti|180|4|piece=60|
Jowar roti|190|5|piece=50|jolada rotti
Akki roti|200|4|piece=70|
Dal cooked|110|7|bowl=200,cup=200,plate=250|dal tadka,toor dal,dhal,sambar dal
Dal fry|130|7|bowl=200,cup=200|
Moong dal cooked|105|7|bowl=200,cup=200|
Rajma curry|120|6|bowl=200,cup=200|rajma
Chole|140|7|bowl=200,cup=200|chana masala,chickpea curry
Sambar|60|3|bowl=200,cup=200|saaru
Rasam|30|1|bowl=200,cup=200|
Palak dal|100|6|bowl=200|
Sprouts|110|9|bowl=100,cup=100|moong sprouts
Boiled chana|164|9|cup=160,bowl=100|chickpeas,kala chana
Soya chunks cooked|135|16|cup=100,bowl=100|soya chunks,meal maker
Tofu|76|8|piece=100|
Paneer|265|18|piece=25,plate=100|cottage cheese
Paneer butter masala|200|9|bowl=200,cup=200|
Palak paneer|150|8|bowl=200|
Paneer tikka|230|14|piece=25,plate=150|
Paneer bhurji|240|14|plate=150|
Curd|60|3.5|cup=200,bowl=150|yogurt,dahi,mosaru
Greek yogurt|59|10|cup=170|
Buttermilk|40|2|glass=250,cup=250|chaas,majjige
Lassi sweet|100|3|glass=250|
Milk full fat|62|3.2|glass=250,cup=250|milk,haalu
Milk toned|58|3.1|glass=250,cup=250|
Milk skimmed|35|3.4|glass=250|
Cheese slice|300|20|piece=20|cheese
Butter|717|1|piece=10,tsp=5|
Ghee|900|0|tsp=5,spoon=5|
Whey protein|400|80|scoop=30|protein powder,whey,protein shake
Peanut butter|590|25|tbsp=16,spoon=16|
Banana|89|1.1|piece=120|kela,baale hannu
Apple|52|0.3|piece=180|
Orange|47|0.9|piece=130|
Mango|60|0.8|piece=200,cup=165|
Papaya|43|0.5|cup=145,bowl=150|
Watermelon|30|0.6|cup=150,piece=200|
Grapes|69|0.7|cup=150|
Pomegranate|83|1.7|piece=200,cup=170|
Guava|68|2.6|piece=150|
Pineapple|50|0.5|cup=165|
Muskmelon|34|0.8|cup=160|
Chikoo|83|0.4|piece=100|sapota
Pear|57|0.4|piece=180|
Kiwi|61|1.1|piece=75|
Dates|277|1.8|piece=8|khajur
Raisins|299|3|spoon=10|
Coconut fresh|354|3.3|piece=45|
Almonds|579|21|piece=1.2,spoon=10|badam
Cashew|553|18|piece=1.5|
Peanuts roasted|585|26|spoon=10,cup=146|groundnut,shenga
Walnuts|654|15|piece=5|
Pistachio|562|20|piece=0.8|
Sunflower seeds|584|21|spoon=10|
Chia seeds|486|17|spoon=12|
Oats cooked|71|2.5|bowl=250,cup=240|oats porridge
Oats dry|389|17|cup=80,spoon=10|
Cornflakes|357|7|cup=30,bowl=40|
Muesli|360|10|cup=50|
Bread white|265|9|piece=25,slice=25|
Bread brown|250|10|piece=28,slice=28|
Bread omelette|200|9|plate=150|
Sandwich veg|200|6|piece=150|
Sandwich grilled cheese|290|11|piece=150|
Peanut butter sandwich|300|11|piece=100|
Potato boiled|87|1.9|piece=100|aloo
Sweet potato|86|1.6|piece=130|
Aloo sabzi|120|2|bowl=200,cup=200|aloo curry
Aloo gobi|110|3|bowl=200|
Bhindi fry|110|2.5|bowl=150|ladies finger
Brinjal curry|100|2|bowl=200|baingan
Cabbage curry|70|2|bowl=150|
Beans palya|80|3|bowl=150|beans
Carrot|41|0.9|piece=70|
Cucumber|15|0.7|piece=200|
Tomato|18|0.9|piece=100|
Onion|40|1.1|piece=100|
Spinach cooked|23|3|cup=180|palak
Broccoli|34|2.8|cup=90|
Cauliflower|25|1.9|cup=100|
Green peas|81|5|cup=145|
Corn boiled|96|3.4|piece=150,cup=145|sweet corn
Mixed veg curry|90|3|bowl=200|
Mushroom curry|90|4|bowl=200|
Salad|25|1|plate=150,bowl=150|
Samosa|262|4|piece=60|
Kachori|350|6|piece=60|
Pakoda|300|6|plate=100,piece=20|bajji,bhajji
Vada pav|290|6|piece=120|
Pav bhaji|170|4|plate=300|
Pani puri|200|3|piece=20,plate=120|golgappa
Bhel puri|160|4|plate=150|
Sev puri|220|4|plate=150|
Dahi puri|180|4|plate=150|
Maggi noodles|430|9|packet=70,plate=250|noodles,maggie
Chowmein|160|4|plate=300|
Hakka noodles|165|4|plate=300|
Momos veg|160|5|piece=25,plate=150|
Momos chicken|190|9|piece=25,plate=150|
Spring roll|250|5|piece=80|
Gobi manchurian|200|4|plate=200|
Paneer roll|250|9|piece=180|
Chicken roll|240|11|piece=180|kathi roll
Egg roll|230|9|piece=170|
Burger veg|250|8|piece=160|
Burger chicken|260|14|piece=180|
Pizza slice|266|11|piece=110|pizza
French fries|312|3.4|plate=120,packet=100|fries
Chips|536|7|packet=30|lays,potato chips
Kurkure|520|6|packet=30|
Biscuits|450|7|piece=10,packet=60|
Marie biscuit|430|7|piece=7|
Cream biscuit|480|5|piece=12|
Rusk|407|10|piece=11|
Chocolate|540|7|piece=20,bar=40|
Dairy Milk bar|535|7|piece=25|
Ice cream|207|3.5|scoop=70,cup=100|
Gulab jamun|330|5|piece=40|
Jalebi|380|3|piece=30|
Rasgulla|186|4|piece=50|
Laddu|400|6|piece=40|
Mysore pak|500|6|piece=40|
Kheer|130|3.5|bowl=150,cup=150|payasam
Halwa|300|3|bowl=100|
Cake slice|370|5|piece=80|
Sugar|387|0|tsp=4,spoon=4|
Jaggery|383|0.4|piece=10|bella
Honey|304|0.3|tsp=7,spoon=7|
Tea with milk sugar|45|1.2|cup=150|chai,tea
Coffee with milk sugar|50|1.5|cup=150|coffee
Black coffee|2|0.1|cup=150|
Green tea|1|0|cup=150|
Cold coffee|80|2.5|glass=250|
Cola|42|0|glass=250,bottle=600,can=330|coke,pepsi,thums up
Fruit juice|50|0.5|glass=250|
Sugarcane juice|60|0.2|glass=250|
Coconut water|19|0.7|glass=250|tender coconut
Lemon juice sweet|45|0.1|glass=250|nimbu pani
Banana shake|90|3|glass=300|
Mango shake|95|2.5|glass=300|
Energy drink|45|0|can=250|
Beer|43|0.5|glass=330,bottle=650|
Tuna canned|116|26|piece=100|
Chicken sausage|200|14|piece=40|
Chicken keema|220|18|bowl=150|
Mutton keema|240|20|bowl=150|
Chicken soup|40|3|bowl=250|
Tomato soup|45|1|bowl=250|
Sweet corn soup|60|2|bowl=250|
Rice flakes chivda|450|8|bowl=50|
Murmura|380|7|cup=15,bowl=30|puffed rice
Makhana|347|10|cup=30,bowl=30|fox nuts
Khakhra|400|12|piece=20|
Thepla|290|8|piece=45|
Dhokla|160|6|piece=40|
Chicken shawarma|230|13|piece=200|shawarma
Appam|130|2|piece=60|
Puttu|150|3|piece=120|
Fish biryani|170|9|plate=300|
Kebab chicken|200|18|piece=40|seekh kebab
Curd with sugar|110|3.5|cup=200|
"""


def load_foods():
    foods = {}
    for line in FOOD_TEXT.strip().splitlines():
        parts = line.split("|")
        if len(parts) < 4:
            continue
        name = parts[0].strip()
        units = {}
        for u in parts[3].split(","):
            if "=" in u:
                k, v = u.split("=")
                units[k.strip()] = float(v)
        aliases = []
        if len(parts) > 4:
            aliases = [a.strip().lower() for a in parts[4].split(",") if a.strip()]
        foods[name] = {
            "kcal": float(parts[1]),
            "protein": float(parts[2]),
            "units": units,
            "aliases": aliases,
        }
    return foods


FOODS = load_foods()


# ------------------------------------------------------------ photo meal helper
PHOTO_MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
PHOTO_PROMPT = (
    "You are a nutrition helper for a student in India. Look at this photo of a meal. "
    "Many meals are Indian or hostel food: rice, dal, sambar, rasam, roti, chapati, paratha, idli, dosa, "
    "upma, poha, palya, curry, curd, egg, chicken, paneer, etc. "
    "List EACH visible food item separately and estimate the portion you can see on the plate or bowl. "
    "Reply with ONLY a JSON list, no other text. Each item must look exactly like: "
    '{"item": "plain food name", "grams": 150, "calories": 195, "protein": 4.0, "carbs": 42.0, "fat": 0.5} '
    "grams is the estimated weight of the portion (use ml for drinks as grams). "
    "calories, protein, carbs and fat are for that whole portion, not per 100 g. "
    "If the photo has no food, reply with []."
)


def photo_api_key():
    try:
        k = st.secrets["gemini_api_key"]
        k = str(k).strip()
        return k if k else ""
    except Exception:
        return ""


def _num(v, default=0.0):
    try:
        if isinstance(v, (int, float)):
            return float(v)
        m = re.search(r"-?\d+(?:\.\d+)?", str(v).replace(",", ""))
        return float(m.group(0)) if m else default
    except Exception:
        return default


def parse_meal_json(text):
    """Turn the AI reply into a clean list of items. Handles ```json fences and extra words."""
    if not text:
        return []
    t = str(text).strip()
    t = re.sub(r"```(?:json|JSON)?", "", t).strip()
    data = None
    for cand in (t, ):
        try:
            data = json.loads(cand)
            break
        except Exception:
            pass
    if data is None:
        a, b = t.find("["), t.rfind("]")
        if a != -1 and b > a:
            try:
                data = json.loads(t[a:b + 1])
            except Exception:
                data = None
    if data is None:
        a, b = t.find("{"), t.rfind("}")
        if a != -1 and b > a:
            try:
                data = json.loads(t[a:b + 1])
            except Exception:
                data = None
    if isinstance(data, dict):
        lst = None
        for k in ("items", "foods", "food_items", "meal", "result"):
            if isinstance(data.get(k), list):
                lst = data[k]
                break
        data = lst if lst is not None else [data]
    if not isinstance(data, list):
        return []
    out = []
    for d in data:
        if not isinstance(d, dict):
            continue
        name = d.get("item") or d.get("name") or d.get("food") or ""
        name = str(name).strip()
        if not name:
            continue
        grams = _num(d.get("grams", d.get("weight_g", d.get("quantity_g", 0))))
        if grams <= 0:
            continue
        grams = min(max(grams, 1.0), 3000.0)
        out.append({
            "item": name[:60],
            "grams": round(grams),
            "kcal": min(max(_num(d.get("calories", d.get("kcal", 0))), 0.0), 5000.0),
            "protein": min(max(_num(d.get("protein", d.get("protein_g", 0))), 0.0), 500.0),
            "carbs": min(max(_num(d.get("carbs", d.get("carbohydrates", d.get("carbs_g", 0)))), 0.0), 800.0),
            "fat": min(max(_num(d.get("fat", d.get("fat_g", 0))), 0.0), 500.0),
        })
    return out[:15]


def match_food_db(item):
    """Find the same food in our own list. Returns the food name or None."""
    q = re.sub(r"[^a-z0-9 ]", " ", str(item).lower()).strip()
    q = re.sub(r"\s+", " ", q)
    if not q:
        return None
    for n, f in FOODS.items():
        if q == n.lower() or q in f["aliases"]:
            return n
    best = None
    for n, f in FOODS.items():
        for key in [n.lower()] + list(f["aliases"]):
            if len(key) >= 4 and (key == q or (" " + key + " ") in (" " + q + " ")):
                if best is None or len(key) > best[0]:
                    best = (len(key), n)
    return best[1] if best else None


def photo_rows_from_items(items):
    """Add the food-list match and per-gram numbers to each AI item."""
    rows = []
    for it in items:
        m = match_food_db(it["item"])
        g = max(it["grams"], 1)
        if m:
            k100, p100 = FOODS[m]["kcal"], FOODS[m]["protein"]
            src = "Food list"
            name = m
        else:
            k100, p100 = it["kcal"] * 100.0 / g, it["protein"] * 100.0 / g
            src = "AI estimate"
            name = it["item"]
        rows.append({"name": name, "grams": g, "k100": k100, "p100": p100,
                     "c100": it["carbs"] * 100.0 / g, "f100": it["fat"] * 100.0 / g, "src": src})
    return rows


# ------------------------------------------------------------ big food database
DB_FILE = "foods_db.parquet"
DB_SOURCES = {"IFCT": "Indian Food Composition Tables 2017", "USDA": "USDA FoodData Central",
              "OFF-IN": "Open Food Facts (India)", "OFF": "Open Food Facts"}


@st.cache_resource(show_spinner=False)
def load_big_db():
    """Bundled food list. Tries foods_db.parquet, then foods_db.txt (same file, different name).
    Returns None if neither can be read."""
    here = os.path.dirname(os.path.abspath(__file__))
    for fname in (DB_FILE, "foods_db.txt", "foods_db.parq"):
        try:
            path = os.path.join(here, fname)
            if not os.path.exists(path):
                continue
            d = pd.read_parquet(path)
            if len(d) < 1 or "n" not in d.columns:
                continue
            d["n"] = d["n"].astype(str)
            d["u"] = d["u"].astype(str)
            d["s"] = d["s"].astype(str)
            d["_l"] = d["n"].str.lower()
            return d
        except Exception:
            continue
    return None


def parse_units(u):
    out = {}
    for part in str(u or "").split(","):
        if "=" in part:
            k, v = part.rsplit("=", 1)
            try:
                if k.strip() and float(v) > 0:
                    out[k.strip()] = float(v)
            except Exception:
                pass
    return out


def search_big_db(q, limit=60):
    """Fast search: every word typed must appear. Names that start with the text come first."""
    db = load_big_db()
    if db is None or not q:
        return []
    words = [w for w in re.split(r"\s+", q.lower().strip()) if w]
    if not words:
        return []
    low = db["_l"]
    mask = low.str.contains(words[0], regex=False)
    for w in words[1:]:
        mask &= low.str.contains(w, regex=False)
    idx = db.index[mask]
    if len(idx) == 0:
        return []
    starts = low.loc[idx].str.startswith(words[0]).to_numpy()
    first = [i for i, st_ in zip(idx, starts) if st_]
    rest = [i for i, st_ in zip(idx, starts) if not st_]
    take = (first + rest)[:limit]
    out = []
    for i in take:
        r = db.loc[i]
        out.append({"label": r["n"], "kcal": float(r["k"]), "protein": float(r["p"]),
                    "units": parse_units(r["u"]), "src": r["s"]})
    return out


def search_online(q):
    """Live search on Open Food Facts. Returns (list, error). Values are per 100 g."""
    hosts = ["world.openfoodfacts.org", "in.openfoodfacts.org"]
    err = "Could not reach the online food list. Check your internet and try again."
    for h in hosts:
        url = ("https://%s/cgi/search.pl?action=process&json=1&search_simple=1&page_size=25"
               "&fields=product_name,brands,nutriments,serving_quantity&search_terms=%s"
               % (h, urllib.parse.quote(q)))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "MuscleUpApp/1.0 (student diet app)"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                js = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504):
                err = "The online food list is busy right now. Please try again in a minute."
            continue
        except Exception:
            continue
        res = []
        seen = set()
        for p in js.get("products", []):
            nm = str(p.get("product_name") or "").strip()
            if not nm:
                continue
            nu = p.get("nutriments") or {}
            kc = nu.get("energy-kcal_100g")
            if kc is None and nu.get("energy_100g") is not None:
                kc = _num(nu.get("energy_100g")) / 4.184
            pr = nu.get("proteins_100g")
            if kc is None or pr is None:
                continue
            kc, pr = _num(kc), _num(pr)
            if not (0 <= kc <= 900 and 0 <= pr <= 100):
                continue
            br = str(p.get("brands") or "").split(",")[0].strip()
            label = nm[:70] if (not br or br.lower() in nm.lower()) else nm[:70] + " - " + br[:30]
            if label.lower() in seen:
                continue
            seen.add(label.lower())
            units = {}
            sq = _num(p.get("serving_quantity"), 0)
            if 3 <= sq <= 1500:
                units["serving"] = sq
            res.append({"label": label, "kcal": kc, "protein": pr, "units": units, "src": "Online"})
        return res, ""
    return [], err


def _http_detail(e):
    """Short text about a failed web call, for the small grey line."""
    try:
        raw = e.read().decode("utf-8", "ignore")
        msg = json.loads(raw).get("error", {}).get("message", "")
    except Exception:
        msg = ""
    return ("HTTP %s %s" % (getattr(e, "code", "?"), msg[:160])).strip()


def list_gemini_models(api_key):
    """Ask Google which models this key can use. Returns (names, detail). Flash models first."""
    url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200"
    req = urllib.request.Request(url, headers={"x-goog-api-key": api_key})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            js = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return [], _http_detail(e)
    except Exception as e:
        return [], "network: %s" % str(e)[:100]
    names = []
    for m in js.get("models", []):
        nm = str(m.get("name", "")).replace("models/", "")
        if "generateContent" in (m.get("supportedGenerationMethods") or []) and "flash" in nm:
            names.append(nm)

    def rank(nm):
        bad = any(w in nm for w in ("preview", "exp", "image", "tts", "audio", "live", "thinking", "native", "robotics", "computer"))
        ver = re.search(r"(\d+(?:\.\d+)?)", nm)
        v = float(ver.group(1)) if ver else 0.0
        return (1 if bad else 0, 1 if "lite" in nm else 0, 0 if "latest" in nm else 1, -v, nm)

    return sorted(set(names), key=rank), ""


def ask_gemini_photo(img_bytes, mime, api_key):
    """Returns (text, error). error is a short friendly sentence or ''.
    The real reason (HTTP code) is kept in st.session_state.photo_detail for a small grey line."""
    st.session_state.photo_detail = ""
    img_part = {"inline_data": {"mime_type": mime, "data": base64.b64encode(img_bytes).decode("ascii")}}

    def make_body(json_mode):
        gc = {"temperature": 0.2}
        if json_mode:
            gc["responseMimeType"] = "application/json"
        return json.dumps({"contents": [{"parts": [{"text": PHOTO_PROMPT}, img_part]}], "generationConfig": gc}).encode("utf-8")

    models = []
    try:
        custom = str(st.secrets["gemini_model"]).strip().replace("models/", "")
        if custom:
            models.append(custom)
    except Exception:
        pass
    found = st.session_state.get("gemini_models_found")
    if not found:
        found, ldetail = list_gemini_models(api_key)
        if found:
            st.session_state.gemini_models_found = found
        elif ldetail.startswith("HTTP 400") or ldetail.startswith("HTTP 403") or ldetail.startswith("HTTP 401"):
            st.session_state.photo_detail = "Model list: " + ldetail
            return "", "The AI key was not accepted. Please tell the app owner to check it."
        elif ldetail:
            st.session_state.photo_detail = "Model list: " + ldetail
    for m in list(found or []) + list(PHOTO_MODELS):
        if m not in models:
            models.append(m)
    last_err = "Could not read the photo. Please try again."
    details = []
    for m in models[:6]:
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % m
        for json_mode in (True, False):
            req = urllib.request.Request(url, data=make_body(json_mode), method="POST",
                                         headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    js = json.loads(resp.read().decode("utf-8"))
                parts = js["candidates"][0]["content"]["parts"]
                st.session_state.photo_detail = "Model used: %s" % m
                return "".join(p.get("text", "") for p in parts), ""
            except urllib.error.HTTPError as e:
                d = _http_detail(e)
                details.append("%s: %s" % (m, d))
                st.session_state.photo_detail = " | ".join(details)[-400:]
                if e.code == 404:
                    last_err = "The AI model was not found. Please tell the app owner."
                    break
                if e.code == 429:
                    return "", "The free AI limit is full for now. Please wait a minute and try again."
                if e.code == 400 and json_mode and ("mime" in d.lower() or "response" in d.lower() or "json" in d.lower()):
                    continue   # this model does not like JSON mode: try once without it
                if e.code in (400, 401, 403):
                    if "api key" in d.lower() or e.code in (401, 403):
                        return "", "The AI key was not accepted. Please tell the app owner to check it."
                    last_err = "The AI could not read this photo (%s). Try another photo." % e.code
                    break
                last_err = "The AI service had a problem (%s). Please try again." % e.code
                break
            except Exception as e:
                details.append("%s: network %s" % (m, str(e)[:80]))
                st.session_state.photo_detail = " | ".join(details)[-400:]
                last_err = "Could not reach the AI service. Check your internet and try again."
                break
    return "", last_err


# ------------------------------------------------------------ exercise list
# name | type (S = sets/reps/weight, C = cardio minutes) | aliases
EXERCISE_TEXT = """
Push-ups|S|pushup,pushups,push ups
Incline push-ups|S|
Diamond push-ups|S|
Pull-ups|S|pullup,pullups,pull ups,chin up
Chin-ups|S|chinup
Bench press|S|chest press,flat bench
Incline bench press|S|incline press
Dumbbell bench press|S|db press
Dumbbell fly|S|chest fly,fly
Cable crossover|S|cable fly
Chest dips|S|dips
Overhead shoulder press|S|shoulder press,military press,ohp
Dumbbell shoulder press|S|db shoulder press
Lateral raise|S|side raise
Front raise|S|
Rear delt fly|S|reverse fly
Shrugs|S|
Bicep curl|S|bicep curls,curls,dumbbell curl
Hammer curl|S|
Barbell curl|S|
Tricep pushdown|S|tricep,triceps
Skull crusher|S|
Overhead tricep extension|S|tricep extension
Tricep dips|S|bench dips
Lat pulldown|S|pulldown
Barbell row|S|bent over row,row
Seated cable row|S|cable row
Dumbbell row|S|one arm row
T-bar row|S|
Deadlift|S|
Romanian deadlift|S|rdl
Squats|S|squat,bodyweight squat
Barbell squat|S|back squat
Goblet squat|S|
Front squat|S|
Leg press|S|
Lunges|S|lunge,walking lunge
Bulgarian split squat|S|split squat
Leg extension|S|
Leg curl|S|hamstring curl
Hip thrust|S|glute bridge
Calf raise|S|calves
Plank|S|plank seconds
Crunches|S|crunch,sit ups,situps
Leg raises|S|
Russian twist|S|
Mountain climbers|S|
Burpees|S|
Running|C|run,jogging,jog
Walking|C|walk
Cycling|C|cycle,bicycle
Skipping rope|C|skipping,jump rope
Swimming|C|swim
Treadmill|C|
Stair climbing|C|stairs
HIIT|C|
Yoga|C|
Preacher curl|S|
Concentration curl|S|
Incline dumbbell curl|S|
Close-grip bench press|S|
Triceps kickback|S|
Decline push-ups|S|
Wide push-ups|S|
Pike push-ups|S|
Superman|S|
Table inverted row|S|
Underhand table row|S|
Towel row|S|
Towel curl|S|
Backpack curl|S|
Backpack hammer curl|S|
Backpack overhead extension|S|
Chair dips|S|
Wall sit|S|
Wall handstand hold|S|
Glute bridge|S|
Jump squats|S|
Arm circles|S|
Push-up to side plank|S|
"""


def load_exercises():
    ex = {}
    for line in EXERCISE_TEXT.strip().splitlines():
        p = line.split("|")
        if len(p) < 2:
            continue
        al = []
        if len(p) > 2:
            al = [a.strip().lower() for a in p[2].split(",") if a.strip()]
        ex[p[0].strip()] = {"cardio": p[1].strip() == "C", "aliases": al}
    return ex


EXERCISES = load_exercises()

# Body-part split, one muscle group per day (0 = Monday ... 6 = Sunday).
# Each exercise is marked "c" (big compound lift) or "i" (smaller / isolation lift).
SPLIT = [
    ("Chest", [("Bench press", "c"), ("Incline bench press", "c"), ("Dumbbell bench press", "c"), ("Dumbbell fly", "i"), ("Cable crossover", "i"), ("Push-ups", "i")]),
    ("Back", [("Pull-ups", "c"), ("Lat pulldown", "c"), ("Barbell row", "c"), ("Seated cable row", "i"), ("Dumbbell row", "i"), ("T-bar row", "i")]),
    ("Shoulders", [("Overhead shoulder press", "c"), ("Dumbbell shoulder press", "c"), ("Lateral raise", "i"), ("Front raise", "i"), ("Rear delt fly", "i"), ("Shrugs", "i")]),
    ("Biceps", [("Barbell curl", "c"), ("Bicep curl", "i"), ("Hammer curl", "i"), ("Incline dumbbell curl", "i"), ("Preacher curl", "i"), ("Concentration curl", "i")]),
    ("Triceps", [("Close-grip bench press", "c"), ("Skull crusher", "i"), ("Tricep pushdown", "i"), ("Overhead tricep extension", "i"), ("Tricep dips", "i"), ("Triceps kickback", "i")]),
    ("Legs", [("Barbell squat", "c"), ("Leg press", "c"), ("Romanian deadlift", "c"), ("Lunges", "i"), ("Leg extension", "i"), ("Leg curl", "i"), ("Calf raise", "i")]),
]
# Sets and reps by goal: (sets, reps) for "c" and for "i"
GOAL_SR = {
    "Build muscle": {"c": (4, 8), "i": (3, 12)},
    "Lose fat": {"c": (3, 12), "i": (3, 15)},
    "Stay same": {"c": (3, 10), "i": (3, 12)},
}


def build_plans():
    plans = {}
    for goal, sr in GOAL_SR.items():
        days = {}
        for d, (title, exs) in enumerate(SPLIT):
            items = [(nm, sr[kind][0], sr[kind][1]) for nm, kind in exs]
            if goal == "Lose fat":
                items.append(("Skipping rope", 1, 10))  # 10 minute cardio finisher
            days[d] = (title, items)
        days[6] = ("Rest day", [])
        plans[goal] = days
    return plans


PLAN_DAYS = build_plans()

GROUPS = [t for t, _ in SPLIT] + ["Cardio"]

# No-equipment (hostel room) versions: (exercise, sets, reps). Plank, wall sit and wall handstand are in seconds.
NOGYM = {
    "Chest": [("Push-ups", 4, 15), ("Wide push-ups", 3, 12), ("Decline push-ups", 3, 12), ("Incline push-ups", 3, 15), ("Diamond push-ups", 3, 10)],
    "Back": [("Table inverted row", 4, 10), ("Towel row", 3, 12), ("Superman", 3, 15), ("Plank", 3, 30)],
    "Shoulders": [("Pike push-ups", 4, 10), ("Push-up to side plank", 3, 10), ("Arm circles", 2, 20), ("Wall handstand hold", 3, 20)],
    "Biceps": [("Towel curl", 3, 15), ("Backpack curl", 4, 12), ("Backpack hammer curl", 3, 12), ("Underhand table row", 3, 10)],
    "Triceps": [("Chair dips", 4, 12), ("Diamond push-ups", 3, 10), ("Backpack overhead extension", 3, 12), ("Pike push-ups", 3, 10)],
    "Legs": [("Squats", 4, 20), ("Lunges", 3, 12), ("Jump squats", 3, 12), ("Wall sit", 3, 40), ("Glute bridge", 3, 15), ("Calf raise", 4, 20)],
}
TIMED = ("Plank", "Wall sit", "Wall handstand hold")

EX_GROUP = {}
for _t, _exs in SPLIT:
    for _n, _k in _exs:
        EX_GROUP.setdefault(_n, _t)
for _g, _lst in NOGYM.items():
    for _n, _a, _b in _lst:
        EX_GROUP.setdefault(_n, _g)
for _n, _a, _b in [("Running", 1, 20), ("Cycling", 1, 15), ("Skipping rope", 1, 10)]:
    EX_GROUP.setdefault(_n, "Cardio")
COMPOUND = set(n for _t, exs in SPLIT for n, k in exs if k == "c") | set(["Deadlift", "Squats", "Lunges", "Burpees", "Push-ups"])

CARDIO_GROUP = [("Running", 1, 20), ("Cycling", 1, 15), ("Skipping rope", 1, 10)]


def plan_for_groups(goal, groups, no_gym=False):
    """Exercises for the chosen muscle groups, group by group: list of (name, sets, reps, group)."""
    sr = GOAL_SR.get(goal, GOAL_SR["Stay same"])
    out = []
    for g in GROUPS:
        if g not in groups:
            continue
        if g == "Cardio":
            for nm, sn, rn in CARDIO_GROUP:
                out.append((nm, sn, rn, g))
        elif no_gym:
            for nm, sn, rn in NOGYM.get(g, []):
                out.append((nm, sn, rn, g))
        else:
            for title, exs in SPLIT:
                if title == g:
                    for nm, kind in exs:
                        out.append((nm, sr[kind][0], sr[kind][1], g))
    if goal == "Lose fat" and out and "Cardio" not in groups:
        out.append(("Skipping rope", 1, 10, "Cardio"))  # 10 minute cardio finisher
    return out
PLAN_TIPS = {
    "Build muscle": "Tip: One muscle group each day. Add a little weight when it feels easy. Eat enough protein and sleep 7-8 hours.",
    "Lose fat": "Tip: Same split with lighter weight, more reps and a 10 minute skipping finisher. Keep rests short and stay a bit under your calorie target.",
    "Stay same": "Tip: Keep it regular. Eat at your calorie target.",
}
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# Beginner starting weight as a fraction of body weight (kg per dumbbell for dumbbell lifts).
# Kept light on purpose. Exercises not listed here start at body weight (0 kg).
START_RATIO = {
    "Bench press": 0.4, "Incline bench press": 0.3, "Dumbbell bench press": 0.15, "Dumbbell fly": 0.06,
    "Cable crossover": 0.08, "Close-grip bench press": 0.3,
    "Overhead shoulder press": 0.25, "Dumbbell shoulder press": 0.1, "Lateral raise": 0.04,
    "Front raise": 0.05, "Rear delt fly": 0.04, "Shrugs": 0.15,
    "Bicep curl": 0.08, "Hammer curl": 0.08, "Barbell curl": 0.2, "Incline dumbbell curl": 0.06,
    "Preacher curl": 0.15, "Concentration curl": 0.07,
    "Tricep pushdown": 0.2, "Skull crusher": 0.15, "Overhead tricep extension": 0.1, "Triceps kickback": 0.04,
    "Lat pulldown": 0.5, "Barbell row": 0.35, "Seated cable row": 0.4, "Dumbbell row": 0.15, "T-bar row": 0.3,
    "Deadlift": 0.6, "Romanian deadlift": 0.4, "Barbell squat": 0.5, "Goblet squat": 0.2, "Front squat": 0.35,
    "Leg press": 1.0, "Leg extension": 0.3, "Leg curl": 0.25, "Hip thrust": 0.5, "Calf raise": 0.4,
    "Bulgarian split squat": 0.1,
}
# Big lower-body lifts go up by 5 kg, everything else by 2.5 kg
BIG_LIFTS = ("Barbell squat", "Leg press", "Deadlift", "Romanian deadlift", "Front squat", "Hip thrust")


def round_to_step(x, step=2.5):
    return max(0.0, round(x / step) * step)


def suggest_weight(name, body_kg, target_sets, target_reps, history, hold_dates=()):
    """Returns (kg, hint). history = list of past log rows (dicts) for all exercises."""
    start = round_to_step(START_RATIO.get(name, 0.0) * float(body_kg or 0))
    past = [r for r in history if r["exercise"] == name]
    if not past:
        if START_RATIO.get(name, 0.0) > 0:
            return start, "Starting weight for your body weight. Start light and keep good form."
        return 0.0, "Body weight exercise."
    last = max(past, key=lambda r: (r["date"], r["id"]))
    lw = float(last["weight"])
    if lw <= 0:
        if START_RATIO.get(name, 0.0) > 0:
            return start, "Starting weight for your body weight. Start light and keep good form."
        return 0.0, "Body weight exercise."
    inc = 5.0 if name in BIG_LIFTS else 2.5
    if last["sets"] >= target_sets and last["reps"] >= target_reps:
        if last["date"] in hold_dates:
            return lw, "Holding this weight (your last workout felt too hard)."
        return lw + inc, "+%g kg from last time (you hit your target)" % inc
    if last["reps"] < 0.7 * target_reps:
        return max(0.0, lw - 2.5), "-2.5 kg from last time (target felt too heavy)"
    return lw, "Same as last time. Hit all your reps first."


def day_plan(goal, weekday):
    plans = PLAN_DAYS.get(goal, PLAN_DAYS["Stay same"])
    return plans.get(weekday, ("Rest day", []))


# ------------------------------------------------------------ extras
MET = {"Running": 9.8, "Walking": 3.5, "Cycling": 7.5, "Skipping rope": 11.0, "Swimming": 8.0,
       "Treadmill": 8.0, "Stair climbing": 8.0, "HIIT": 10.0, "Yoga": 3.0}


def estimate_kcal(rows, body_kg):
    """Rough estimate only. Strength: about 5 kcal per set (7 for big lifts, adjusted by reps).
    Cardio: MET x body weight x hours."""
    total = 0.0
    bw = float(body_kg or 60)
    for r in rows:
        nm = r["exercise"]
        if nm in EXERCISES and EXERCISES[nm]["cardio"]:
            total += MET.get(nm, 6.0) * bw * (r["reps"] / 60.0)
        elif nm in TIMED:
            total += r["sets"] * 4.0
        else:
            base = 7.0 if nm in COMPOUND else 5.0
            factor = max(0.6, min(1.5, r["reps"] / 10.0))
            total += r["sets"] * base * factor
    return int(round(total))


TIPS = {
    "Push-ups": "Keep your body in one straight line. Chest goes down to a fist from the floor.",
    "Incline push-ups": "Hands on a high surface. Keep your body straight and lower your chest slowly.",
    "Diamond push-ups": "Hands close under your chest. Keep elbows near your body.",
    "Decline push-ups": "Feet on a low step. Keep your belly tight so your back does not sag.",
    "Wide push-ups": "Hands wider than shoulders. Lower slowly and keep your core tight.",
    "Pike push-ups": "Hips high. Lower the top of your head toward the floor, elbows out a little.",
    "Pull-ups": "Start from a full hang. Pull your chest up and do not swing.",
    "Chin-ups": "Palms face you. Pull your chin over the bar and lower slowly.",
    "Bench press": "Keep your back flat on the bench and feet on the floor. Lower the bar to mid chest.",
    "Incline bench press": "Shoulder blades back. Lower the bar to your upper chest and press up.",
    "Dumbbell bench press": "Lower the dumbbells to chest level with control. Do not bounce.",
    "Dumbbell fly": "Slight bend in your elbows. Open your arms wide, then squeeze together.",
    "Cable crossover": "Small bend in your elbows. Bring your hands together in front of your chest.",
    "Chest dips": "Lean forward a little and lower until your shoulders are level with your elbows.",
    "Close-grip bench press": "Hands shoulder width. Keep elbows close and lower to your lower chest.",
    "Overhead shoulder press": "Tight belly, do not arch your back. Press straight up over your head.",
    "Dumbbell shoulder press": "Press up and slightly in. Do not lock your elbows hard at the top.",
    "Lateral raise": "Light weight. Lift your arms to shoulder height, with a small bend in your elbows.",
    "Front raise": "Lift to shoulder height only. Do not swing your body.",
    "Rear delt fly": "Bend forward with a flat back. Open your arms and squeeze your shoulder blades.",
    "Shrugs": "Lift your shoulders straight up to your ears. Do not roll them.",
    "Bicep curl": "Keep your elbows at your sides. Do not swing your back.",
    "Hammer curl": "Palms face each other. Keep your elbows still and curl slowly.",
    "Barbell curl": "Elbows at your sides. Lift with your arms, not your back.",
    "Incline dumbbell curl": "Let your arms hang back, then curl up slowly with control.",
    "Preacher curl": "Upper arms flat on the pad. Do not drop the weight at the bottom.",
    "Concentration curl": "Elbow against your inner thigh. Curl slowly and squeeze at the top.",
    "Tricep pushdown": "Elbows stay at your sides. Push down until your arms are straight.",
    "Skull crusher": "Keep upper arms still. Lower the weight toward your forehead, use light weight.",
    "Overhead tricep extension": "Keep your elbows close to your head. Straighten your arms fully.",
    "Tricep dips": "Back close to the bench. Lower until your elbows are at 90 degrees.",
    "Chair dips": "Use a stable chair. Keep your back close to it and lower to 90 degrees.",
    "Triceps kickback": "Elbow high and still. Straighten your arm back and squeeze.",
    "Lat pulldown": "Pull the bar to your upper chest. Lean back a little and do not swing.",
    "Barbell row": "Bend forward with a flat back. Pull the bar to your belly.",
    "Seated cable row": "Sit tall. Pull the handle to your belly and squeeze your shoulder blades.",
    "Dumbbell row": "Flat back. Pull the dumbbell to your hip, elbow close to your body.",
    "T-bar row": "Flat back, chest up. Pull the handle to your chest.",
    "Table inverted row": "Lie under a sturdy table. Keep your body straight and pull your chest up to the edge.",
    "Underhand table row": "Same as table row, but palms face you. Pull your chest up, keep your body straight.",
    "Towel row": "Keep your body in one line and pull with your back, not your arms only.",
    "Superman": "Lie face down, lift arms and legs together. Hold 1 second and lower slowly.",
    "Towel curl": "Go slow. Push down with your foot and pull up with your arm.",
    "Backpack curl": "Elbows at your sides. Curl slowly and do not swing.",
    "Backpack hammer curl": "Keep your wrist straight and elbow close to your body.",
    "Backpack overhead extension": "Keep your elbows close to your head. Use a light bag at first.",
    "Deadlift": "Flat back, bar close to your legs. Push the floor away and stand tall. Start light.",
    "Romanian deadlift": "Soft knees. Push your hips back and keep your back flat.",
    "Squats": "Knees follow your toes. Chest up, go down as low as is comfortable.",
    "Barbell squat": "Chest up, knees follow your toes. Go down until your thighs are parallel. Start light.",
    "Goblet squat": "Hold the weight at your chest. Sit down between your knees.",
    "Front squat": "Elbows high, chest up. Sit straight down.",
    "Leg press": "Do not lock your knees. Lower slowly and keep your back on the seat.",
    "Lunges": "Take a long step. Lower your back knee toward the floor, front knee over your ankle.",
    "Bulgarian split squat": "Back foot on a bench. Lower straight down, keep your chest up.",
    "Leg extension": "Straighten your legs with control. Do not kick up fast.",
    "Leg curl": "Curl slowly. Do not lift your hips.",
    "Hip thrust": "Chin tucked, push through your heels and squeeze your glutes at the top.",
    "Glute bridge": "Push through your heels. Squeeze your glutes at the top.",
    "Calf raise": "Go all the way up on your toes and lower slowly.",
    "Jump squats": "Land softly with bent knees. Stop if your knees hurt.",
    "Wall sit": "Back flat on the wall, knees at 90 degrees. Breathe normally.",
    "Wall handstand hold": "Skip this if you are new. Never try it without a clear wall and space.",
    "Plank": "Body in a straight line. Tight belly. Do not let your hips drop.",
    "Crunches": "Lift your shoulders, not your neck. Breathe out as you come up.",
    "Leg raises": "Keep your lower back on the floor. Lower your legs slowly.",
    "Russian twist": "Lean back a little, keep your back straight and turn from your waist.",
    "Mountain climbers": "Hands under your shoulders, belly tight. Drive your knees fast.",
    "Burpees": "Move at a pace you can control. Land softly.",
    "Push-up to side plank": "Keep your body straight as you turn. Move slowly.",
    "Arm circles": "Small to big circles. Keep your shoulders relaxed.",
    "Cycling": "Keep a steady pace and sit tall. Drink water.",
    "Walking": "Walk fast enough to feel warm. Swing your arms.",
    "Swimming": "Smooth strokes, calm breathing. Do not push through pain.",
    "Treadmill": "Start slow, hold the rail only if needed, and keep your head up.",
    "Stair climbing": "Steady pace, full foot on each step. Slow down if you feel dizzy.",
    "HIIT": "Go hard for short bursts, then rest. Stop if you feel dizzy.",
    "Yoga": "Move slowly. Never force a stretch.",
    "Running": "Easy pace where you can still talk. Land softly.",
    "Skipping rope": "Small jumps on the balls of your feet. Keep your elbows close.",
}
GENERIC_TIP = "Move slowly, breathe, and keep your back straight."


# ------------------------------------------------------------ animations
# Pictures come from the free "free-exercise-db" project on GitHub (public domain, no sign-in).
# Each exercise has 2 pictures (start and end). We flip between them to make a small animation.
IMG_BASE = "https://raw.githubusercontent.com/yuhonas/free-exercise-db/main/exercises/"
GIF_IDS = {
    "Decline push-ups": "Decline_Push-Up",
    "Wide push-ups": "Push-Up_Wide",
    "Superman": "Superman",
    "Table inverted row": "Inverted_Row",
    "Underhand table row": "Inverted_Row",
    "Chair dips": "Bench_Dips",
    "Jump squats": "Freehand_Jump_Squat",
    "Arm circles": "Arm_Circles",
    "Push-up to side plank": "Push_Up_to_Side_Plank",
    "Preacher curl": "Preacher_Curl",
    "Concentration curl": "Concentration_Curls",
    "Incline dumbbell curl": "Incline_Dumbbell_Curl",
    "Close-grip bench press": "Close-Grip_Barbell_Bench_Press",
    "Triceps kickback": "Tricep_Dumbbell_Kickback",
    "Push-ups": "Pushups",
    "Incline push-ups": "Incline_Push-Up",
    "Pull-ups": "Pullups",
    "Chin-ups": "Chin-Up",
    "Bench press": "Barbell_Bench_Press_-_Medium_Grip",
    "Incline bench press": "Barbell_Incline_Bench_Press_-_Medium_Grip",
    "Dumbbell bench press": "Dumbbell_Bench_Press",
    "Dumbbell fly": "Dumbbell_Flyes",
    "Cable crossover": "Cable_Crossover",
    "Chest dips": "Dips_-_Chest_Version",
    "Overhead shoulder press": "Barbell_Shoulder_Press",
    "Dumbbell shoulder press": "Dumbbell_Shoulder_Press",
    "Lateral raise": "Side_Lateral_Raise",
    "Front raise": "Front_Dumbbell_Raise",
    "Rear delt fly": "Reverse_Flyes",
    "Shrugs": "Dumbbell_Shrug",
    "Bicep curl": "Dumbbell_Bicep_Curl",
    "Hammer curl": "Hammer_Curls",
    "Barbell curl": "Barbell_Curl",
    "Tricep pushdown": "Triceps_Pushdown",
    "Skull crusher": "EZ-Bar_Skullcrusher",
    "Overhead tricep extension": "Cable_Rope_Overhead_Triceps_Extension",
    "Tricep dips": "Bench_Dips",
    "Lat pulldown": "Wide-Grip_Lat_Pulldown",
    "Barbell row": "Bent_Over_Barbell_Row",
    "Seated cable row": "Seated_Cable_Rows",
    "Dumbbell row": "One-Arm_Dumbbell_Row",
    "T-bar row": "T-Bar_Row_with_Handle",
    "Deadlift": "Barbell_Deadlift",
    "Romanian deadlift": "Romanian_Deadlift",
    "Squats": "Bodyweight_Squat",
    "Barbell squat": "Barbell_Squat",
    "Goblet squat": "Goblet_Squat",
    "Front squat": "Front_Barbell_Squat",
    "Leg press": "Leg_Press",
    "Lunges": "Dumbbell_Lunges",
    "Bulgarian split squat": "Split_Squat_with_Dumbbells",
    "Leg extension": "Leg_Extensions",
    "Leg curl": "Lying_Leg_Curls",
    "Hip thrust": "Barbell_Hip_Thrust",
    "Calf raise": "Standing_Calf_Raises",
    "Plank": "Plank",
    "Crunches": "Crunches",
    "Leg raises": "Flat_Bench_Lying_Leg_Raise",
    "Russian twist": "Russian_Twist",
    "Mountain climbers": "Mountain_Climbers",
    "Running": "Running_Treadmill",
    "Walking": "Walking_Treadmill",
    "Cycling": "Bicycling",
    "Skipping rope": "Rope_Jumping",
    "Treadmill": "Jogging_Treadmill",
    "Stair climbing": "Stairmaster",
}

CUES = {
    "Pike push-ups": "Start in a push-up position, walk your feet in so your hips go up like an upside-down V. Bend your elbows to lower your head toward the floor, then push back up.",
    "Towel row": "Loop a towel around a sturdy door handle (door closed). Hold both ends, lean back with straight body, and pull your chest toward the door.",
    "Towel curl": "Sit or stand, put a towel under one foot and hold the ends. Pull up with your arm while your foot pushes down against it.",
    "Backpack curl": "Fill a backpack with books. Hold the strap or top handle, elbows at your sides, and curl it up to your shoulder.",
    "Backpack hammer curl": "Hold a packed backpack by its side handle with palms facing in. Curl it up with your elbow tucked in.",
    "Backpack overhead extension": "Hold a packed backpack with both hands behind your head. Straighten your arms overhead, then lower slowly.",
    "Wall sit": "Back flat on a wall, slide down until your knees are at 90 degrees. Hold. Keep your knees over your ankles.",
    "Wall handstand hold": "Optional and advanced. Only if you can do it safely: kick up against a wall and hold. Skip this if you are new to it.",
    "Glute bridge": "Lie on your back, knees bent, feet flat. Push through your heels to lift your hips, squeeze, then lower slowly.",
    "Diamond push-ups": "Hands close together under your chest, thumbs and fingers make a diamond. Lower your chest to your hands, then push up.",
    "Burpees": "Squat down, jump your feet back, do a push-up, jump your feet in, then jump up with arms overhead.",
    "Swimming": "Swim steady laps. Breathe calmly and keep a smooth rhythm.",
    "HIIT": "Go hard for 30 seconds (jumping jacks, high knees, fast feet), then rest 30 seconds. Repeat.",
    "Yoga": "Move slowly. Breathe in and out deeply. Do not force any stretch.",
}


def exercise_visual(name):
    """Show the two-picture animation, or a text cue if we have no picture."""
    gid = GIF_IDS.get(name)
    if gid:
        a = IMG_BASE + gid + "/0.jpg"
        b = IMG_BASE + gid + "/1.jpg"
        html = (
            "<style>"
            ".mu-anim{position:relative;max-width:340px;margin:0 auto 10px auto;border-radius:12px;overflow:hidden;background:#fff}"
            ".mu-anim img{width:100%;display:block}"
            ".mu-anim img.mu-b{position:absolute;top:0;left:0;opacity:0;animation:mu-flip 1.8s infinite}"
            "@keyframes mu-flip{0%,45%{opacity:0}50%,95%{opacity:1}100%{opacity:0}}"
            "</style>"
            "<div class='mu-anim'><img src='" + a + "' alt='start'><img class='mu-b' src='" + b + "' alt='end'></div>"
        )
        try:
            st.markdown(html, unsafe_allow_html=True)
            return
        except Exception:
            pass
    cue = CUES.get(name, "Keep your back straight, move slowly and breathe.")
    st.info("How to:"+ cue)


TIMER_HTML = """
<div id="mu" style="font-family:Arial,sans-serif;text-align:center;border-radius:14px;padding:12px;background:#1a1f2b;color:#fafafa">
  <div style="font-size:16px;font-weight:bold;margin-bottom:4px">__TITLE__</div>
  <div id="t" style="font-size:64px;font-weight:800;line-height:1.1">00:00</div>
  <div id="msg" style="min-height:22px;font-size:16px;margin:4px 0"></div>
  <div id="presets" style="margin:6px 0"></div>
  <div style="margin:6px 0">
    <input id="c" type="number" min="1" max="3600" placeholder="seconds" style="width:90px;font-size:16px;padding:6px;background:#0e1117;color:#fafafa;border:1px solid #555;border-radius:6px">
    <button id="setc" style="font-size:16px;padding:8px 12px;background:#2a3142;color:#fafafa;border:1px solid #555;border-radius:8px">Set</button>
  </div>
  <div>
    <button id="go" style="font-size:20px;padding:12px 22px;background:#22c55e;color:#06210f;border:0;border-radius:10px;font-weight:bold">▶ Start</button>
    <button id="rs"style="font-size:20px;padding:12px 16px;border:0;border-radius:10px;background:#2a3142;color:#fafafa"></button>
  </div>
</div>
<script>
var PRESETS = __PRESETS__;
var total = __DEFAULT__, left = total, endAt = 0, timer = null, ctx = null;
var $ = function(i){return document.getElementById(i);};
function fmt(s){var m=Math.floor(s/60), r=s%60; return (m<10?"0":"")+m+":"+(r<10?"0":"")+r;}
function show(){ $("t").textContent = fmt(left); }
function beep(f, d, when){
  try{
    var o=ctx.createOscillator(), g=ctx.createGain();
    o.frequency.value=f; o.connect(g); g.connect(ctx.destination);
    g.gain.value=0.4; o.start(ctx.currentTime+when); o.stop(ctx.currentTime+when+d);
  }catch(e){}
}
function done(){
  clearInterval(timer); timer=null; left=0; show();
  $("go").textContent="▶ Start";
  $("msg").textContent="⏰ Time is up!";
  $("mu").style.background="#7a1f1f";
  beep(880,0.25,0); beep(880,0.25,0.4); beep(1175,0.5,0.8);
  try{ if(navigator.vibrate) navigator.vibrate([300,150,300,150,600]); }catch(e){}
  setTimeout(function(){ $("mu").style.background="#1a1f2b"; }, 4000);
}
function tick(){
  left = Math.max(0, Math.round((endAt - Date.now())/1000));
  show();
  if(left<=0){ done(); }
}
function start(){
  if(!ctx){ try{ ctx = new (window.AudioContext||window.webkitAudioContext)(); }catch(e){} }
  if(ctx && ctx.resume){ try{ ctx.resume(); }catch(e){} }
  if(left<=0) left=total;
  endAt = Date.now() + left*1000;
  $("msg").textContent="";
  $("mu").style.background="#1a1f2b";
  $("go").textContent="⏸ Pause";
  clearInterval(timer); timer=setInterval(tick, 250); tick();
}
function pause(){ clearInterval(timer); timer=null; $("go").textContent="▶ Start"; }
function setTotal(n){ pause(); total=n; left=n; $("msg").textContent=""; $("mu").style.background="#1a1f2b"; show(); }
$("go").onclick=function(){ if(timer){ pause(); } else { start(); } };
$("rs").onclick=function(){ setTotal(total); };
$("setc").onclick=function(){ var v=parseInt($("c").value,10); if(v>0){ setTotal(v); } };
PRESETS.forEach(function(p){
  var b=document.createElement("button");
  b.textContent = p>=120 && p%60==0 ? (p/60)+" min" : p+" s";
  b.style.cssText="font-size:16px;padding:8px 12px;margin:3px;border-radius:8px;border:1px solid #555;background:#2a3142;color:#fafafa";
  b.onclick=function(){ setTotal(p); };
  $("presets").appendChild(b);
});
show();
</script>
"""


def timer_html(title, default_seconds, presets):
    presets = sorted(set(int(p) for p in presets if int(p) > 0))
    return (
        TIMER_HTML.replace("__TITLE__", title)
        .replace("__DEFAULT__", str(int(default_seconds)))
        .replace("__PRESETS__", json.dumps(presets))
    )


def show_timer(title, default_seconds, presets):
    """Timer runs in the browser (no page reloads). Beeps and vibrates when done."""
    html = timer_html(title, default_seconds, presets)
    try:
        if hasattr(st, "iframe"):
            st.iframe(html, height=310)
        else:
            import streamlit.components.v1 as components

            components.html(html, height=310)
    except Exception:
        st.info("Timer is not available here. Use your phone clock: %d seconds." % int(default_seconds))


# --------------------------------------------------------------- saving data
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------- online saving
# Your data lives in a free Supabase database, so it is still there after the
# app sleeps or is redeployed. Both values are read from Streamlit Secrets only;
# they are never written in this file (the GitHub repo is public).
SUPA_URL = ""
SUPA_KEY = ""
try:
    if "supabase_url" in st.secrets and "supabase_key" in st.secrets:
        SUPA_URL = str(st.secrets["supabase_url"]).strip().rstrip("/")
        SUPA_KEY = str(st.secrets["supabase_key"]).strip()
except Exception:
    SUPA_URL = ""
    SUPA_KEY = ""


def supa_on():
    return bool(SUPA_URL and SUPA_KEY and SUPA_URL.startswith("http"))


def _supa(method, path, body=None, prefer=None):
    """One REST call to the database. Raises on any problem."""
    url = SUPA_URL + "/rest/v1/" + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("apikey", SUPA_KEY)
    req.add_header("Authorization", "Bearer " + SUPA_KEY)
    req.add_header("Content-Type", "application/json")
    if prefer:
        req.add_header("Prefer", prefer)
    with urllib.request.urlopen(req, timeout=20) as r:
        txt = r.read().decode("utf-8")
    return json.loads(txt) if txt.strip() else None


def db_load(slug_, store):
    """The saved payload, or None when this person has no row yet.
    Raises when the read itself failed, so a failure is never read as empty data."""
    rows = _supa("GET", "muscleup_store?slug=eq.%s&store=eq.%s&select=payload"
                 % (urllib.parse.quote(str(slug_)), urllib.parse.quote(str(store))))
    if isinstance(rows, list) and rows:
        return rows[0].get("payload")
    return None


def db_save(slug_, store, payload):
    _supa("POST", "muscleup_store",
          body={"slug": str(slug_), "store": str(store), "payload": payload},
          prefer="return=minimal,resolution=merge-duplicates")


def db_create(slug_, store, payload):
    """Create only if the row does not exist. True = created, False = already there."""
    try:
        _supa("POST", "muscleup_store",
              body={"slug": str(slug_), "store": str(store), "payload": payload},
              prefer="return=minimal")
        return True
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return False
        raise


@st.cache_data(ttl=3000, show_spinner=False)
def _supa_ping():
    """One tiny read when the app starts. Keeps a free database from pausing."""
    try:
        _supa("GET", "muscleup_store?select=slug&limit=1")
        return True
    except Exception:
        return False


def _supa_note_fail(e):
    st.session_state.save_ok = False
    st.session_state.supa_err = "%s: %s" % (type(e).__name__, e)


SAVE_FAIL_TEXT = "Could not save online. Your change is NOT saved. Please check the internet and try again."

# Local files are an explicit OPT-IN for the owner's own laptop. On the cloud,
# missing or broken database secrets stop the app with a visible error instead
# of quietly saving to files that get wiped on the next restart.
LOCAL_MODE = False
try:
    if "local_mode" in st.secrets:
        LOCAL_MODE = str(st.secrets["local_mode"]).strip().lower() in ("1", "true", "yes", "on")
except Exception:
    LOCAL_MODE = False

if not supa_on() and not LOCAL_MODE:
    st.error("MuscleUp is not set up yet. The owner must add supabase_url and supabase_key in Streamlit Secrets.")
    st.stop()

if supa_on():
    _supa_ping()
# These three paths are set for the current user right after the "Who are you?" screen.
PROFILE_FILE = ""
LOG_FILE = ""
WEIGHT_FILE = ""
WORKOUT_FILE = ""
WATER_FILE = ""
RATING_FILE = ""
MEASURE_FILE = ""
WATER_TARGET = 8  # glasses per day
WORKOUT_COLS = ["id", "date", "time", "exercise", "sets", "reps", "weight"]
LOG_COLS = ["id", "date", "time", "food", "qty", "unit", "kcal", "protein"]

DEFAULT_PROFILE = {
    "age": 19,
    "gender": "Male",
    "height": 170,
    "weight": 60.0,
    "activity": "Moderate (exercise 3-5 days)",
    "goal": "Build muscle",
    "target_weight": 0.0,
    "start_weight": 0.0,
}
ACTIVITY = {
    "Low (little exercise)": 1.2,
    "Light (exercise 1-3 days)": 1.375,
    "Moderate (exercise 3-5 days)": 1.55,
    "High (exercise 6-7 days)": 1.725,
}
GOALS = {"Lose fat": -400, "Stay same": 0, "Build muscle": 300}
GOAL_PROTEIN = {"Lose fat": 1.8, "Stay same": 1.4, "Build muscle": 2.0}

if "save_ok" not in st.session_state:
    st.session_state.save_ok = True


def load_profile():
    prof = dict(DEFAULT_PROFILE)
    if supa_on():
        p = db_load(slug, "profile")  # raises if the read failed
        if isinstance(p, dict):
            prof.update(p)
        else:
            st.session_state.profile_missing = True  # no row yet: first use
    else:
        try:
            if os.path.exists(PROFILE_FILE):
                with open(PROFILE_FILE, "r", encoding="utf-8") as f:
                    prof.update(json.load(f))
        except Exception:
            pass
    if prof["activity"] not in ACTIVITY:
        prof["activity"] = DEFAULT_PROFILE["activity"]
    if prof["goal"] not in GOALS:
        prof["goal"] = DEFAULT_PROFILE["goal"]
    return prof

def save_profile(prof):
    if supa_on():
        try:
            db_save(slug, "profile", prof)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(PROFILE_FILE, "w", encoding="utf-8") as f:
            json.dump(prof, f)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

def load_log():
    rows = []
    if supa_on():
        d = db_load(slug, "log")  # raises if the read failed
        if isinstance(d, list):
            for r in d:
                try:
                    r["id"] = int(r["id"])
                    r["qty"] = float(r["qty"])
                    r["kcal"] = float(r["kcal"])
                    r["protein"] = float(r["protein"])
                    rows.append(r)
                except Exception:
                    pass
        return rows
    try:
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        r["id"] = int(r["id"])
                        r["qty"] = float(r["qty"])
                        r["kcal"] = float(r["kcal"])
                        r["protein"] = float(r["protein"])
                        rows.append(r)
                    except Exception:
                        pass
    except Exception:
        pass
    return rows

def save_log(rows):
    if supa_on():
        try:
            db_save(slug, "log", rows)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(LOG_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=LOG_COLS, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

def load_workout():
    rows = []
    if supa_on():
        d = db_load(slug, "workout")  # raises if the read failed
        if isinstance(d, list):
            for r in d:
                try:
                    r["id"] = int(r["id"])
                    r["sets"] = int(float(r["sets"]))
                    r["reps"] = int(float(r["reps"]))
                    r["weight"] = float(r["weight"])
                    rows.append(r)
                except Exception:
                    pass
        return rows
    try:
        if os.path.exists(WORKOUT_FILE):
            with open(WORKOUT_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        r["id"] = int(r["id"])
                        r["sets"] = int(float(r["sets"]))
                        r["reps"] = int(float(r["reps"]))
                        r["weight"] = float(r["weight"])
                        rows.append(r)
                    except Exception:
                        pass
    except Exception:
        pass
    return rows

def save_workout(rows):
    if supa_on():
        try:
            db_save(slug, "workout", rows)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(WORKOUT_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=WORKOUT_COLS, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(r)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

def load_water():
    water = {}
    if supa_on():
        d = db_load(slug, "water")  # raises if the read failed
        if isinstance(d, dict):
            for k, v in d.items():
                try:
                    water[str(k)] = int(float(v))
                except Exception:
                    pass
        return water
    try:
        if os.path.exists(WATER_FILE):
            with open(WATER_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        water[r["date"]] = int(float(r["glasses"]))
                    except Exception:
                        pass
    except Exception:
        pass
    return water

def save_water(water):
    if supa_on():
        try:
            db_save(slug, "water", water)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(WATER_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["date", "glasses"])
            w.writeheader()
            for k in sorted(water.keys()):
                w.writerow({"date": k, "glasses": water[k]})
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

def load_rating():
    rows = []
    if supa_on():
        d = db_load(slug, "rating")  # raises if the read failed
        if isinstance(d, list):
            for r in d:
                if r.get("date") and r.get("rating"):
                    rows.append({"date": r["date"], "rating": r["rating"], "groups": r.get("groups", "")})
        return rows
    try:
        if os.path.exists(RATING_FILE):
            with open(RATING_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    if r.get("date") and r.get("rating"):
                        rows.append({"date": r["date"], "rating": r["rating"], "groups": r.get("groups", "")})
    except Exception:
        pass
    return rows

def save_rating(rows):
    if supa_on():
        try:
            db_save(slug, "rating", rows)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(RATING_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["date", "rating", "groups"])
            w.writeheader()
            for r in rows:
                w.writerow(r)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

MEASURE_COLS = ["date", "chest", "waist", "arms"]


def load_measure():
    rows = []
    if supa_on():
        d = db_load(slug, "measure")  # raises if the read failed
        if isinstance(d, list):
            for r in d:
                try:
                    rows.append({"date": r["date"], "chest": float(r["chest"]),
                                 "waist": float(r["waist"]), "arms": float(r["arms"])})
                except Exception:
                    pass
        return rows
    try:
        if os.path.exists(MEASURE_FILE):
            with open(MEASURE_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        rows.append({"date": r["date"], "chest": float(r["chest"]),
                                     "waist": float(r["waist"]), "arms": float(r["arms"])})
                    except Exception:
                        pass
    except Exception:
        pass
    return rows

def save_measure(rows):
    if supa_on():
        try:
            db_save(slug, "measure", rows)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(MEASURE_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=MEASURE_COLS)
            w.writeheader()
            for r in rows:
                w.writerow(r)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

def load_weights():
    rows = []
    if supa_on():
        d = db_load(slug, "weights")  # raises if the read failed
        if isinstance(d, list):
            for r in d:
                try:
                    rows.append({"date": r["date"], "weight": float(r["weight"])})
                except Exception:
                    pass
        return rows
    try:
        if os.path.exists(WEIGHT_FILE):
            with open(WEIGHT_FILE, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    try:
                        rows.append({"date": r["date"], "weight": float(r["weight"])})
                    except Exception:
                        pass
    except Exception:
        pass
    return rows

def save_weights(rows):
    if supa_on():
        try:
            db_save(slug, "weights", rows)
            return True
        except Exception as e:
            _supa_note_fail(e)
            st.error(SAVE_FAIL_TEXT)
            return False
    try:
        with open(WEIGHT_FILE, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["date", "weight"])
            w.writeheader()
            for r in rows:
                w.writerow(r)
        return True
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not save to a file. Your change is NOT saved.")
        return False

# ------------------------------------------------------------ who are you?
def make_slug(name):
    out = ""
    for ch in str(name).strip().lower():
        out += ch if (ch.isascii() and ch.isalnum()) else "_"
    out = "_".join([p for p in out.split("_") if p])
    return out[:30]


def clean_name(name):
    return " ".join(str(name).strip().split())[:30]


def read_user_param():
    try:
        v = st.query_params.get("user", "")
        if isinstance(v, (list, tuple)):
            v = v[0] if v else ""
        return clean_name(v)
    except Exception:
        return ""


def write_user_param(name):
    try:
        if name:
            st.query_params["user"] = name
        elif "user" in st.query_params:
            del st.query_params["user"]
    except Exception:
        pass  # old Streamlit: person is remembered for this session only


def choose_user(name, remember=True):
    name = clean_name(name)
    if not make_slug(name):
        return False
    st.session_state.user = name
    st.session_state.auth_name = ""
    write_user_param(name)
    if remember:
        st.session_state.name_mem_fail = not cookie_user_set(name)
    return True


def switch_user():
    cookie_user_clear()
    st.session_state.user = ""
    st.session_state.auth_mode = ""
    st.session_state.pop("name_in", None)
    st.session_state.auth_name = ""
    st.session_state.loaded_slug = ""
    st.session_state.page = "Home"
    st.session_state.guide_started = False
    st.session_state.guide_idx = 0
    st.session_state.pop("mg_pick", None)
    write_user_param("")


def forget_name():
    st.session_state.auth_name = ""
    write_user_param("")


def rerun_app():
    st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()


if "user" not in st.session_state:
    st.session_state.user = ""
if "auth_name" not in st.session_state:
    st.session_state.auth_name = ""
if "loaded_slug" not in st.session_state:
    st.session_state.loaded_slug = ""
if "page" not in st.session_state:
    st.session_state.page = "Home"

# ------------------------------------------------------------------ admin (owner only, read-only)
def _read_dates(path):
    out = []
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8", newline="") as f:
                for r in csv.DictReader(f):
                    d = (r.get("date") or "").strip()
                    if len(d) == 10:
                        out.append(d)
    except Exception:
        pass
    return out


def admin_stats():
    slugs = set()
    for pat, pre in (("diet_profile_*.json", "diet_profile_"),
                     ("diet_log_*.csv", "diet_log_"), ("diet_workout_*.csv", "diet_workout_")):
        for p in glob.glob(os.path.join(BASE_DIR, pat)):
            b = os.path.basename(p)
            slugs.add(b[len(pre):-(5 if b.endswith(".json") else 4)])
    today = now_local().date()
    rows = []
    for sl in sorted(slugs):
        name = sl
        try:
            with open(os.path.join(BASE_DIR, "diet_profile_%s.json" % sl), "r", encoding="utf-8") as f:
                pr = json.load(f)
            if pr.get("name"):
                name = pr["name"]
        except Exception:
            pass
        food = _read_dates(os.path.join(BASE_DIR, "diet_log_%s.csv" % sl))
        work = _read_dates(os.path.join(BASE_DIR, "diet_workout_%s.csv" % sl))
        wt = _read_dates(os.path.join(BASE_DIR, "diet_weights_%s.csv" % sl))
        alld = set(food) | set(work) | set(wt)
        days = set(food) | set(work)
        day = today
        if day.strftime("%Y-%m-%d") not in days:
            day = day - timedelta(days=1)
        n = 0
        while day.strftime("%Y-%m-%d") in days and n < 3650:
            n += 1
            day = day - timedelta(days=1)
        rows.append({"Name": name, "Last active": max(alld) if alld else "-", "Streak (days)": n,
                     "Workout days": len(set(work)), "Workout entries": len(work),
                     "Days with food": len(set(food))})
    return rows


if st.session_state.get("admin_mode"):
    st.title("Admin")
    if not ADMIN_PIN:
        st.error("Admin is off. Set admin_pin in Streamlit Secrets to turn it on.")
        st.button("Back", key="admin_back_off", on_click=lambda: st.session_state.update(admin_mode=""))
        st.stop()
    if st.session_state.admin_mode == "ask":
        lock_path = os.path.join(BASE_DIR, "diet_adminlock.json")
        lk = {"fails": 0, "until": 0}
        try:
            with open(lock_path, "r", encoding="utf-8") as f:
                lk = json.load(f)
        except Exception:
            lk = st.session_state.get("admin_lock", lk)
        left = float(lk.get("until", 0)) - time.time()
        if left > 0:
            st.error("Too many tries. Please wait %d minutes." % (int(left // 60) + 1))
        else:
            ap = st.text_input("Admin PIN", type="password", max_chars=20, key="admin_pin_in")
            if st.button("Open admin", type="primary", use_container_width=True):
                if hmac.compare_digest(str(ap).encode("utf-8"), str(ADMIN_PIN).encode("utf-8")):
                    lk = {"fails": 0, "until": 0}
                    st.session_state.admin_mode = "ok"
                else:
                    lk["fails"] = int(lk.get("fails", 0)) + 1
                    if lk["fails"] >= 5:
                        lk = {"fails": 0, "until": time.time() + 900}
                    st.session_state.admin_lock = lk
                    st.session_state.admin_err = True
                try:
                    with open(lock_path, "w", encoding="utf-8") as f:
                        json.dump(lk, f)
                except Exception:
                    pass
                rerun_app()
            if st.session_state.pop("admin_err", False):
                st.error("Wrong PIN.")
        st.button("Back", key="admin_back", on_click=lambda: st.session_state.update(admin_mode=""))
        st.stop()
    # ---- the admin view: read only
    if supa_on():
        if st.session_state.get("save_ok", True):
            st.success("Online saving is ON (Supabase).")
        else:
            st.error("Online saving is ON, but the last save failed: %s" % st.session_state.get("supa_err", "unknown error"))
        st.caption("Data is saved in your own free Supabase database. It stays after the app sleeps.")
        if _supa_ping():
            st.caption("Database check: reachable.")
        else:
            st.caption("Database check: NOT reachable right now.")
    else:
        st.warning("Local files only (local_mode). Data on this server is wiped when it restarts.")
        arows = admin_stats()
        stat_card("Registered users", len(arows), None, None, st)
        st.caption("Read only. Shows who has files on this server.")
        if arows:
            mu_table(pd.DataFrame(arows))
    st.button("Close admin", key="admin_close", on_click=lambda: st.session_state.update(admin_mode=""))
    st.stop()

# ---------------------------------------------------------------- who is this
# Two choices: New user makes a name that nobody has, Old user opens a name that
# already exists. No PIN anywhere on this path.
if not st.session_state.user:
    _remembered = read_user_param() or cookie_user_get()
    if _remembered and make_slug(_remembered):
        choose_user(_remembered, remember=False)
    elif not st.session_state.get("cookie_pass") and not read_user_param():
        # the cookie helper needs one pass before it can hand back its value
        st.session_state.cookie_pass = True
        if cookie_manager() is not None:
            rerun_app()

if not st.session_state.user:
    _mode = st.session_state.get("auth_mode", "")
    if not _mode:
        mu_auth("Welcome", "Are you new here, or coming back?")
        if st.button("New user", use_container_width=True, type="primary", key="auth_new"):
            st.session_state.auth_mode = "new"
            st.session_state.pop("name_in", None)
            rerun_app()
        if st.button("Old user", use_container_width=True, key="auth_old"):
            st.session_state.auth_mode = "old"
            st.session_state.pop("name_in", None)
            rerun_app()
        st.caption("New user: make a name. Old user: open the name you already have.")
        st.button("\u00b7", key="admin_link", on_click=lambda: st.session_state.update(admin_mode="ask"))
        st.stop()
    _is_new = _mode == "new"
    mu_auth("New user" if _is_new else "Old user",
            "Type a name nobody here is using. If it is taken, pick another one."
            if _is_new else "Type the name you used before to open your data.")
    typed = st.text_input("Your name", max_chars=30, key="name_in", placeholder="Type your name",
                          label_visibility="collapsed")
    if st.button("Create my profile" if _is_new else "Open my data",
                 use_container_width=True, type="primary", key="name_go"):
        _nm = clean_name(typed)
        if not make_slug(_nm):
            st.error("Please type your name (letters or numbers).")
        else:
            try:
                if _is_new:
                    if name_exists(_nm):
                        _ok = False
                    else:
                        _ok = claim_name(_nm)
                else:
                    _ok = name_exists(_nm)
            except Exception as e:
                _supa_note_fail(e)
                st.error("Could not check that name right now. Please try again.")
                _ok = None
            if _ok:
                choose_user(_nm)
                rerun_app()
            elif _ok is False:
                if _is_new:
                    st.error("That name is already taken. Please pick another name.")
                else:
                    st.error("Invalid name. There is no profile with that name.")
    if st.button("Back", key="auth_back"):
        st.session_state.auth_mode = ""
        st.session_state.pop("name_in", None)
        rerun_app()
    st.button("\u00b7", key="admin_link", on_click=lambda: st.session_state.update(admin_mode="ask"))
    st.stop()

# a user is chosen: point the files at this user and load their data
slug = make_slug(st.session_state.user)
PROFILE_FILE = os.path.join(BASE_DIR, "diet_profile_%s.json" % slug)
LOG_FILE = os.path.join(BASE_DIR, "diet_log_%s.csv" % slug)
WEIGHT_FILE = os.path.join(BASE_DIR, "diet_weights_%s.csv" % slug)
WORKOUT_FILE = os.path.join(BASE_DIR, "diet_workout_%s.csv" % slug)
WATER_FILE = os.path.join(BASE_DIR, "diet_water_%s.csv" % slug)
MEASURE_FILE = os.path.join(BASE_DIR, "diet_measure_%s.csv" % slug)
RATING_FILE = os.path.join(BASE_DIR, "diet_rating_%s.csv" % slug)

if st.session_state.loaded_slug != slug:
    st.session_state.pop("profile_missing", None)
    try:
        st.session_state.weights = load_weights()
        st.session_state.profile = load_profile()
        st.session_state.log = load_log()
        st.session_state.workout = load_workout()
        st.session_state.water = load_water()
        st.session_state.measure = load_measure()
        st.session_state.ratings = load_rating()
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not load your saved data. Please refresh and try again.")
        st.stop()
    st.session_state.celebrated = False
    st.session_state.guide_started = False
    st.session_state.guide_idx = 0
    st.session_state.pop("mg_pick", None)
    st.session_state.loaded_slug = slug
    st.session_state.save_ok = True
    st.session_state.page = "Home"
    # first use: create the profile only when we know it is truly missing
    if supa_on():
        if st.session_state.pop("profile_missing", False):
            save_profile(st.session_state.profile)
    elif not os.path.exists(PROFILE_FILE):
        save_profile(st.session_state.profile)

# ------------------------------------------------------------ first time setup
# A new person answers four short steps once: gender, body type (with
# pictures), height and weight, then the rest. Anyone who already has a body
# type saved goes straight into the app and can still change it in Profile.
BODY_CAPTIONS = [
    ("Lean build", "Narrow shoulders, thin arms, hard to gain weight."),
    ("Average build", "Normal shoulders and arms, steady gains with regular training."),
    ("Heavier build", "Broad body, more body fat, gains come easily."),
]


def needs_onboarding():
    p = st.session_state.get("profile") or {}
    return not str(p.get("body_type", "") or "").strip()


BODY_IMAGES = {
    "Male|Lean build": (
        "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/"
        "2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wgARCAIVAZADASIAAhEBAxEB/8QA"
        "GwABAQADAQEBAAAAAAAAAAAAAAECAwQFBgf/xAAYAQEBAQEBAAAAAAAAAAAAAAAAAQMCBP/aAAwDAQACEAMQAAAB9+qSliVLKCUAFgoJRFEsoKmLKLFgCAoA"
        "JFLFEAlhQASZQyAAoRRKAAAAAA1mXg+f5Mvfq0JfqPb/ADn6mz3RZFEWICgAJYAAAAWgAWICggqxRKEUgDwfe8Rfm/qvH+mx3w4fY0r8Zj9D871x95K0ygBS"
        "BAWASiKIoiiKKlCqSollAsACUAABw92C/Pbe3ux35vM9jmXzeP6DgvPvDXzyyrFgUQAEUQAAAFKAAAAgpFilgAUgL5228We15vQ0c6OnyPo+8aO8wQAFSiKI"
        "KSoiwlBKq2WQAFABFhVEABQQF1+H7Mz1+d1fR8U65fo/G9Prjas7zABAAVAsUiywFShLC2WQFUSUUAAAAUjHVZt040mzHLPW685z3w7N87zu/md8dbn3RkAE"
        "BUoELFEoQpKihBVBAUAAABMtCSrSWCykBJRhkE17ec72rdLFJAAASgBCkWLQKICgFEWFlgKOXp47M89ORtBFBYMcoMMtZhr07Dp6+HuWCAQFJUABQRLDIAKK"
        "SygEWCygJhz7cKx5OvgPRz5txmkLcaXEMebb564+jxd6Tt5NxsECLQAAhRFEWFSgLUJYKoASygGri9Dg5728Pp+enVnMu+aVICY5Ymni7+ddXZp6c9Of0fO9"
        "PrkLySoCgFAAUliUQCigBKAJRKGvk6Nee0nN6V5589eemeVxJlIGNxNevIuecmO2j0/P9DrmVO8gKlAWhAoBLFogEKWUJQAABOTEx9HF7Xkev3nx5S6cWypA"
        "TG4GvKF3YbJnrjt1WOqGmIKsqALKAoWJQLLFICgAAAAednq24+jm9XyfT0y03DLvjKyIsGOOWJjhlgvbp3ac9MWvLnruGuIAJQoFAFgKLAAAAAAAHl7MGO+r"
        "0+Lr1y15SdcUgXESww1b8F7eHr5M+8NvP2zvoGmAKBQgqyxVAAssAAAgAqwAHBq38ue3TtxaZZLLzFDHKGMzhMM8DbpznGnF6nj+3LR3mCAUCwUWkFBRAAIK"
        "QAKABx83byZ7dPy/u/Gd5+3l4c6597P5yn0M8Ae7PCp7WryUfS+x8f8AYc9+Z7nkevKlneawUCwlAstAILkIAAWUikgUADn5d+jjd8T9j8kmErTHFRLjYUpj"
        "ljHpfWfPe3nvp9Xx/Y64DrJBaAVAAWpbIsMhKKJRKAIligAcvF6vk8bdXxnu+LZzE7yRjGOWWs2wLhngfQ+38173G+j2fK9a8JZ1msFCFWggKWIWS5AUQAAK"
        "CWASwc3TT5r5v6T5ydXGzrmSSPV4vd804WOQxsOr6n4v7edd2aXkBZUAooBRQRKlylAIChQIlLBICgfIeN9p8kaCVjhnvj6fzfovPPk7s1iWD675v7E65RFi"
        "KKFiygFAABkFKSAAAAixQiAYZj5jDszx9Gh0aZfe0dGjfzeZz9GzD1eZ36Ozrj1Br50sWkSpVCxQAoAAXJSAqUiURYAASUsEAeFv17cfTzJ0J6uGbbz+Lu17"
        "MPTzdWjo659Ia+cFABAqgUAAAMwAEoSgEAlECxYDXHkZ43H083q+V6/XHSNMfN5uvmy3x2sD2Rr5wUECllFgqUAUVKMggEWCoVAAligJRNG/RHGTD08no8PX"
        "1x3jXHg0btWPo3c3VynsDbzAoWCrKIAsLQLKEGaEqCoLFIsAEAFEGvYjybjlj6NXRzdl57Rth5uO7Rh6durYvPojXELBQAAAUABbLDJYgAAKCAJYoIlEC+bN"
        "+jHbm9DzfVs3k0y4+bp58tst2jts3jTILAFlABQFKIUSxMgoIAAABAACKCaObv4M9eP1/K9csTvPn5evnz1x9Hh7+ubDvhYSgUCgUlFBAVKRZQFBAAAIsCwS"
        "wAef6HHxpo7ebLnvpGuOjXZju7OXq0yiuuZaRVJQWUABQQFAqkigABKIoiiKMVixRjx9vFx1jZjzr3Vlrhw4rjvn1c3VpjGV6mNtSLFLAEFWLEKEpYsMggKo"
        "SiEpFEKsAlEWHJr044+jp16+q89NrTHiTmy9HR2eb19cdY0yASkiiAUAACiKBQAAAAABLFAAa9iNOzKAVrx3JcM6SCgAQAFAUQFBCiWBZQAAAABKIsUAACKJ"
        "RIACkUBZUAlAFBKlAIChQQAABBVEgEBRQQFQQCwUBRAVBKAAJQAr/8QALxAAAQMCAwcEAgIDAQAAAAAAAQACAwQRITFQBRASICIyMxMjMEEVQiQ0FENgcP/a"
        "AAgBAQABBQL/ALpzgwS7RJT6mezKqWNUteHjTJHiOOorJZRwuXC5GxQu07PqvU0zaj7Nga+R8dJGF/jx8L6GIiogMZpHcNRpe1B/H2fim2WKepbOEQvWaXWR"
        "etT0TT6cjLKDpDwZF6eNPH/P0t4u2MCOS11+0WcmAphxVGmSDhmMnC27XFjhA6R/EKWPgi0yo7I5sXJxDFxF7wLDTH9k0DriZ7U6R8hp22k02R44QLt4BZ0Y"
        "c49BZI2TSy4BcRKLUMN1k9vEmtsGvIQIOjlwCLiVbcFfc7Ftt9kHEIEHRCbKyt8ZV+E6G/MfK7FRG7NC/a/xlOPTdQaH9lNdcfCU5990ODtBd2ndx8Lwfhe5"
        "Q+65drdBdnuk8jSr87jhITw0vjKOTDdmgOamVAduv/J5yn5SAllGfbeS1RyOlkAtoLu1iPbC2553ZHIC74RwSyKHz6DJhGwWDzhTj2B8ATPK8WndkzCfQZvH"
        "+sruhjeGP4Ptn9ibuzT+l2gyeRylwYvvlO5yj8s3aBi/thN4tAdjM7J+XwlRHrm7Qn5U59vQCffK/wBh7fhZhLL4wnqm7NAd/YTfM/s+HJ0njapFS9mgTYVB"
        "UONTJ2j4Su4MykypfDoFVg/9KUdb+74So+zJ86gFodAqsv0pex3f8JUPY/yzpgtHoFX4WYx03g/bdirK3KVCpPLUd31oFVjC3BtPhF+Rm4vyci/KOX5VDaq/"
        "KL8ojtQr8o5fk5F+RlWz6l0s7/JL3aDOLwx4tlf6dP8AHQv9OszLuqXQZsImKRgfHkfi2fEJKkrKTQansGAY/iUnm5ChyFbLyY/jUmDtBnHRe8b2NjU+FRyO"
        "Q5Ctn9NNwBiPXKMBoDhxNB6pKySNVMsc0/IyMyyMy5BVxR0PqlzKdvFJoUkDZFVew0W5dmM462ZvBUclO6KN0cZmY1gYND2x28l1sdmG0G8Nby0DuKj0Tar7"
        "1XIVsptqTav9jl2WQaTRKmhjqDLE+F+9sD3KngFPDX0gkTons5IaaWY01O2mj0Vw4mmBhXoMTYmhW61N4wLp8DUII1Tws9TSCcQim+RS+MZnJypcXaQ7vaE6"
        "7VELyp4uwmxATxjS56Q8e6pMVSt6tz8HJ2VJpJNzinlUw9vdUDraSnKmPu6O82Y0YEdJFlT+HdUZhOCZhPo8/iYnZWuabs3S4yNzsj36PN4mJ6+6bu3O8v39"
        "fto8gvGwp+TVT9+53k+/pmMukDAuTc6Yb34SlHKAXk0iTCU7qbxbpu/7dlTjDSJxj9KAWh3VCbm5RC0ekTDo+n4JuDd0/jYihgNIIuGqVDLdN425N6pNKItL"
        "I26YeJm6XtyEI6tKf5CoTvd3nBQ5aVIOv6hz3O8jlCMNKOLioj17nd6i0p77q6Kjb7m496Ca7iGkPa4DJRkmKEYbnd7XEm6h4tKLGlekxWtvcxrkIYwgxrf/"
        "AF7/xAAjEQABBAIDAAIDAQAAAAAAAAACAAExQBARAyAhQVASMlFg/9oACAEDAQE/AfpGbGq4xgmrNK1h2ri/mDeuLeLSNq4l/VtkRb/z4jtOOuzAyJtPR44R"
        "9hhck0WhH2CEcUWhHPYEcURhFPYEcUQhPPYZXJR44RT2CVyUeOFyN2BvFyUeN/hP+un7N8aXI/tHek5O/b8n1r61mTwmnBRVZE/mGRxWOMDCKKjTg4wMJ6rI"
        "4wMIoqjCOMBCOKoLkwEI6oSjbzAt4imqEoow0IpqsP8AEXjYZvEbeWNv99//xAAdEQABBQEBAQEAAAAAAAAAAAACAAEQMUAgEVBg/9oACAECAQE/Afie6XuB"
        "zPLZyaBbOVr1DncV46Efz5F4mL3pyQv62E7Q9EgwvaHokN4XtD0SG8L2hrokF4StN0VIMJWm6KkGErQ9OhwkmvscXnXnzmTwN5muRvMNw9pryPA3D3nG4e01"
        "5StBBWhykggrQ5SpDcFaGspJrh01ZXTXDofy3//EADQQAAECAwUHAgUDBQAAAAAAAAEAAhARUBIhUWFxAyAwMTJBgSIzE1JykaIjQmJgcIKSof/aAAgBAQAG"
        "PwL+upuMgiNiP8ipfFdmvQ533QbtbnY00vPZWe2iCm8XLDKHwnc+1MY3G9XLlNSs3LlKDDOV9MBwcjlHnBg/lTC1PbyvvV2xJ8wLiy1lNXbOwVM8g+mSTgO9"
        "8SITznTQcRAutNBXpIM4A/NTbfdqvX6cr1aPUg0fvuUh2ppVpnJWSINnjTiO8LwrggcF6TUCY+q+nyG7jU51PShni3IaIioWcSi+iThLhzPJZCjNHCJEJQFB"
        "mr2uHiDeEQEFOySrMrNCOkdq/hN1W0b/ACh4oTtI6z4Q1U8RAUKWMWtwHDa7xBrsKENIDhjRDWLaCYa8QHAx80F0G/UjwgjE60F0GDPhtOadE60HxDQcTWBX"
        "mgtdkpp7kOI4ZwbQWHODji7ieVrBoyoPmAR4bkNEBQvKktCVP0y0XttXst+69j8l7H5L2fyXs/krtj+S9kf7L22rpYnNfK8XSC8IGhFXrbfTdxGHG5TQGJoR"
        "gWnupYcO0eTINOdCAzg4YFP+rh7Q5o5UOeCKFkSuT9Z8Mn5imy8qzQiMUQVLa7MFoPMYIu2XTujZjm7eGzZftZSXKQDRLNW8KHgcUPiyLXXK7dB+QTW0bg47"
        "pdtGzPZNe4yB5SUm0TZDM721foE/O/eZ9qKG/K3en8zim/TvSwcaLa6X4qy9stzlLVDZgzXxbRtcleNz0NMseystvnzNGIXSF0hckIGHSF0BdA+1JlC5DWB3"
        "DpSTrFusDCZgdKSdYzwjLCLqSTmucJ4x1UjCWVIJy3BERbSDuEYGPiIpB3HxdEa0g7jomLaTKLjnExnTPMRpEmkgwKbFpiKTpER80ySlUjAGMoONNcN0010T"
        "A03WJ1gaVKJMTC6lEf8AU7BAnmiYlFuCE+4vUyJUq9oXSFdG8LpVzR/d7//EACoQAAIBAgYBBAMAAwEAAAAAAAABESExEEFQUWFxgSCRobHB0fAwYOFw/9oA"
        "CAEBAAE/If8AemVRGbKKsU/4laVtwgtncbNRy02yosj2t+wbcwmqbOtBW34C5j6luEvxpjZtwzbkj/k9iKmfORuaMZ0t0XpKWY981FU0xbz/AOAm7RS4fci7"
        "ISFVEI4pTI/UUr50xNgaaaIwlqeAlMziZryK4YcNUrI7fonTOEmQ1NHKGRR+RpkuM2zPyQSqRFaTQitiE0QTsKKpzpufX7BczHIk0mR0Umopqe0y0KkZaT1p"
        "qxEv0CGjhDqU15FCxjhtYTYXKWwhdhIWmrIZZ7CQidkQY7junIINOyNihENAJVAjGzOYN+FdO60vMvYbGyFO2E8xReCIV5i6PIWV6PyjKDZCpIJFhMvghJEZ"
        "mLEEFxdqOS2+2iRC6SHoyIKDHcglQWYJdStDaY7DYPBUHi8GiaF2hqXk5IHw0Nue4uM8PJHpiuHYatyYGigslQ33aE6JsrSrjpdMiHhb/A6RSJe7xAk4g6X0"
        "VHNNCeOxfAhO9mUeVtkuE4zgxsgKxUWId5dmgqDzmdCeUWw7D2RuN6wroRkoQkJ5JxagbggCl8SlC0NlS9zFHUKaDcRiOG/Ml8DcDlAsnJDaEoUIyj0NjFQv"
        "gNQhrVmqNIQiTjClO7FrC0FodyK1I4pPsl9idBXx5Oh4FRiPE4xaCpFjtoTSOREEDkrve2BUM5JwsMdiyC32EnsmVBZO8rQmqzUDUCoOLRCoSInF0MizSLR1"
        "IvuhNgnMJehNKskHgSa88sPyGLBnglhQ5Kmch46pAj3K2TGSrpRoLwNkioxp3JfIxZt5mfoYzMWUUK3QvUS1FYk6toPxf0Voul7B46BVEoRf0MmuHuokyYXo"
        "PPf0F0uSPoyGncKy8JikyJZNcGxosN9JPgYHoXe+g/cINQV8bmfaJQsIeLwZTdZjhuyD2bYRfc2gp4AXQSdZFaNlhDGy+HvhE1Kq6ElDynFBIg1EdyU6CvQg"
        "NwrKyl7hehLB4zwWF5bCl+EjQuzihNBzOJKuLHI2/kmWckIjBLBBBXLDuXrzIlTcNIFRFoKUOAk/AhXtMEhkkzlJ5RZzfLQpK+ByU2Rx/wAEirD+cELz/nRC"
        "f4+haiZ/mxwvkOai/LG1zB4f7Gy3NBZlScBfI0LqNRKFxRlKn2iBW9OWGYsZSs8/JeCbPoQ/bpgQ/KSGNSNmj/EyIMomOSyhOhIbuYe9+IIpasm9NvqKM9Bf"
        "AllWaCgfOhTiTSBZBqTGYva9Iw7jj0kWdsZGhhtWZ0G5FhIFstBlHJBBSZVexkroTV/yBRToV1Hoh7lwQhDmuLJ22MyiwkLcAP0qVpy/Whqm67IWLLGjVzYQ"
        "ssYKnI5+P5MmYS9xT6KUy6kdBSl0EXoWiP2/wFsGSxsR5ltP2VGsvvQp79M3eU+x6LwVfNTPF4ERnVh/RHnv92L0IhC6j+9FbptmXPtD4w69njDbhVHtaoch"
        "i222txG1QiUMhhVjdehXUpd1CEsmzS7N6MtqpTQwc+wVvxFpRdIjGt1gszcCUqhuqZ4JFQTWKNdJRNsbQmYtBXuwx8g6XIkh229JJHMLqaJvGMET4wKlIXGw"
        "tfSgMuRmlSXaTFJHCbgvdGRxpQ6iqoGtwQ8zGiezADRyLTb9IcXB7Yv5qQORp8+L27pFUQWh25u40p0qwL4wqOAkBo1JccrSFnxjDCuY1DeHiwJQ42XVazTS"
        "IDxgX2Vo+Isae0ZaCWGekXEl2OBZk9oodTFZG6kbBkdi0lZ+ajyhUbEv3bGh24uWgR71xpPwIhsOZEA4nFPcgqKM7hXSZJ7pFULBiwuFis9EL54J23EgWy0m"
        "b3I94WFBY6Hgsv2hcpSraul/My8Zzssa13MiyfENLePArSY57CdMXl+KFI+b6YI0W94Gx9TCMFUROe/ogjRq1qorghdbBehrkwgjR5TR0+xINQplyrQLCPlK"
        "JDQ5Y7hX0l8FE0QczUit8y5KVTiLeKwFwMKMkk8E4E5Fg2kaz0q7jwNrl1hIkIklksc1iwKi1Tpf+vf/2gAMAwEAAgADAAAAEIoUolhhoksqi8tvzgg4srlg"
        "htlrgsohltqjnnTajutzjglihvgpjtzj+squwzb6eGrmrwrmssssnsErhSUvohnClfq6tsrgojsogughgi25tvswrFnKgwxksvGpvuK1/rn7owwgztrANrl/"
        "6nmtTGFK9o5jhjvusXeYLWNjv/khmkjEj2i9vvvvp0x8za8+es2w44w+4no0vstlujV4/wANMNui4MossINcMJqoLaoP0+fONNQ83sZb7/PMcs496IKoKTfz"
        "tvPAPwIsL7IJBUPboIo5KJhny8s+B+Kf8tYNWlQ7/KKb6b/NML9s+zAF/wCrXreRR6zWe+umed8WH334ZPy2/i+CxA6C++++iWLgHTHH8/4jGWHasEAqW+//"
        "AOikkRB009zVlQk/w7wDAAlv+++ook3vLOIGnqlrsr86QWAnvqs/ghtFlAIlEq/I3luw9idVmkog1qgoxBNonlrNlrh8FfNdvoxywQrlu4nCoijiTvq1wdYA"
        "Ukl/vLUPwgnrMYgzikt4gaVQQQVMfffSdAvtia5dGO1hyvZfQcQMREUdaQWKkjJ7o4gwgh3VYZXaRQSSQfUSNDrBKiUQwg3abXfYEAadZTfVPEKWmbpBAxne"
        "IfbMKDDTTWdaXTBOjA/doUneQTfeQVFNdefOYVPUdJwxh/qtfafeVEOFfPfSSQfRRPY+Vl0UJVZdWYAQEafPfeZddVaQibDiIJSZacfBTDMcQRXcQQZIO0IK"
        "Y0OVFPQJcVPAXIIScePGJKl8lnSGEcfYVXcceQQQQSTVKAAtzLsvPCRTPJTPYbaQQcaQUYAABMIffRPKQZXPSQfQAQYQXIfXYHQHfXPIQHQXfvvP/8QAIBEB"
        "AAIDAAMAAwEAAAAAAAAAAQARITFAECBBUFFggf/aAAgBAwEBPxD8J+yVHmG4DKFfYRrmrS4YRLhVnnvyim5bjn+zwornGqh/dKVH8+Rbla79SIhUHCKTHgI+"
        "hHYg24TjNz3Di8Ov2CavF5mP27pHhwuc17OpWjh2wUvYXabHCJop9tmDI8NxFz6PbJH+pZThErITn2Coi3yAuoZYib5gS6gqNEoSEFRy6yhMGm4sRZcoUebM"
        "wWuTRDy4CLHIYiuLwViKlyuxH4KVpyvCT48bo81yuLreKp38ojPx1TZylUHwsioJZ5RTUVd+ANMW9/nf/8QAIBEBAAIDAAMAAwEAAAAAAAAAAQARITFAECBB"
        "MFBhUf/aAAgBAgEBPxD9I/4lweZ1G4R/kS82mJeYRt89DifJ9udfHg9873ZP4Sht/WnSfgeFKVLFerFIljw5CHN+rBmLFcKymr7bR8LZNfVm/F7oPZqPEGNT"
        "3Bvilg9lGjxC9nmpq8Izc+h7OLWDF8KXuANe1Vt5VDc0QR1zKjFbNGWjEvKTMMOYmYOVcz8MVFhyaMfNmoGeVIfA0obHKKjbzHPKc3PrzHF809PCuNHLpMfD"
        "Z5pN5mfgssTdctSjxR++/8QAKhABAAIBAgUEAgMBAQEAAAAAAQARITFBECAwUWFxgZGhscFA0eHw8VD/2gAIAQEAAT8QCHVOinNUThry1K4bcTkqJwCVyVy1"
        "CJKlSuSuBwrEDbeUSpXCuSuSuNcHl2jzBwSVKgSuJxXhUrhUOCFuxHCTgDK9z+0MjNzH4qIwbGwLG2ygsJ2r2l2CZvc4V03mrjUIcK5Nuiw4bQmtKaLV9iAW"
        "eif7UAWWch4gZBtD4PB+YHoLQUv3mWNA77QQOkncan9So8E4pxri9HSVA5U6FcHgcKhVAp2pQX7sNqotvoIFlRl3yoitiNk9rMSA1UU19ZleEexafzHWJxrh"
        "UrkrgyuFclcDicHjUrlrhXLWoqA+qx9EJOh0q1YIKJMVcLIRGyMskvywcrBvNy0AWz0h410WV0bzCMON8lSscryodUWdx/2UrCthVZlOH1tRx8ItQYDSr12j"
        "8cFspdbRtVLoqFaXCbE3lGP74PJfVrkDlqBnlehUJZV5zjxFqRK7uKfxApQd0hcYacXWI4is33HMKQF3IJ12NdhWPGkqjlrjXGuDybQ4VwOe5UrqoIoSjtX+"
        "oWGxLVaD1myhBkHqRodSFaPhiAgiJG20tqHd7G2j5jwrjfWI81cTg8tSuYlPeWwrVUJ+H2gPJkF7zQa+glPmCXKVlC0p6OMaLyw9qJ6AVHlqVKjxqVzVxron"
        "TriF/QL+5R5DLtH/AGBYC6LESV53CUqy+xwelcvmrkSHK44ayuhXM0cZBv3QVOiQctBq1KjG5oNpV1w7F1LYsIRJZ/23LXK8Tiw4VKqXHmcwOrU12z2yYacm"
        "6DlhtAM3jeXQSo2LGBS1RRcZPnSbNU9HwQIVfl7zv92cPJXKyoc7yH8Fms9ggGV2oawD0QQYyRDUxsxeFF3h3j4qNZcKtdaiAWjgIpoqjztFXTLFi/bDMMvs"
        "fMFzyarU5b469B41xOVl9D1FaIXXdrMxWsSsv4hSn/ENg3iCrr0Yl8kRaXe7KWBA2x63MG2obDMBhWYqvtt3NyCAliWfwKqPE69Kdtue8DBr6bxKckt9aTQ8"
        "xOqYN0e8NdczXRzA7uWVRX3KHRPEaUqs9pZQe+Jgv/AJTXWz9v8AP4LzY6DyXw8JQsO4kFoIeZraxLuw1tKVcq1t9MSkJRV7wLMum8oJvDEvXG0FRpkY72sc"
        "xjQVHlb/AKlPrB/HM9OpUOuvCFwLEyfvWUKOHHjxLMMusO0DJiC23R3ll0XjxKzm4iviVWdto2YqNhUEe0zuGsOgVsYhFt9xcD2JlNl9T+zkeNcDhrxqVweW"
        "uAdK+ByghQ6jp6kqvkHhim8Una6v9MIJZBFdK73BVVBcdK3giafc07niOXXEpo+0quY5utQ34S2YsvPzj2JhSLCK1e8Ae4B2/MKSzR06Vctc9dIlW00t9YHZ"
        "kblU+D0jtTVurEBU8aawWVZwOsZdZZovD0zLV3Yb5pmdCtO0sGqu1SpWPmVLusNa1A7x1TKWsxgbno7EDUiBpL46i3qcx0K4MvidWxzlWj4IWRf/AEIMKI7m"
        "0c60XhsMYv3mDsB8QchX5mg0ekDG8da2mbd4ClX5lWhUsNaDAFV4DquCahQoNE2loN2BC/ljIbjrNW2cGvaZv1dquVl9Z4nNXR8FJ9MdIxgm+qq3g0Sy+HZt"
        "+oSGtZl6I5cFHiWUVtpKKsnjxHLlLmv13lu72gPQ87xCd1+G5h2hg8LZ+Zca2YqLv0muQ5r6NSuS0P8AolYdKmuNCYB+5Lo/EZgvATHrV94LcdogXJ7R9dYo"
        "KTWBqsF5msOYrSYa7w/cADFp7Y/UqrGS/wDFNuF8xL6gcpK5gycoPy/Uoq1CNhbahAbp61n7mNPNQ7iabdHxLXcvGtoQyF4fWJGv+zVG8GIxbpf6RQ2yno5P"
        "xHCJUJg/Q3+oIljY6MeQYQ5D+Nd+691/yKDGLCAqtYo1q8ze+8BXeloKrztDnN3K0y+0Gpe+jHFbtKmQtgrf9Q0CY8YM/wAQr+4emGKQ2DZhN3EsBdg+in65"
        "TpvROh4UUOKNWFoPvGF9iXulauGvf0iHfeAegawQ0LZlmrvzFV4irQKrRmkxwGiH/fEC9uPyRiWgaSq5jVOz+76JwrkuPKdRvEI+kX6KlBCz98ZF5tEfhAd3"
        "8QUWNb6RpxVzF3THuXjbSDXttKaO1S6xtEUtWnzC7MD9kcI10pKjen4jmOfTkJfXJXWz6TbKcL+kt/Ue7Wh9xijVNWXYvEWsMQB/uGKjTab6NzIZpltqXFKD"
        "pBoNAX3hsuzfjMYlm5DLmanvz+D/AOC0cYZ+SZQFYxDL+0VX7lCi1YqU0HXWYIQW2xFZ2xClzr2jmU9pbabS9XUpWxKPw3AEZQfJGonNBiMzisVKLu6/B+uY"
        "eQ5Dkrr+fF7h/wBg1jlonhQ921fwRONqz3lVdNLM1r9QNCAU7/iYrR9pQakN77ShyqWGqes0Kisy32LbDwzwok9Nf3KSO9NSp9z5Lz1KlSpXE6d9CrvVe5/k"
        "IZK7EKpuV6AES1GQL+4FFy1uVjDbUDXFSrxWDTaZNP8Acc4Jo0WvpEUZdoV7MRh3791MObP6fqWxvHiBfXPfC+Uf4eB7P2SxpoNE/wC/1v6ib6loY7Q3H7ij"
        "Ss+ZSboo8yzUC/MVWl15i6HT3liY6CnzHWmj3le1KjqyLXDtU/5jhZSORxD4ACPE4nOca6JGXy3mGtAE1VVbMQzET0Df7hSOcqE4LE2hW/Sv2pqEPA/UQ1Q8"
        "MA1y2xgVsNeMKVGnkQpa9zC9oB3U/UXQrdXzNNN5vzF3jT4FF/T9TMH/ALrHsbC5qY06dwlcL5Ll8TmI8Ru6kPqJE7Q0mRLL/dWH4fmIKdptHE7+YMXKE1UF"
        "DDCxaGGsDJtg1+aincHD4NILOkH0u4FHKc5zPGueuLw1xTQe7Fd1AkKwTUiP2a4VN4axYJVbzRhN+FziDWi2j4y/Eb6EoroH/vueOCdI4vIdF5Q7ovoYxFz2"
        "m8xH6Uf3CL0CfM2lRIdoqjIvES24NEYoQ0V+iMv3EOu1vmiPYOz0l2Wb5/mvIJd9H0aL+ahHcQT0Y0goUZWG3dfWV0ENYdy4acFOGL0iihcOlwyxJjO+YdbB"
        "R+Jewu7MOjdd/MfFvS9XSZBugvvRHoHSOsWmkt2lWqUBxQwwMI6e5Iqd6+jBuEW6c7fE2l4iDHaVSy/QHel/USo6zPQmTLUcwwdLuks6q6OrUMFZBaq2TbOP"
        "aY41LfOn7POcTp31mRazbv5Jiu4zoLyVjWEC2Ko7G0Y6RSYczHW4o2j3rVPuKDMedi1fUQ1pijHBHMpKAAljvjvpDRj60Wl9prQ963bznQrjXGuuTe1Ne0AU"
        "OxGaIjvFasBPUDxSv1HsgIHwH7GUBdCY4JiVZ7x11pzdkD6roEOlt/CLN0D3T+FRjWME0dj7ZmM8BVQPg+4jRVDgehc7jR27RmpiJNUVY/dih+Y/z3la44LF"
        "KFFm3pUU3FCnuDokpY3EIFOgFwhiIL1fEM8VKWq3GxLcruCy8eRzPaSVkM+YmI+cEViSlgd1/RF+gJTVWmx2I9auSuL17hflhEs0jJq60ykhIR8GEuIN75mk"
        "HbBX3EgGZnwb2YinwYihq6DAoDY0O3G+pfB5duk85rFEOyeFhYp63CFbOsb4i+yOVgsvB+SPBtMZ1bRLg1jE3Q/PF4bcxyVysrjt03hfG49bNn5iJkPO8uu5"
        "qXTWyv5lypNbp7ZmkGspzC6Eew0yxGxMUPvleFSuUl8zxOg8tSuS4hoH+Y2C8DcdZr3nBLnevlwfvggiOjhinMpB79pR5vHxCgjX5RZRzR5a5z+S8dMsTZVP"
        "sxobFNGUuaZnmy/Bj+48KCtZcdzEVaUm8otqGUip/G3za8pz1K575Xg8/lI/EM6sSpWBgoqYhb0LDwKpD8seGICoX5gGtV5miAyxilFj3xzn8U6Fci92j7IK"
        "s0gH2Etmd5k2q/ZfAhAmoB+YeeMGVRh7w0LQq+ZuxhyVxOJL6zyPK8ah2t9kEsrV0h3gww+gLnhFD7OOc1zR8S47XDbOvaXxChn1m8f4dy5fXeHmp/WZYjnW"
        "7mO4qC9d9Zm5oF9vEI97sCUveUYuPxKRTF09Icp0DkOe+NdRAI6OGNXtv8GURqOSLI7MwqujR7H+8bgLoHxUsbMLpLGbtA1C776J/PIHbkgBorEd69swADcf"
        "dcLmN7g+zC8unmaabVAyWg9v/egdKv4jwJjZra/MyVZCVJ4isFL9jfBiAWy+R/kLbsZiANczQ1ZL3eN8pyVyVK566zxsxqEMR3e0HZXpADwBfUeGZ7ghsrQ+"
        "0IRa4TxKEvnDgfy3kBPRiKrejCPe5cUqCjez8RVLlT/4uErDGL7wXeb29DkuXDjXCpXSvqVzPC41TRae8omo4g7yNnZMMeFwdTv0P+IHvmWJ1A/bkIEDgSpX"
        "V06bxeYlfAhFNmeUKO13/XCo5LwQEZn7RHkQ8KlQIcCpXSo5NOFTeVy1zMrhUThuuoX8TQ+IKz62r5lQigilWD8THgMx3WWh7f8AsqVAhBFSpUqVK4103mqV"
        "KlSpUqVKlSomI9KLwkrUMku0zs7VBcrEuobqNnn2jq9hpCAvCRUDpVwYEqVHnrp1ElQaWOF/5pKr2H4hGSA6TRKFaabsFE2idSDg+u8Sw67eZQVE0YVtBgHn"
        "mesn8J4J2ipvMCr1s094xyjhVsLt/EpCq07eI+QaOVEjPxS2rtiW+UTd3V+oZWgLhrt9xpEAApavMrlrhUrkOSuSuFSueo8K50ERMOpFnLlNimNrDJ1L9iF8"
        "VAKCVKiViqqxR+pqfOqXb6urFLR75Pnp1xDhXGoyuqR6TNunXCpX/wAOpUrovA41K/lP8muQl/x75NupXHab9P8A/9k="
    ),
    "Male|Average build": (
        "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"
    ),
    "Male|Heavier build": (
        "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"
        "dDgae5hooW0jlqWUJwqLYkkoShf/AFz/2gAMAwEAAgADAAAAEFvsupniugvkpjssjisluqqkosnirqshnsiilluGSksuijiopmrljkgoksokpk+rgkgnpkuu"
        "pgotlursqgjuhlg+3jwvuouvrgtjitokglssvsuhh7MnkhjivrjkrsmhnoonjnijlgvzUrnvrskuuikologtnrusoEHVePBqosvjiuugigjupomgibZ2+406"
        "fDggkvriuovvsgglvf227332xxVkqggstrjs/ohhum847/8AO/fwOioIJ7LpJo7qZ7bi/wBMf7DHPXfNGOCWuyPGOCGK+Qnh4DDXnFdBf++CW2C+fCW+++cM"
        "yAXrbvngeKY2qWOfWqW+2+CHTpk7/wB3wHaEbipqghvggvkoglOWPGn86yHAynJlqkvmqngiggrXh4N0+2/U4SutpqvvqgvjnxjqkfwPJHdRI5Uskrpk+wti"
        "kti+tuZm+Fiprr0aUhnkvgg/gjggrvrFZ3kqEutB5Xitlvg7mgutumrklskmmBilavtun1whvhnv06Mohnsnj0oSqmntmllgRlh/cRPCpophyQXmFLFvvtms"
        "SHGmAQUXLNkvmbHD8GfvvuraFaOFDAQQFNJGqgjnLkzfvvgtYNQOPOARfPOEPIEvsKsPpJggqAFAOALAUXIIfMAOkyQtd8lvKYTHNFILDffAAVfAL7/xjS01"
        "vaQeRDMAPPfTXAPfFPrrCrHUh9RSVXCAAHPPfOAcbVII7NoPirmYafNCBEDYFIcXcTZEODTnruqBHDMNMMNBPLHPfPGFEqSCu0fNCMKAOEAQIAUeccAHKAoY"
        "Ppd2BABDDIDFKVXVXbLL0NDjsDAANAsMKSPPIQfYHfHHPgg4n3PgIoHHXfYvvo/P/8QAIREBAAICAgIDAQEAAAAAAAAAAQARITEQQCAwQVBRYWD/2gAIAQMB"
        "AT8Q+k/SVHrNoGU2zAMnWAkYEVcFoevbaYmHHXQIyyRtOvjqP6RBR/naAmoijZ6BNEbh9xsTKUQ+SrPDNPfpWo7Q8yWGDEd+3d6UxxGps9rri7foViRatHPt"
        "Gm5vM3eZNmVe+6WKW/fMiGWPR79UIvzNggHxNXv+VLJ+D5hYwpex6OYqvzGnEW29QF1LXURN9UBkh+MQcFEzH8YQoDp6QYqLZTIi4m50xtCYcVZuVBWeomoL"
        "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"
    ),
    "Female|Lean build": (
        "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"
    ),
    "Female|Average build": (
        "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"
    ),
    "Female|Heavier build": (
        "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"
    ),
}

def body_picture(bt, gender):
    """The photo for a build. Falls back to the drawn figure if a photo is missing."""
    key = "%s|%s" % ("Female" if str(gender).strip().lower().startswith("f") else "Male", bt)
    data = BODY_IMAGES.get(key, "")
    if not data:
        return body_svg(bt, gender)
    return ('<div style="text-align:center">'
            '<img src="data:image/jpeg;base64,%s" alt="%s" '
            'style="width:170px;max-width:60%%;border-radius:10px"/></div>' % (data, bt))


def body_svg(bt, gender):
    """A small body picture drawn inline, so the app stays one file."""
    heavy = bt == "Heavier build"
    lean = bt == "Lean build"
    female = str(gender).strip().lower().startswith("f")
    sh = 26 if lean else (50 if heavy else 38)      # shoulders
    wa = 20 if lean else (44 if heavy else 30)      # waist
    if female:
        sh -= 4
        wa -= 4
    hip = wa + (10 if female else 6)
    arm = 4 if lean else (10 if heavy else 7)
    leg = 8 if lean else (13 if heavy else 10)
    torso = "#5B7DB1"
    limb = "#8AA6CF"
    hair_c = "#3F5B85"
    pts = [(50 - sh / 2.0, 34), (50 + sh / 2.0, 34), (50 + wa / 2.0, 66),
           (50 + hip / 2.0, 92), (50 - hip / 2.0, 92), (50 - wa / 2.0, 66)]
    poly = " ".join("%.1f,%.1f" % (x, y) for x, y in pts)
    hair = ""
    if female:
        hair = ('<ellipse cx="50" cy="20" rx="13" ry="14" fill="%s"/>'
                '<rect x="36" y="18" width="6" height="26" rx="3" fill="%s"/>'
                '<rect x="58" y="18" width="6" height="26" rx="3" fill="%s"/>') % (hair_c, hair_c, hair_c)
    return (
        '<div style="text-align:center">'
        '<svg width="120" height="180" viewBox="0 0 100 170" xmlns="http://www.w3.org/2000/svg">'
        '%s'
        '<circle cx="50" cy="20" r="10" fill="%s"/>'
        '<rect x="46" y="27" width="8" height="9" fill="%s"/>'
        '<polygon points="%s" fill="%s"/>'
        '<rect x="%.1f" y="36" width="%d" height="62" rx="%d" fill="%s"/>'
        '<rect x="%.1f" y="36" width="%d" height="62" rx="%d" fill="%s"/>'
        '<rect x="%.1f" y="90" width="%d" height="68" rx="%d" fill="%s"/>'
        '<rect x="%.1f" y="90" width="%d" height="68" rx="%d" fill="%s"/>'
        '</svg></div>'
        % (hair, torso, torso, poly, torso,
           50 - sh / 2.0 - arm, arm, max(1, arm // 2), limb,
           50 + sh / 2.0, arm, max(1, arm // 2), limb,
           50 - hip / 2.0 + 1, leg, max(1, leg // 2), limb,
           50 + hip / 2.0 - leg - 1, leg, max(1, leg // 2), limb)
    )


def run_onboarding():
    prof_now = st.session_state.get("profile") or {}
    step = int(st.session_state.get("ob_step", 0))
    mu_band("Set up")
    st.progress(min(1.0, (step + 1) / 4.0))
    if step == 0:
        st.markdown("<div class='ob-k'>Step 1 of 4</div><div class='ob-h'>Male or female?</div>",
                    unsafe_allow_html=True)
        c1, c2 = st.columns(2)
        if c1.button("Male", key="ob_male", use_container_width=True):
            st.session_state.ob_gender = "Male"
            st.session_state.ob_step = 1
            rerun_app()
        if c2.button("Female", key="ob_female", use_container_width=True):
            st.session_state.ob_gender = "Female"
            st.session_state.ob_step = 1
            rerun_app()
        st.caption("This changes the body pictures and the calorie numbers.")
    elif step == 1:
        gender = st.session_state.get("ob_gender", "Male")
        st.markdown("<div class='ob-k'>Step 2 of 4</div><div class='ob-h'>Your body type</div>",
                    unsafe_allow_html=True)
        st.caption("Pick the one that looks closest to you. You can change it later in Profile.")
        for bt, cap in BODY_CAPTIONS:
            st.markdown(body_picture(bt, gender), unsafe_allow_html=True)
            st.markdown("<div style='text-align:center'><b>%s</b></div>" % bt, unsafe_allow_html=True)
            st.caption(cap)
            if st.button("Choose %s" % bt, key="ob_bt_" + bt.split()[0].lower(), use_container_width=True):
                st.session_state.ob_body = bt
                st.session_state.ob_step = 2
                rerun_app()
        if st.button("Back", key="ob_back1"):
            st.session_state.ob_step = 0
            rerun_app()
    elif step == 2:
        st.markdown("<div class='ob-k'>Step 3 of 4</div><div class='ob-h'>Your height and weight</div>",
                    unsafe_allow_html=True)
        st.caption("Used for your calories, protein and BMI.")
        height = st.number_input("Height (cm)", min_value=100, max_value=230,
                                 value=int(prof_now.get("height", 170) or 170), step=1, key="ob_height")
        weight = st.number_input("Weight now (kg)", min_value=25.0, max_value=250.0,
                                 value=float(prof_now.get("weight", 60.0) or 60.0), step=0.5, key="ob_weight")
        if st.button("Continue", key="ob_next2", use_container_width=True, type="primary"):
            st.session_state.ob_h_val = int(height)
            st.session_state.ob_w_val = float(weight)
            st.session_state.ob_step = 3
            rerun_app()
        if st.button("Back", key="ob_back2"):
            st.session_state.ob_step = 1
            rerun_app()
    else:
        st.markdown("<div class='ob-k'>Step 4 of 4</div><div class='ob-h'>Your goal</div>",
                    unsafe_allow_html=True)
        st.caption("The last few things, then you are in.")
        age = st.number_input("Age (years)", min_value=10, max_value=90,
                              value=int(prof_now.get("age", 19) or 19), step=1, key="ob_age")
        tweight = st.number_input("Goal weight (kg, 0 = no goal)", min_value=0.0, max_value=250.0,
                                  value=float(prof_now.get("target_weight", 0) or 0), step=0.5, key="ob_tweight")
        act_list = list(ACTIVITY.keys())
        act_now = prof_now.get("activity") if prof_now.get("activity") in ACTIVITY else act_list[0]
        activity = st.selectbox("How active are you?", act_list, index=act_list.index(act_now), key="ob_act")
        goal_list = list(GOALS.keys())
        goal_now = prof_now.get("goal") if prof_now.get("goal") in GOALS else goal_list[0]
        goal = st.selectbox("Your goal", goal_list, index=goal_list.index(goal_now), key="ob_goal")
        if st.button("Finish setup", key="ob_finish", use_container_width=True, type="primary"):
            newp = dict(prof_now)
            newp.update({
                "age": int(age),
                "gender": st.session_state.get("ob_gender", "Male"),
                "height": int(st.session_state.get("ob_h_val", prof_now.get("height", 170))),
                "weight": float(st.session_state.get("ob_w_val", prof_now.get("weight", 60.0))),
                "target_weight": float(tweight),
                "activity": activity,
                "goal": goal,
                "body_type": st.session_state.get("ob_body", BODY_CAPTIONS[2][0]),
            })
            if newp.get("start_weight", 0) <= 0 or float(tweight) != float(prof_now.get("target_weight", 0) or 0):
                newp["start_weight"] = newp["weight"]
            if save_profile(newp):
                st.session_state.profile = newp
                st.session_state.ob_step = 0
                for _k in ("ob_gender", "ob_body", "ob_h_val", "ob_w_val"):
                    st.session_state.pop(_k, None)
                rerun_app()
        if st.button("Back", key="ob_back3"):
            st.session_state.ob_step = 2
            rerun_app()
    st.stop()


if needs_onboarding():
    run_onboarding()

# ------------------------------------------------------------------- numbers


# Protein comes from a reference weight that depends on the body type, then
# 1.2x to 1.6x of it. Fat mass does not need protein, so a heavier build is
# measured against the goal weight, a lean build against today's weight.
BODY_TYPES = ["Lean build", "Average build", "Heavier build"]
DEFAULT_BODY_TYPE = "Heavier build"


def body_type(prof):
    bt = str(prof.get("body_type", "") or "").strip()
    return bt if bt in BODY_TYPES else DEFAULT_BODY_TYPE


def protein_reference_weight(prof):
    """The weight the protein target is worked out from."""
    try:
        cw = float(prof.get("weight", 0) or 0)
        gw = float(prof.get("target_weight", 0) or 0)
    except Exception:
        return 0.0
    if gw <= 0:
        return cw
    bt = body_type(prof)
    if bt == "Lean build":
        return cw
    if bt == "Average build":
        return (cw + gw) / 2.0
    return gw


# Protein per kg of the reference weight, by goal. All three ranges are the
# ones he asked for: maintain 0.8-1.2, fat loss 1.2-1.6, build muscle 1.6-2.2.
# A hard ceiling keeps the top end sane for a very heavy person.
PROTEIN_BY_GOAL = {
    "Lose fat": (1.2, 1.6),      # what he asked for: 1.2 to 1.6 g per kg
    "Build muscle": (1.6, 2.2),  # what he asked for: 1.6 to 2.2 g per kg
    "Stay same": (0.8, 1.2),     # what he asked for: 0.8 to 1.2 g per kg
}
PROTEIN_DEFAULT = (1.2, 1.6)
PROTEIN_MAX_CAP = 200   # grams a day, a ceiling for very heavy people
GOAL_PHRASE = {
    "Lose fat": "lose fat",
    "Build muscle": "build muscle",
    "Stay same": "stay the same",
}


def protein_band(prof):
    """(low, high) grams of protein per kg for this person's goal."""
    return PROTEIN_BY_GOAL.get(str(prof.get("goal", "")).strip(), PROTEIN_DEFAULT)


def protein_range(prof):
    """(target, max) protein in grams for the goal and the reference weight."""
    ref = protein_reference_weight(prof)
    if ref <= 0:
        return 0.0, 0.0
    lo, hi = protein_band(prof)
    target = round(ref * lo)
    mx = round(ref * hi)
    if mx > PROTEIN_MAX_CAP:
        mx = PROTEIN_MAX_CAP
    if target > mx:
        target = mx
    return target, mx


def calc(prof):
    h, w, a = float(prof["height"]), float(prof["weight"]), int(prof["age"])
    bmi = w / ((h / 100.0) ** 2) if h > 0 else 0.0
    base = 10 * w + 6.25 * h - 5 * a
    bmr = base + 5 if prof["gender"] == "Male" else base - 161
    tdee = bmr * ACTIVITY[prof["activity"]]
    target = max(1200.0, tdee + GOALS[prof["goal"]])
    protein = protein_range(prof)[0]
    return bmi, bmr, tdee, target, protein

def bmi_label(b):
    if b < 18.5:
        return "Underweight"
    if b < 25:
        return "Normal"
    if b < 30:
        return "Overweight"
    return "Obese"


def today_str():
    return now_local().strftime("%Y-%m-%d")


def today_rows():
    t = today_str()
    return [r for r in st.session_state.log if r["date"] == t]


def today_workout():
    t = today_str()
    return [r for r in st.session_state.workout if r["date"] == t]


QUOTES = [
    "Small steps every day beat big plans you never start.",
    "Your body can do it. Convince your mind.",
    "Sweat now, smile later.",
    "Do not stop when you are tired. Stop when you are done.",
    "Discipline is doing it even when you do not feel like it.",
    "One more rep. That is where change happens.",
    "Strong is not a size. It is a habit.",
    "Today's pain is tomorrow's power.",
    "You do not need to be perfect. You need to show up.",
    "Eat well, sleep well, train hard, repeat.",
    "The only bad workout is the one you skipped.",
    "Progress is slow, but it adds up. Keep going.",
    "Be stronger than your excuses.",
    "Your future self is watching. Make them proud.",
    "Consistency beats motivation. Every time.",
    "Champions train when nobody is watching.",
    "Nobody gets strong by thinking about it. Move.",
    "Make today count. Your body keeps score.",
    "Heavy is a feeling. Strong is a decision.",
    "Eat like you care. Train like you mean it.",
    "Slow progress is still progress.",
    "Earn your rest. Then earn your growth.",
    "Every rep is a vote for who you want to be.",
    "You are one workout away from a good mood.",
    "Fall in love with the work, not just the result.",
    "Hard work beats talent when talent does not work.",
    "Your only competition is who you were yesterday.",
    "Pain is temporary. Pride stays.",
    "Wake up. Work out. Level up.",
    "Be proud of every set you finish.",
]

CELEBRATE = [
    "BEAST MODE! You finished the whole workout. Be proud!",
    "Done! That is how champions are built. One more day in the bank.",
    "Boom! You showed up and did the work. Respect.",
    "Workout crushed! Eat well, drink water and rest.",
    "Another brick in the wall. You are getting stronger every day.",
    "That is the habit that changes bodies. Great job today!",
]


def quote_of_the_day():
    return QUOTES[now_local().timetuple().tm_yday % len(QUOTES)]


def quote_for(salt):
    """Different line per page or per exercise. Same day gives the same lines."""
    return QUOTES[(now_local().timetuple().tm_yday + int(salt) * 7) % len(QUOTES)]


def celebrate_line():
    return CELEBRATE[now_local().timetuple().tm_yday % len(CELEBRATE)]


def goal_status(profile):
    """Returns (start, current, target, percent) or None if no target is set."""
    try:
        target = float(profile.get("target_weight", 0) or 0)
        current = float(profile.get("weight", 0) or 0)
        start = float(profile.get("start_weight", 0) or 0)
    except Exception:
        return None
    if target <= 0 or current <= 0:
        return None
    if start <= 0:
        start = current
    if abs(start - target) < 0.01:
        pct = 1.0 if abs(current - target) < 0.5 else 0.0
    else:
        pct = (start - current) / (start - target)
    return start, current, target, max(0.0, min(1.0, pct))


def add_water(n):
    t = today_str()
    cur = st.session_state.water.get(t, 0)
    new_w = dict(st.session_state.water)
    new_w[t] = max(0, min(50, cur + n))
    if save_water(new_w):
        st.session_state.water = new_w


def streak_days():
    """Days in a row (ending today or yesterday) with any food or workout logged."""
    days = set(r["date"] for r in st.session_state.log) | set(r["date"] for r in st.session_state.workout)
    day = now_local().date()
    if day.strftime("%Y-%m-%d") not in days:
        day = day - timedelta(days=1)
    n = 0
    while day.strftime("%Y-%m-%d") in days and n < 3650:
        n += 1
        day = day - timedelta(days=1)
    return n


# ------------------------------------------------------- XP and levels per muscle
# Every muscle group has its own XP and its own level. XP comes only from the
# exercises that belong to that muscle: 15 for each different exercise, at most
# 6 exercises per muscle in a day.
XP_PER_EXERCISE = 15
XP_EXERCISE_CAP = 6

MUSCLES = ["Chest", "Back", "Shoulders", "Biceps", "Triceps", "Legs", "Cardio"]

# The same 12 level names for every muscle. The steps are sized for one muscle:
# about 3 exercises a session is 45 XP, so Level 2 lands in the first session,
# and the top level (Titan) comes after roughly 25 sessions of that muscle -
# about six months training it once a week, about three months twice a week.
LEVEL_NAMES = ["Rookie", "Starter", "Mover", "Regular", "Grinder", "Strong",
               "Athlete", "Beast", "Machine", "Champion", "Legend", "Titan"]
MUSCLE_LEVELS = [0, 30, 75, 135, 210, 300, 405, 525, 660, 810, 975, 1155]

# Which muscle group an exercise belongs to. Taken from the app's own split
# first, then from the exercise's cardio flag, then from words in the name.
MUSCLE_WORDS = [
    ("Chest", ("chest", "bench", "fly", "push-up", "pushup", "push up", "pec")),
    ("Back", ("back", "row", "pulldown", "pull-down", "pull-up", "pullup", "pull up", "lat", "deadlift", "shrug")),
    ("Shoulders", ("shoulder", "delt", "lateral raise", "front raise", "overhead press", "military press")),
    ("Biceps", ("bicep", "curl", "chin-up", "chinup")),
    ("Triceps", ("tricep", "skull", "pushdown", "dip", "close-grip", "close grip")),
    ("Legs", ("squat", "leg", "calf", "calves", "lunge", "hip thrust", "hamstring", "quad", "glute")),
    ("Cardio", ("run", "jog", "walk", "cycle", "bike", "treadmill", "elliptical", "jump rope", "skipping", "swim", "cardio")),
]


def exercise_muscle_map():
    """Exercise name (lower case) -> muscle group, from the app's own split."""
    out = {}
    try:
        for grp, items in SPLIT:
            for nm, _kind in items:
                out[str(nm).strip().lower()] = grp
    except Exception:
        pass
    try:
        for grp, items in NOGYM.items():
            for it in items:
                nm = it[0] if isinstance(it, (list, tuple)) else it
                out.setdefault(str(nm).strip().lower(), grp)
    except Exception:
        pass
    return out


EX_MUSCLE = exercise_muscle_map()


def exercise_muscle(name):
    """The muscle group for one logged exercise. Never raises, never empty."""
    nm = str(name or "").strip()
    low = nm.lower()
    if not low:
        return "Other"
    if low in EX_MUSCLE:
        return EX_MUSCLE[low]
    try:
        info = EXERCISES.get(nm) or EXERCISES.get(low)
        if isinstance(info, dict) and info.get("cardio"):
            return "Cardio"
    except Exception:
        pass
    for grp, words in MUSCLE_WORDS:
        for w in words:
            if w in low:
                return grp
    return "Other"


def muscle_xp():
    """({muscle: total XP}, {muscle: XP earned today}) from the saved workout log."""
    per_day = {}
    for r in st.session_state.workout:
        d = str(r.get("date", "") or "")
        if not d:
            continue
        nm = " ".join(str(r.get("exercise", "") or "").lower().split())
        if not nm:
            continue
        grp = exercise_muscle(nm)
        names = per_day.setdefault((grp, d), [])
        if nm not in names:
            names.append(nm)
    today = today_str()
    totals = {}
    today_tot = {}
    for (grp, d), names in per_day.items():
        x = XP_PER_EXERCISE * min(len(names), XP_EXERCISE_CAP)
        totals[grp] = totals.get(grp, 0) + x
        if d == today:
            today_tot[grp] = today_tot.get(grp, 0) + x
    return totals, today_tot


def muscle_level(xp):
    """(level number, level name, progress 0-1, XP to next level, next level number)."""
    idx = 0
    for i, need in enumerate(MUSCLE_LEVELS):
        if xp >= need:
            idx = i
    need = MUSCLE_LEVELS[idx]
    if idx + 1 < len(MUSCLE_LEVELS):
        nxt = MUSCLE_LEVELS[idx + 1]
        span = float(nxt - need)
        frac = (xp - need) / span if span > 0 else 1.0
        return idx + 1, LEVEL_NAMES[idx], max(0.0, min(1.0, frac)), max(0, nxt - xp), idx + 2
    return idx + 1, LEVEL_NAMES[idx], 1.0, 0, idx + 1


def go(page):
    st.session_state.page = page



# ----------------------------------------------------------------- workout player
import streamlit.components.v1 as components

PLY_REST = 60

EXIMG = "https://raw.githubusercontent.com/yuhonas/free-exercise-db/main/exercises/"

EX_CSS = """<style>
.exwrap{width:100%;max-width:330px;margin:0 auto;position:relative;aspect-ratio:16/10;border-radius:18px;overflow:hidden;
  background:#12161a;border:1px solid rgba(255,255,255,.10);box-shadow:0 20px 44px -24px rgba(0,0,0,.95);}
.exwrap img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block;}
.exwrap .exb{opacity:0;animation:exflip 2.4s steps(1,end) infinite;}
@keyframes exflip{0%,49.99%{opacity:0}50%,100%{opacity:1}}
.exband{position:absolute;inset:0;display:none;flex-direction:column;align-items:center;justify-content:center;
  gap:9px;background:linear-gradient(135deg,#1f2d21,#0d0f10);}
.exband .b-n{font-size:22px;font-weight:800;letter-spacing:-.02em;line-height:1.15;color:rgba(255,255,255,.88);
  text-align:center;padding:0 16px;}
.exband .b-g{font-size:10.5px;letter-spacing:.20em;font-weight:700;color:#c9f56d;}
.exwrap.dead .exband{display:flex;}
.exwrap.dead img{display:none;}
@media (prefers-reduced-motion: reduce){.exwrap .exb{animation:none;opacity:1;}}
</style>"""





EXID = {
    'Arm circles': 'Arm_Circles',
    'Backpack curl': 'Dumbbell_Bicep_Curl',
    'Backpack hammer curl': 'Hammer_Curls',
    'Backpack overhead extension': 'Seated_Triceps_Press',
    'Barbell curl': 'Barbell_Curl',
    'Barbell row': 'Bent_Over_Barbell_Row',
    'Barbell squat': 'Barbell_Squat',
    'Bench press': 'Barbell_Bench_Press_-_Medium_Grip',
    'Bicep curl': 'Dumbbell_Bicep_Curl',
    'Bodyweight squat': 'Bodyweight_Squat',
    'Bulgarian split squat': 'Split_Squat_with_Dumbbells',
    'Cable crossover': 'Cable_Crossover',
    'Calf raise': 'Calf_Raise_On_A_Dumbbell',
    'Chair dips': 'Bench_Dips',
    'Chest dips': 'Dips_-_Chest_Version',
    'Chest stretch': 'Dynamic_Chest_Stretch',
    'Chin-ups': 'Chin-Up',
    'Close-grip bench press': 'Close-Grip_Barbell_Bench_Press',
    'Concentration curl': 'Concentration_Curls',
    'Crunches': 'Crunches',
    'Cycling': 'Bicycling',
    'Deadlift': 'Barbell_Deadlift',
    'Decline push-ups': 'Decline_Push-Up',
    'Diamond push-ups': 'Close-Grip_Push-Up_off_of_a_Dumbbell',
    'Dumbbell bench press': 'Dumbbell_Bench_Press',
    'Dumbbell fly': 'Dumbbell_Flyes',
    'Dumbbell row': 'One-Arm_Dumbbell_Row',
    'Dumbbell shoulder press': 'Dumbbell_Shoulder_Press',
    'Front raise': 'Front_Dumbbell_Raise',
    'Front squat': 'Front_Barbell_Squat',
    'Glute bridge': 'Single_Leg_Glute_Bridge',
    'Goblet squat': 'Goblet_Squat',
    'Hammer curl': 'Hammer_Curls',
    'Hamstring stretch': 'Hamstring_Stretch',
    'Hip thrust': 'Barbell_Hip_Thrust',
    'Incline bench press': 'Barbell_Incline_Bench_Press_-_Medium_Grip',
    'Incline dumbbell curl': 'Incline_Dumbbell_Curl',
    'Incline push-ups': 'Incline_Push-Up',
    'Jump squats': 'Freehand_Jump_Squat',
    'Lat pulldown': 'Wide-Grip_Lat_Pulldown',
    'Lateral raise': 'Side_Lateral_Raise',
    'Leg curl': 'Lying_Leg_Curls',
    'Leg extension': 'Leg_Extensions',
    'Leg press': 'Leg_Press',
    'Leg raises': 'Flat_Bench_Lying_Leg_Raise',
    'Lunges': 'Dumbbell_Lunges',
    'Mountain climbers': 'Mountain_Climbers',
    'Overhead shoulder press': 'Barbell_Shoulder_Press',
    'Overhead tricep extension': 'Seated_Triceps_Press',
    'Plank': 'Plank',
    'Preacher curl': 'Preacher_Curl',
    'Pull-ups': 'Pullups',
    'Push-up to side plank': 'Push_Up_to_Side_Plank',
    'Push-ups': 'Pushups',
    'Quad stretch': 'Standing_Elevated_Quad_Stretch',
    'Rear delt fly': 'Reverse_Flyes',
    'Romanian deadlift': 'Romanian_Deadlift',
    'Running': 'Running_Treadmill',
    'Russian twist': 'Russian_Twist',
    'Seated cable row': 'Seated_Cable_Rows',
    'Shrugs': 'Dumbbell_Shrug',
    'Skipping rope': 'Rope_Jumping',
    'Skull crusher': 'EZ-Bar_Skullcrusher',
    'Squats': 'Bodyweight_Squat',
    'Stair climbing': 'Stairmaster',
    'Superman': 'Superman',
    'T-bar row': 'T-Bar_Row_with_Handle',
    'Table inverted row': 'Inverted_Row',
    'Towel curl': 'Dumbbell_Bicep_Curl',
    'Towel row': 'Inverted_Row',
    'Treadmill': 'Jogging_Treadmill',
    'Tricep dips': 'Dips_-_Triceps_Version',
    'Tricep pushdown': 'Triceps_Pushdown_-_Rope_Attachment',
    'Triceps kickback': 'Tricep_Dumbbell_Kickback',
    'Underhand table row': 'Inverted_Row_with_Straps',
    'Walking': 'Walking_Treadmill',
    'Wide push-ups': 'Push-Up_Wide',
}

EX_STEPS = {
    'Arm circles': ('Stand tall, arms out to the sides', 'Small circles first, then bigger', 'Both directions, keep breathing'),
    'Backpack curl': ('Hold the backpack by its top handle', 'Curl it up to your shoulder', 'Lower slowly, elbow stays still'),
    'Backpack hammer curl': ('Hold the bag, palm facing your body', 'Curl up with the elbow tucked in', 'Lower slowly'),
    'Backpack overhead extension': ('Hold the bag behind your head', 'Straighten your arms up overhead', 'Lower slowly behind your head'),
    'Barbell curl': ('Stand tall, bar in both hands', 'Curl it to your chest, elbows still', 'Lower slowly'),
    'Barbell row': ('Hinge forward, back straight, knees soft', 'Pull the bar to your belly', 'Lower it slowly'),
    'Barbell squat': ('Bar on your upper back, feet shoulder width', 'Sit down, chest up, knees out', 'Stand up and squeeze'),
    'Bench press': ('Lie on the bench, feet flat on the floor', 'Grip a little wider than your shoulders', 'Lower to mid chest, then press up'),
    'Bicep curl': ('Dumbbell in each hand, palms up', 'Curl up, elbows at your sides', 'Lower slowly'),
    'Bodyweight squat': ('Feet shoulder width, hands behind your head', 'Sit down until your thighs are level', 'Stand up tall'),
    'Bulgarian split squat': ('Back foot on a bench, front foot forward', 'Lower straight down, chest up', 'Stand up, push through the front heel'),
    'Burpees': ('Squat down, hands on the floor', 'Jump your feet back, then in', 'Stand up and jump'),
    'Cable crossover': ('Set both pulleys high', 'Step forward, arms wide and slightly bent', 'Pull the handles together in front'),
    'Calf raise': ('Balls of your feet on a step', 'Rise up on your toes as high as you can', 'Lower slowly'),
    'Chair dips': ('Hands on a chair behind you', 'Bend your elbows, lower your hips', 'Press back up'),
    'Chest dips': ('Hold the bars, arms straight', 'Lean forward a little and lower', 'Press back up, stop if shoulders hurt'),
    'Chest stretch': ('Stand tall, arms out to the sides', 'Open your arms back and lift your chest', 'Hold 30 seconds, breathe slowly'),
    'Chin-ups': ('Hang from the bar, palms facing you', 'Pull your chest up to the bar', 'Lower slowly all the way'),
    'Close-grip bench press': ('Lie on the bench, grip shoulder width', 'Lower the bar to your chest, elbows in', 'Press up'),
    'Concentration curl': ('Sit, elbow on your inner thigh', 'Curl the dumbbell to your shoulder', 'Lower slowly'),
    'Crunches': ('Lie on your back, knees bent', 'Lift your shoulders, not your neck', 'Lower slowly'),
    'Cycling': ('Set the seat to your hip height', 'Pedal at a steady pace', 'Sit tall and keep breathing'),
    'Deadlift': ('Bar over your feet, grip it', 'Chest up, back straight, stand up', 'Lower the bar the same way'),
    'Decline push-ups': ('Feet on a bench, hands on the floor', 'Lower your chest toward the floor', 'Push up, keep your body straight'),
    'Diamond push-ups': ('Hands close under your chest', 'Lower your chest to your hands', 'Push up, elbows stay close'),
    'Dumbbell bench press': ('Lie down, dumbbell in each hand', 'Lower them to the sides of your chest', 'Press up until your arms are straight'),
    'Dumbbell fly': ('Arms above your chest, small bend in elbows', 'Open your arms out to the sides', 'Bring them back together slowly'),
    'Dumbbell row': ('One knee and hand on the bench', 'Pull the dumbbell to your hip', 'Lower it slowly'),
    'Dumbbell shoulder press': ('Dumbbells at shoulder height', 'Press up until your arms are straight', 'Lower slowly'),
    'Front raise': ('Weights in front of your thighs', 'Raise straight to shoulder height', 'Lower slowly'),
    'Front squat': ('Bar on the front of your shoulders', 'Squat down, elbows high', 'Stand up tall'),
    'Glute bridge': ('Lie on your back, one foot flat, other leg up', 'Push through the flat heel, lift your hips', 'Lower slowly, then change legs'),
    'Goblet squat': ('Hold one weight at your chest', 'Squat down between your knees', 'Stand up'),
    'HIIT': ('Go hard for 30 seconds', 'Rest 30 seconds', 'Repeat, stop if you feel dizzy'),
    'Hammer curl': ('Palms facing each other', 'Curl up to your shoulders', 'Lower slowly'),
    'Hamstring stretch': ('Sit with one leg straight', 'Reach slowly toward your toes', 'Hold 30 seconds, do not bounce'),
    'High knees': ('Stand tall, belly tight', 'Run in place, knees to hip height', 'Land on the balls of your feet'),
    'Hip thrust': ('Back on a bench, weight on your hips', 'Lift your hips until your body is level', 'Lower slowly'),
    'Incline bench press': ('Set the bench to a slight incline', 'Lower the bar to your upper chest', 'Press up'),
    'Incline dumbbell curl': ('Sit back on an incline bench', 'Let your arms hang down', 'Curl up, keep your elbows still'),
    'Incline push-ups': ('Hands on a bench, feet on the floor', 'Lower your chest to the bench', 'Push back up in a straight line'),
    'Jump squats': ('Squat down a little, chest up', 'Jump straight up', 'Land soft with bent knees'),
    'Jumping jacks': ('Stand tall, arms at your sides', 'Jump, legs wide, arms overhead', 'Jump back to the start'),
    'Lat pulldown': ('Sit, knees under the pad', 'Pull the bar to your upper chest', 'Let it rise slowly'),
    'Lateral raise': ('Arms down, small bend in the elbows', 'Raise to shoulder height at the sides', 'Lower slowly'),
    'Leg curl': ('Lie face down, pad on your ankles', 'Curl your heels to your glutes', 'Lower slowly'),
    'Leg extension': ('Sit, shins behind the pad', 'Straighten your legs', 'Lower slowly, do not drop'),
    'Leg press': ('Feet on the platform, hip width', 'Lower until your knees are near your chest', 'Press out, do not lock your knees'),
    'Leg raises': ('Lie on your back, legs straight', 'Lift your legs up to the ceiling', 'Lower slowly, back stays flat'),
    'Leg swings': ('Hold a wall for balance', 'Swing one leg forward and back', 'Keep it slow and easy'),
    'Lunges': ('Stand tall, step forward', 'Lower your back knee toward the floor', 'Push back up to standing'),
    'Mountain climbers': ('Hands under your shoulders, body straight', 'Drive one knee to your chest', 'Switch legs fast, belly tight'),
    'Overhead shoulder press': ('Bar at shoulder height', 'Press straight up over your head', 'Lower back to your shoulders'),
    'Overhead tricep extension': ('Hold one weight behind your head', 'Straighten your arms up overhead', 'Lower slowly'),
    'Pike push-ups': ('Hips high, hands on the floor', 'Bend your elbows, lower your head', 'Press back up'),
    'Plank': ('Elbows under your shoulders, toes down', 'Body in one straight line', 'Hold, keep breathing'),
    'Preacher curl': ('Arms on the pad, bar in your hands', 'Curl up to your shoulders', 'Lower slowly all the way'),
    'Pull-ups': ('Hang from the bar, palms forward', 'Pull until your chin passes the bar', 'Lower slowly all the way'),
    'Push-up to side plank': ('Start in a push-up position', 'Do one push-up', 'Turn to one side, arm up, then switch'),
    'Push-ups': ('Hands under your shoulders, body straight', 'Lower your chest near the floor', 'Push back up, belly tight'),
    'Quad stretch': ('Stand on one leg, hold a wall', 'Pull your other foot to your glutes', 'Hold 30 seconds, knees together'),
    'Rear delt fly': ('Bend forward, chest up, arms hanging', 'Raise your arms out to the sides', 'Squeeze, then lower slowly'),
    'Romanian deadlift': ('Bar at your thighs, knees soft', 'Push your hips back, slide the bar down', 'Stand up, squeeze your glutes'),
    'Running': ('Start with a slow jog', 'Keep a pace where you can still talk', 'Slow to a walk at the end'),
    'Russian twist': ('Sit, lean back a little, back straight', 'Turn your chest side to side', 'Move slowly, do not rush'),
    'Seated cable row': ('Sit tall, feet on the platform', 'Pull the handle to your belly', 'Stretch your arms back out'),
    'Shrugs': ('Stand tall, weights at your sides', 'Lift your shoulders to your ears', 'Hold one second, lower slowly'),
    'Skipping rope': ('Rope behind you, hands at your hips', 'Jump small on the balls of your feet', 'Turn the rope at a steady pace'),
    'Skull crusher': ('Lie down, bar above your chest', 'Bend your elbows, lower to your forehead', 'Straighten your arms'),
    'Squats': ('Feet shoulder width, hands behind your head', 'Sit down until your thighs are level', 'Stand up tall'),
    'Stair climbing': ('Full foot on each step', 'Keep a steady pace', 'Hold the rail if you feel dizzy'),
    'Superman': ('Lie face down, arms forward', 'Lift your arms, chest and legs', 'Hold, then lower slowly'),
    'Swimming': ('Swim easy laps', 'Breathe calmly', 'Stop if you feel tired'),
    'T-bar row': ('Stand over the bar, chest up', 'Pull the handle to your belly', 'Lower with control'),
    'Table inverted row': ('Lie under a table, hold the edge', 'Pull your chest up to the table', 'Lower slowly'),
    'Towel curl': ('Towel under one foot, hold the ends', 'Curl up, push down with your foot', 'Lower slowly'),
    'Towel row': ('Loop a towel around a door handle', 'Hold both ends and lean back', 'Pull your chest to the door'),
    'Treadmill': ('Start slow, hold the rails if needed', 'Increase the speed little by little', 'Cool down before you stop'),
    'Tricep dips': ('Hands on the bars, arms straight', 'Bend your elbows, lower your body', 'Press back up'),
    'Tricep pushdown': ('Hold the rope at chest height', 'Push down until your arms are straight', 'Let it rise slowly'),
    'Triceps kickback': ('Bend forward, elbow at your side', 'Push the weight back until your arm is straight', 'Return slowly'),
    'Underhand table row': ('Hold the table edge, palms facing you', 'Pull your chest up', 'Lower slowly'),
    'Walking': ('Stand tall, arms swinging', 'Keep a fast, steady pace', 'Slow down at the end'),
    'Wall handstand hold': ('Kick up to the wall, arms straight', 'Keep your body tight', 'Come down slowly'),
    'Wall sit': ('Back flat on a wall', 'Slide down until knees are at 90 degrees', 'Hold, keep breathing'),
    'Wide push-ups': ('Hands wider than your shoulders', 'Lower slowly, elbows out', 'Push back up without sagging'),
    'Yoga': ('Move slowly into each pose', 'Breathe in and out deeply', 'Never force a stretch'),
}


def ex_photo_html(nm, grp=""):
    """Two real photos of the movement, start then end, flipping every 1.2s."""
    band = ("<div class='exband'><div class='b-n'>%s</div><div class='b-g'>%s</div></div>"
            % (nm, (grp or "Exercise").upper()))
    gid = EXID.get(nm)
    if not gid:
        return EX_CSS + "<div class='exwrap dead'>" + band + "</div>"
    a = EXIMG + gid + "/0.jpg"
    b = EXIMG + gid + "/1.jpg"
    return (EX_CSS + "<div class='exwrap'>" + band +
            "<img class='exa' src='" + a + "' alt='' onerror=\"this.parentNode.classList.add('dead')\">" +
            "<img class='exb' src='" + b + "' alt='' onerror=\"this.style.display='none'\">" +
            "</div>")


def ex_steps_html(nm):
    """Three short numbered steps under the exercise name."""
    three = EX_STEPS.get(nm)
    if not three:
        return "<div class='ply-tip'>%s</div>" % (PLY_TIPS.get(nm) or TIPS.get(nm, GENERIC_TIP))
    rows = "".join("<div class='st'><b>%d</b><span>%s</span></div>" % (k + 1, t)
                   for k, t in enumerate(three))
    return "<div class='ply-steps'>" + rows + "</div>"


PLY_CSS = """<style>
html,body,.stApp,[data-testid="stAppViewContainer"]{background:#08080a !important;}
.block-container{padding:0 18px !important; max-width:100% !important;}
[data-testid="stAppViewBlockContainer"]{padding-top:0 !important;}
[data-testid="stHeader"]{display:none !important;}
.ply-bg{position:fixed; inset:0; z-index:0; background-size:cover; background-position:center 22%; background-repeat:no-repeat;
  background-image:linear-gradient(180deg, rgba(8,8,10,.52) 0%, rgba(8,8,10,.72) 38%, rgba(8,8,10,.92) 72%, #08080a 100%), __PLY__;}
.st-key-ply_fig{position:fixed !important; top:40px !important; left:0 !important; right:0 !important; width:auto !important;
  z-index:2; text-align:center; pointer-events:none; padding:0 18px;}
.st-key-ply_fig .stMarkdown{width:100%;}
.ply-wrap{position:fixed !important; left:18px !important; right:18px !important; width:auto !important;
  bottom:calc(104px + env(safe-area-inset-bottom)); z-index:3; padding:0;}
.ply-wrap.resting{bottom:calc(206px + env(safe-area-inset-bottom)) !important;}
.ply-stage{display:inline-block; font-size:10px; letter-spacing:.16em; text-transform:uppercase; font-weight:700;
  color:#08130a; background:#c9f56d; border-radius:20px; padding:4px 10px; margin-bottom:10px;}
.ply-stage.warm{background:#f7f2ec;}
.ply-stage.stretch{background:#8ee36b;}
.ply-step{font-size:11px; letter-spacing:.20em; text-transform:uppercase; color:#c9f56d; font-weight:700;}
.ply-line{height:3px; border-radius:3px; background:rgba(255,255,255,.16); margin-top:12px; overflow:hidden;}
.ply-line i{display:block; height:100%; border-radius:3px; background:linear-gradient(90deg,#c9f56d,#63c94a);}
.ply-grp{font-size:12px; letter-spacing:.06em; color:#a89d92; margin-top:20px; text-transform:uppercase; font-weight:600;}
.ply-name{font-size:34px; font-weight:800; letter-spacing:-.035em; line-height:1.06; color:#fff; margin-top:8px;}
.ply-meta{font-size:15.5px; font-weight:600; color:rgba(255,255,255,.80); margin-top:14px;}
.ply-wt{display:inline-block; margin-top:16px; padding:10px 16px; border-radius:16px;
  background:rgba(20,22,26,.55); border:1px solid rgba(255,255,255,.12);
  -webkit-backdrop-filter:blur(16px); backdrop-filter:blur(16px);}
.ply-wt span{font-size:10.5px; letter-spacing:.14em; text-transform:uppercase; color:#c0b5a9; font-weight:700;}
.ply-wt b{font-size:19px; color:#f7f2ec; margin-left:9px; letter-spacing:-.02em;}
.ply-steps{margin-top:18px; padding-top:14px; border-top:1px solid rgba(255,255,255,.10);
  max-width:320px; display:flex; flex-direction:column; gap:7px;}
.ply-steps .st{display:flex; gap:10px; font-size:13px; line-height:1.36; color:rgba(255,255,255,.74);}
.ply-steps .st b{color:#c9f56d; font-weight:800; min-width:9px; font-variant-numeric:tabular-nums;}
.ply-tip{font-size:12.5px; color:rgba(255,255,255,.55); margin-top:22px; padding-top:15px;
  border-top:1px solid rgba(255,255,255,.10); line-height:1.45; max-width:300px;}
.st-key-ply_rest{position:fixed !important; left:14px !important; right:14px !important; width:auto !important; max-width:none !important; box-sizing:border-box !important; bottom:calc(86px + env(safe-area-inset-bottom)); z-index:56;}
.st-key-ply_rest div[data-testid="stHorizontalBlock"]{width:100% !important; gap:10px !important; align-items:center !important; flex-wrap:nowrap !important;}
.st-key-ply_rest .stButton>button{min-height:52px; border-radius:16px; background:rgba(20,22,26,.62) !important;
  border:1px solid rgba(255,255,255,.14) !important; color:#e9e2d9 !important;}
.st-key-ply_rest .stButton>button p{font-size:12.5px !important; font-weight:700 !important;}
.st-key-ply_bar{position:fixed !important; left:12px !important; right:12px !important; width:auto !important; max-width:none !important; box-sizing:border-box !important; bottom:calc(10px + env(safe-area-inset-bottom)); z-index:60;}
.st-key-ply_bar div[data-testid="stHorizontalBlock"]{width:100% !important; gap:8px !important; flex-wrap:nowrap !important; align-items:stretch !important;}
.st-key-ply_bar div[data-testid="stHorizontalBlock"]>div{width:0 !important; flex:1 1 0 !important; min-width:0 !important;}
.st-key-ply_bar .stButton>button{min-height:56px; padding:0 4px; border-radius:17px;
  background:rgba(24,27,32,.82) !important; border:1px solid rgba(255,255,255,.12) !important; color:#e9e2d9 !important;}
.st-key-ply_bar .stButton>button p{font-size:12.5px !important; font-weight:700 !important; white-space:nowrap;}
.st-key-ply_bar .stButton>button[kind="primary"]{background:linear-gradient(135deg,#8ee36b,#4ec037) !important;
  border:0 !important; color:#08130a !important; box-shadow:0 14px 30px -14px rgba(78,192,55,.9) !important;}
.st-key-ply_bar .stButton>button[kind="primary"] p{color:#08130a !important; font-weight:800 !important;}
.st-key-ply_bar .stButton>button:disabled{opacity:.38;}
.ply-fin{position:relative; z-index:3; padding:40px 6px 0;}
.ply-fin .k{font-size:11px; letter-spacing:.20em; text-transform:uppercase; color:#c9f56d; font-weight:700;}
.ply-fin .h{font-size:36px; font-weight:800; letter-spacing:-.04em; color:#fff; margin-top:12px; line-height:1.05;}
.ply-fin .s{font-size:13.5px; color:rgba(255,255,255,.62); margin-top:10px;}
.ply-stats{display:grid; grid-template-columns:1fr 1fr 1fr; gap:10px; margin-top:24px;}
.ply-stats div{background:rgba(20,22,26,.55); border:1px solid rgba(255,255,255,.12); border-radius:18px;
  padding:14px 12px; -webkit-backdrop-filter:blur(16px); backdrop-filter:blur(16px);}
.ply-stats span{display:block; font-size:10px; letter-spacing:.10em; text-transform:uppercase; color:#c0b5a9; font-weight:700;}
.ply-stats b{display:block; font-size:26px; font-weight:800; letter-spacing:-.03em; color:#fff; margin-top:8px;}
.ply-stats div.x b{color:#c9f56d;}
.ply-fin .flow{font-size:12.5px; color:rgba(255,255,255,.45); margin-top:22px;}
@media (min-width:760px){
  .ply-wrap{left:50% !important; right:auto !important; width:430px !important; transform:translateX(-50%) !important;}
  .st-key-ply_bar{left:50% !important; right:auto !important; width:430px !important; transform:translateX(-50%) !important;}
  .st-key-ply_rest{left:50% !important; right:auto !important; width:400px !important; transform:translateX(-50%) !important;}
  .ply-fin{max-width:520px; margin:0 auto;}
}
</style>"""


PLY_WARMUP = [("Arm circles", 30), ("Leg swings", 30), ("Bodyweight squat", 30), ("Jumping jacks", 30)]
PLY_STRETCH = [("Chest stretch", 30), ("Hamstring stretch", 30), ("Quad stretch", 30)]
HOME7 = [("Jump squats", 1, 45, "Home"), ("Bodyweight squat", 1, 45, "Home"), ("Push-ups", 1, 45, "Home"),
         ("Glute bridge", 1, 45, "Home"), ("Plank", 1, 45, "Home"), ("Mountain climbers", 1, 45, "Home"),
         ("Push-up to side plank", 1, 45, "Home")]


def _ply_timed(stage, pairs):
    return [{"st": stage, "nm": nm, "sets": 1, "reps": int(sec), "unit": "sec", "grp": stage, "log": False}
            for nm, sec in pairs]


def ply_start(items, nogym=False, plan_name="Workout", warm=True, cool=True, timed=False):
    seq = []
    if warm:
        seq += _ply_timed("Warm up", PLY_WARMUP if plan_name != "7 minute home workout" else PLY_WARMUP[:2])
    for nm, sets_n, reps_n, grp in items:
        if timed:
            unit = "sec"
        elif nm in EXERCISES and EXERCISES[nm]["cardio"]:
            unit = "min"
        elif nm in TIMED:
            unit = "sec"
        else:
            unit = "reps"
        seq.append({"st": "Main", "nm": nm, "sets": int(sets_n), "reps": int(reps_n),
                    "unit": unit, "grp": grp, "log": True})
    if cool:
        seq += _ply_timed("Stretch", PLY_STRETCH if plan_name != "7 minute home workout" else PLY_STRETCH[:2])
    st.session_state.ply = {
        "seq": seq, "idx": 0, "setno": 1, "rest_until": 0.0, "fin": False,
        "ids": {}, "wt": {}, "nogym": bool(nogym), "plan": plan_name,
    }
    st.session_state.ply_on = True


def ply_stop(to_home=True):
    st.session_state.ply_on = False
    st.session_state.ply = None
    if to_home:
        st.session_state.page = "Home"


def _ply_save_set(ply, idx, e, weight_n):
    rows = list(st.session_state.workout)
    rid = ply["ids"].get(str(idx))
    if rid is not None:
        for r in rows:
            if r["id"] == rid:
                r["sets"] = int(r["sets"]) + 1
                r["reps"] = int(e["reps"])
                r["weight"] = float(weight_n)
    else:
        rid = max([r["id"] for r in rows] + [0]) + 1
        rows.append({"id": rid, "date": today_str(), "time": now_local().strftime("%H:%M"),
                     "exercise": e["nm"], "sets": 1, "reps": int(e["reps"]), "weight": float(weight_n)})
        ply["ids"][str(idx)] = rid
    if not save_workout(rows):
        return False
    st.session_state.workout = rows
    return True


def _ply_advance(ply, idx, total):
    ply["rest_until"] = 0
    if idx + 1 >= total:
        ply["fin"] = True
        ply["idx"] = max(0, total - 1)
    else:
        ply["idx"] = idx + 1
        ply["setno"] = 1


def _ply_rest_html(secs):
    ms = int(max(1, secs) * 1000)
    return ("<style>html,body{margin:0;background:transparent;color:#fff;"
            "font-family:Inter,system-ui,-apple-system,sans-serif;}"
            ".w{height:78px;display:flex;flex-direction:column;justify-content:center;"
            "padding:0 16px;border-radius:16px;background:rgba(20,22,26,.62);"
            "border:1px solid rgba(255,255,255,.12);}"
            ".k{font-size:10px;letter-spacing:.20em;color:#c9f56d;font-weight:700;}"
            ".t{font-size:25px;font-weight:800;letter-spacing:-.02em;margin-top:2px;}"
            ".b{height:4px;border-radius:4px;background:rgba(255,255,255,.14);margin-top:9px;overflow:hidden;}"
            ".b i{display:block;height:100%;background:linear-gradient(90deg,#c9f56d,#63c94a);}"
            "</style><div class='w'><div class='k'>REST</div><div class='t' id='c'>0:00</div>"
            "<div class='b'><i id='p' style='width:100%'></i></div></div>"
            "<script>var end=Date.now()+" + str(ms) + ",tot=" + str(ms) + ";"
            "function tick(){var r=Math.max(0,end-Date.now());var s=Math.ceil(r/1000);"
            "document.getElementById('c').textContent=Math.floor(s/60)+':'+('0'+(s%60)).slice(-2);"
            "document.getElementById('p').style.width=(100*r/tot)+'%';}"
            "tick();setInterval(tick,250);</script>")


def _ply_finish(ply):
    rows = st.session_state.workout
    ids = set(ply.get("ids", {}).values())
    used = [r for r in rows if r["id"] in ids]
    ex_done = len(used)
    sets_done = sum(int(r["sets"]) for r in used)
    _grp = {}
    for r in used:
        _grp.setdefault(exercise_muscle(r["exercise"]), set()).add(str(r["exercise"]).strip().lower())
    xp = sum(XP_PER_EXERCISE * min(len(v), XP_EXERCISE_CAP) for v in _grp.values())
    if ex_done:
        saved_line = "%s is saved in your log." % ply.get("plan", "This workout")
    else:
        saved_line = "No sets were logged, so nothing was saved this time."
    st.markdown(
        "<div class='ply-fin'><div class='k'>Session complete</div>"
        "<div class='h'>Workout done.</div>"
        "<div class='s'>%s</div>"
        "<div class='ply-stats'>"
        "<div><span>Exercises</span><b>%d</b></div>"
        "<div><span>Sets</span><b>%d</b></div>"
        "<div class='x'><span>XP earned</span><b>%d</b></div>"
        "</div><div class='flow'>Warm up, workout and stretching all count as one session.</div></div>"
        % (saved_line, ex_done, sets_done, xp),
        unsafe_allow_html=True,
    )
    st.write("")
    with st.container(key="ply_bar"):
        c1, c2 = st.columns(2)
        if c1.button("Back to Home", key="ply_home", use_container_width=True, type="primary"):
            ply_stop(True)
            st.rerun()
        if c2.button("Workout page", key="ply_back", use_container_width=True):
            ply_stop(False)
            st.session_state.page = "Workout"
            st.rerun()


PLY_TIPS = {
    "Arm circles": "Small to big circles. Keep your shoulders relaxed.",
    "Leg swings": "Hold a wall. Swing each leg forward and back, then side to side.",
    "Bodyweight squat": "Feet shoulder width. Sit back, chest up, knees over toes.",
    "Jumping jacks": "Land soft on the balls of your feet. Keep a steady rhythm.",
    "Chest stretch": "Clasp your hands behind your back and lift your chest.",
    "Hamstring stretch": "Keep one leg straight, hinge from the hip, reach for your toes.",
    "Quad stretch": "Hold your ankle behind you, knees together, stand tall.",
    "Push-ups": "Straight line from head to heels. Elbows at 45 degrees.",
    "Glute bridge": "Push through your heels and squeeze at the top.",
    "Plank": "Squeeze your abs. Do not let your hips drop.",
    "Mountain climbers": "Drive your knees in fast and keep your hips low.",
    "High knees": "Stay tall, quick feet, knees to hip height.",
}


def ply_screen():
    ply = st.session_state.get("ply")
    st.markdown(PLY_CSS.replace("__PLY__", PHOTO_HOME), unsafe_allow_html=True)
    st.markdown("<div class='ply-bg'></div>", unsafe_allow_html=True)
    if not ply:
        st.session_state.ply_on = False
        return
    if ply.get("fin"):
        _ply_finish(ply)
        return
    prof = st.session_state.profile
    seq = ply["seq"]
    total = max(1, len(seq))
    idx = min(max(0, int(ply.get("idx", 0))), total - 1)
    e = seq[idx]
    tsets = max(1, int(e["sets"]))
    setno = min(max(1, int(ply.get("setno", 1))), tsets)
    if e["log"]:
        if str(idx) not in ply.get("wt", {}):
            if ply.get("nogym"):
                sug = 0.0
            else:
                try:
                    sug, _h = suggest_weight(e["nm"], prof["weight"], tsets, e["reps"], st.session_state.workout, set())
                except Exception:
                    sug = 0.0
            ply.setdefault("wt", {})[str(idx)] = float(sug)
        wt = float(ply.get("wt", {}).get(str(idx), 0.0))
    else:
        wt = 0.0
    if e["unit"] == "sec":
        target = "%d sec" % e["reps"]
    elif e["unit"] == "min":
        target = "%d min" % e["reps"]
    else:
        target = "%d reps" % e["reps"]
    if e["log"]:
        meta = "Set %d of %d &middot; %s" % (setno, tsets, target)
    else:
        meta = target
    with st.container(key="ply_fig"):
        st.markdown(ex_photo_html(e["nm"], e["grp"]), unsafe_allow_html=True)
    pct = 100.0 * (idx + 1) / total
    resting0 = float(ply.get("rest_until", 0) or 0) > time.time()
    cls_st = "warm" if e["st"] == "Warm up" else ("stretch" if e["st"] == "Stretch" else "")
    wtxt = ("Body weight" if wt <= 0 else ("%g kg" % wt))
    _cls = " resting" if resting0 else ""
    grp_html = ("<div class='ply-grp'>%s</div>" % e["grp"]) if e["log"] else ""
    chip_html = ("<div class='ply-wt'><span>Weight</span><b>%s</b></div>" % wtxt) if (e["log"] and wt > 0) else ""
    st.markdown(
        ("<div class='ply-wrap%s'>"
         "<div class='ply-stage %s'>%s</div>"
         "<div class='ply-step'>Exercise %d of %d</div>"
         "<div class='ply-line'><i style='width:%.1f%%'></i></div>"
         "%s<div class='ply-name'>%s</div>"
         "<div class='ply-meta'>%s</div>%s%s"
         "</div>") % (_cls, cls_st, e["st"], idx + 1, total, pct, grp_html, e["nm"], meta,
                       chip_html, ex_steps_html(e["nm"])),
        unsafe_allow_html=True,
    )
    if resting0:
        with st.container(key="ply_rest"):
            c1, c2 = st.columns([2, 1])
            with c1:
                components.html(_ply_rest_html(ply["rest_until"] - time.time()), height=78, scrolling=False)
            with c2:
                if st.button("Skip rest", key="ply_skiprest", use_container_width=True):
                    ply["rest_until"] = 0
                    st.rerun()
    last = idx >= total - 1
    with st.container(key="ply_bar"):
        b1, b2, b3, b4 = st.columns(4)
        if b1.button("Previous", key="ply_prev", use_container_width=True, disabled=(idx == 0)):
            ply["idx"] = max(0, idx - 1)
            ply["setno"] = 1
            ply["rest_until"] = 0
            st.rerun()
        if b2.button("Skip", key="ply_skip", use_container_width=True):
            _ply_advance(ply, idx, total)
            st.rerun()
        if b3.button("Done set" if e["log"] else "Done", key="ply_done", use_container_width=True, type="primary"):
            if e["log"]:
                ok = _ply_save_set(ply, idx, e, wt)
            else:
                ok = True
            if ok:
                if setno >= tsets:
                    _ply_advance(ply, idx, total)
                else:
                    ply["setno"] = setno + 1
                    ply["rest_until"] = time.time() + PLY_REST
            st.rerun()
        if b4.button("Finish" if last else "Next", key="ply_next", use_container_width=True):
            if last:
                ply["fin"] = True
            else:
                _ply_advance(ply, idx, total)
            st.rerun()



def next_plan(goal):
    """The next training day from the plan: today if not trained yet, else the next one."""
    today = now_local().weekday()
    skip = 1 if today_workout() else 0
    for i in range(7):
        d = (today + skip + i) % 7
        t, its = day_plan(goal, d)
        if its:
            return d, t, its
    return today, "Rest", []


def mu_next_card(title, day_name, count, streak):
    tail = " &middot; %d day streak" % streak if streak else ""
    st.markdown(
        "<div class='mu-next'><div class='mu-nl'>Next workout</div>"
        "<div class='mu-nt'>%s</div>"
        "<div class='mu-ns'>%s &middot; %d exercises</div>"
        "<div class='mu-nk'>%s</div></div>" % (title, day_name, count, "Ready when you are" + tail),
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------- nav bar
def top_bar():
    try:
        sk = streak_days()
    except Exception:
        sk = 0
    badge = ("%d day%s"% (sk,""if sk == 1 else"s")) if sk else"Start today"
    st.markdown(
        '<div class="mu-top">'
        '<svg width="26" height="26" viewBox="0 0 24 24" aria-hidden="true">'
        '<rect x="2" y="9.5" width="2.5" height="5" rx="1" fill="#22c55e"/>'
        '<rect x="19.5" y="9.5" width="2.5" height="5" rx="1" fill="#22c55e"/>'
        '<rect x="5" y="7" width="2.5" height="10" rx="1" fill="#22c55e"/>'
        '<rect x="16.5" y="7" width="2.5" height="10" rx="1" fill="#22c55e"/>'
        '<rect x="8" y="10.75" width="8" height="2.5" rx="1.25" fill="#22c55e"/>'
        '</svg>'
        '<span class="mu-name">%s</span><span class="mu-streak">%s</span></div>'
        % (APP_NAME, badge),
        unsafe_allow_html=True,
    )


if st.session_state.get("ply_on"):
    ply_screen()
    st.stop()

top_bar()

PAGES = [
    ("Home", "Home"),
    ("Add Food", "Add"),
    ("My Day", "Day"),
    ("Progress", "Stats"),
    ("Workout", "Train"),
    ("Profile", "You"),
]
with st.container(key="mu_nav"):
    cols = st.columns(6)
    for i, (key, label) in enumerate(PAGES):
        cols[i].button(
            label,
            key="nav_" + key,
            on_click=go,
            args=(key,),
            use_container_width=True,
            type="primary" if st.session_state.page == key else "secondary",
        )

if not st.session_state.save_ok:
    st.warning(
        "Could not save to a file here. Your data stays only while this page is open."
    )

prof = st.session_state.profile
bmi, bmr, tdee, target, ptarget = calc(prof)
pmax = protein_range(prof)[1]
rows = today_rows()
eaten = sum(r["kcal"] for r in rows)
peaten = sum(r["protein"] for r in rows)

page = st.session_state.page

# -------------------------------------------------------------------- HOME
if page == "Home":
    mu_hero("Hello, %s" % st.session_state.user,
            now_local().strftime("%A, %d %B %Y"), quote_of_the_day())
    remaining = target - eaten
    mu_home_cards(eaten, target, remaining, peaten, ptarget, bmi, bmi_label(bmi))
    if remaining < 0:
        st.error("You are %d calories over today's target." % round(-remaining))
    if peaten < ptarget:
        st.info("Protein left: %d g" % round(ptarget - peaten))
    else:
        st.success("Protein target done!")
    _nx_d, _nx_t, _nx_items = next_plan(prof["goal"])
    try:
        _sk = streak_days()
    except Exception:
        _sk = 0
    mu_next_card(_nx_t, DAY_NAMES[_nx_d], len(_nx_items), _sk)
    if _nx_t in GROUPS:
        if st.button("Start %s" % _nx_t, key="home_next", use_container_width=True):
            st.session_state.mg_pick = [_nx_t]
            st.session_state.page = "Workout"
            st.rerun()
    else:
        st.button("Open Workout", key="home_next_rest", on_click=go, args=("Workout",), use_container_width=True)
    st.write("")
    with st.container(key="mu_progcard"):
        gs = goal_status(prof)
        if gs:
            g_start, g_cur, g_tar, g_pct = gs
            st.subheader("Goal: %g kg to %g kg"% (g_cur, g_tar))
            st.progress(g_pct)
            if g_pct >= 1.0:
                st.success("Goal reached!")
            else:
                st.caption("%d%% there (started at %g kg)" % (round(g_pct * 100), g_start))
        else:
            st.caption("Set a target weight in Profile to see your goal bar.")
        sk = streak_days()
        if sk > 0:
            st.subheader("%d day streak"% sk)
        else:
            st.subheader("No streak yet")
            st.caption("Log food or a workout today to start your streak.")
        st.subheader(" Your muscles")
        m_totals, m_today = muscle_xp()
        started = [m for m in MUSCLES if m_totals.get(m, 0) > 0]
        if not started:
            st.info("No muscle XP yet. Log a workout and every muscle you train gets its own XP and level.")
        else:
            seen = st.session_state.get("muscle_levels_seen")
            if not isinstance(seen, dict):
                seen = {}
            total_levels = 0
            for m in started:
                m_xp = m_totals.get(m, 0)
                lv_no, lv_name, lv_frac, lv_to_next, lv_next = muscle_level(m_xp)
                total_levels += lv_no
                st.markdown("**%s** - Level %d %s" % (m, lv_no, lv_name))
                st.progress(lv_frac)
                bits = "%d XP" % m_xp
                if m_today.get(m, 0) > 0:
                    bits += " \u00b7 %d XP today" % m_today[m]
                if lv_to_next > 0:
                    bits += " \u00b7 %d XP to Level %d" % (lv_to_next, lv_next)
                else:
                    bits += " \u00b7 top level"
                st.caption(bits)
                prev = seen.get(m)
                if prev is not None and lv_no > int(prev):
                    st.success(" %s reached Level %d - %s!" % (m, lv_no, lv_name))
                    try:
                        st.balloons()
                    except Exception:
                        pass
                seen[m] = lv_no
            st.session_state.muscle_levels_seen = seen
            st.caption("%d of %d muscles started \u00b7 %d levels in total."
                       % (len(started), len(MUSCLES), total_levels))
            not_started = [m for m in MUSCLES if m not in started]
            if not_started:
                st.caption("Not started yet: %s" % ", ".join(not_started))
        with st.expander("How XP works"):
            st.write("Every muscle has its own XP and level. Each different exercise you log gives that "
                     "muscle 15 XP, up to 6 exercises per muscle in a day. Food, water, weight and "
                     "streaks do not change levels.")
        st.write("")
    glasses = st.session_state.water.get(today_str(), 0)
    st.subheader("Water: %d/%d glasses"% (glasses, WATER_TARGET))
    st.progress(min(1.0, glasses / float(WATER_TARGET)))
    w1, w2 = st.columns([3, 1])
    w1.button("+1 glass", key="water_add", on_click=add_water, args=(1,), use_container_width=True)
    w2.button("−1", key="water_sub", on_click=add_water, args=(-1,), use_container_width=True)
    if glasses >= WATER_TARGET:
        st.success("Water target done!")
    st.write("")
    st.button("Add food now", on_click=go, args=("Add Food",), use_container_width=True)
    st.button("Not you? Switch user", key="switch_home", on_click=switch_user, use_container_width=True)

# --------------------------------------------------------------- ADD FOOD
elif page == "Add Food":
    mu_band("Add Food")
    st.caption(""+ quote_for(1))
    # ---- photo of the meal (AI)
    with st.expander("Photo of your meal (AI)", expanded=False):
        pkey = photo_api_key()
        if not pkey:
            st.info("Photo mode is not set up yet. You can still add food by typing below.")
        else:
            st.caption("Take a photo or choose one. The AI guesses the foods and amounts.")
            st.warning("Privacy: your photo is sent to Google AI to read the food."
                       "Google may keep it and may use it to improve its products. "
                       "Take food-only photos. No people, faces, names or personal papers in the picture.")
            src_mode = st.radio("Photo from", ["Camera", "Gallery"], horizontal=True, key="photo_src")
            img = None
            if src_mode == "Camera":
                img = st.camera_input("Take a photo of your plate", key="photo_cam")
            else:
                img = st.file_uploader("Choose a photo", type=["jpg", "jpeg", "png", "webp"], key="photo_upl")
            if img is not None:
                if st.button("Find the foods", use_container_width=True, key="photo_go"):
                    raw = img.getvalue()
                    mime = getattr(img, "type", "") or "image/jpeg"
                    if len(raw) > 7000000:
                        st.error("The photo is too big. Please use a smaller photo.")
                    else:
                        with st.spinner("Looking at your meal..."):
                            txt, err = ask_gemini_photo(raw, mime, pkey)
                        if err:
                            st.error(err)
                            if st.session_state.get("photo_detail"):
                                st.caption("Details: " + st.session_state.photo_detail)
                        else:
                            its = parse_meal_json(txt)
                            if not its:
                                st.warning("I could not find food in this photo. Try a clearer photo, or add the food by typing.")
                            else:
                                st.session_state.photo_rows = photo_rows_from_items(its)
                                st.session_state.photo_ver = st.session_state.get("photo_ver", 0) + 1
            prows = st.session_state.get("photo_rows") or []
            if prows:
                st.markdown("**AI estimate - check the grams**")
                base = pd.DataFrame([{"Keep": True, "Food": r["name"], "Grams": float(r["grams"])} for r in prows])
                ed = st.data_editor(base, hide_index=True, use_container_width=True, num_rows="fixed",
                                    key="photo_edit_%d" % st.session_state.get("photo_ver", 0))
                calc = []
                for i, r in enumerate(prows):
                    try:
                        keep = bool(ed.iloc[i]["Keep"])
                        g = float(ed.iloc[i]["Grams"])
                        nm = str(ed.iloc[i]["Food"]).strip() or r["name"]
                    except Exception:
                        keep, g, nm = True, float(r["grams"]), r["name"]
                    if g != g or g <= 0:
                        keep = False
                    if not keep:
                        continue
                    g = min(g, 3000.0)
                    calc.append({"Food": nm, "Grams": round(g), "Calories": round(g * r["k100"] / 100.0),
                                 "Protein (g)": round(g * r["p100"] / 100.0, 1),
                                 "Carbs (g)": round(g * r["c100"] / 100.0, 1),
                                 "Fat (g)": round(g * r["f100"] / 100.0, 1), "From": r["src"]})
                if calc:
                    mu_table(pd.DataFrame(calc))
                    st.caption("Untick Keep to remove an item. Change the grams if the AI guessed wrong. "
                               "These numbers are an AI estimate - check the grams.")
                    st.subheader("%d calories, %.1f g protein" % (sum(c["Calories"] for c in calc), sum(c["Protein (g)"] for c in calc)))
                    if st.button("Add to log", use_container_width=True, key="photo_add"):
                        new_rows = list(st.session_state.log)
                        for c in calc:
                            new_id = max([r["id"] for r in new_rows] + [0]) + 1
                            new_rows.append({
                                "id": new_id, "date": today_str(), "time": now_local().strftime("%H:%M"),
                                "food": c["Food"], "qty": float(c["Grams"]), "unit": "grams",
                                "kcal": float(c["Calories"]), "protein": float(c["Protein (g)"]),
                            })
                        if save_log(new_rows):
                            st.session_state.log = new_rows
                            st.session_state.photo_rows = []
                            st.success("Added %d item%s to your day." % (len(calc), "" if len(calc) == 1 else "s"))
                else:
                    st.caption("Nothing is ticked. Tick Keep for the foods you ate.")
                if st.button("Clear", key="photo_clear"):
                    st.session_state.photo_rows = []
                    rerun_app()
    st.markdown("**Or type the food:**")
    q = st.text_input("Type the food name (example: dosa, egg, maggi, amul)").strip().lower()
    names = sorted(FOODS.keys())
    opts = []   # each: label, kcal per 100, protein per 100, units
    if q:
        hits = [n for n in names if q in n.lower() or any(q in a for a in FOODS[n]["aliases"])]
        words = [w for w in q.split() if len(w) >= 3]
        if not hits and words:
            hits = [n for n in names if any(w in n.lower() or any(w in a for a in FOODS[n]["aliases"]) for w in words)]
    else:
        hits = names
    for n in hits:
        opts.append({"label": n, "kcal": FOODS[n]["kcal"], "protein": FOODS[n]["protein"], "units": FOODS[n]["units"], "src": "MuscleUp list"})
    have = set(o["label"].lower() for o in opts)
    big_db = load_big_db()
    if q:
        for o in search_big_db(q):
            if o["label"].lower() not in have:
                have.add(o["label"].lower())
                opts.append(o)
        cache = st.session_state.setdefault("online_cache", {})
        for o in cache.get(q, []):
            if o["label"].lower() not in have:
                have.add(o["label"].lower())
                opts.append(o)
        if len(opts) < 6:
            if q in cache:
                if not cache[q]:
                    st.caption("Nothing more found online for this name.")
            elif st.button("Search online for more", use_container_width=True, key="online_go"):
                wait = 3 - (time.time() - st.session_state.get("online_last", 0))
                if wait > 0:
                    time.sleep(wait)
                st.session_state.online_last = time.time()
                with st.spinner("Searching online..."):
                    found, oerr = search_online(q)
                if oerr:
                    st.warning(oerr)
                else:
                    cache[q] = found
                    rerun_app()
    elif big_db is not None:
        st.caption("Type a name to search %s foods and products (Indian foods, brands like Maggi, Amul, Parle)." % format(len(big_db) + len(FOODS), ","))
    if not opts:
        st.warning("Food not found. Try another word.")
    else:
        pick_i = st.selectbox("Choose food (%d found)" % len(opts), list(range(len(opts))),
                              format_func=lambda i: opts[i]["label"] if opts[i]["src"] in ("MuscleUp list",) else opts[i]["label"] + "  (" + ("online" if opts[i]["src"] == "Online" else "list") + ")")
        food_name = opts[pick_i]["label"]
        food = opts[pick_i]
        own_units = list(food["units"].keys())
        ordered = own_units + ["grams", "ml"]
        c1, c2 = st.columns(2)
        unit = c1.selectbox("Unit", ordered)
        is_weight = unit in ("grams", "ml")
        default_qty = 100.0 if is_weight else 1.0
        qty = c2.number_input("How many?", min_value=0.0, max_value=5000.0, value=default_qty, step=0.5)
        grams = qty if is_weight else qty * food["units"][unit]
        kcal = grams * food["kcal"] / 100.0
        prot = grams * food["protein"] / 100.0
        st.subheader("%d calories, %.1f g protein" % (round(kcal), prot))
        if unit == "ml":
            st.caption("About %d ml (counted like %d grams)" % (round(qty), round(grams)))
        else:
            st.caption("About %d grams in total" % round(grams))
        if food["src"] not in ("MuscleUp list", "IFCT", "USDA"):
            st.caption("Packed food data comes from other people. Check the label if you can.")
        if st.button("Add to my day", use_container_width=True, type="primary"):
            if qty <= 0:
                st.error("Quantity must be more than 0.")
            else:
                new_id = max([r["id"] for r in st.session_state.log] + [0]) + 1
                new_rows = list(st.session_state.log)
                new_rows.append(
                    {
                        "id": new_id,
                        "date": today_str(),
                        "time": now_local().strftime("%H:%M"),
                        "food": food_name,
                        "qty": qty,
                        "unit": unit,
                        "kcal": round(kcal, 1),
                        "protein": round(prot, 1),
                    }
                )
                if save_log(new_rows):
                    st.session_state.log = new_rows
                    st.success("Added: %s" % food_name)
    st.write("")
    st.caption("Today so far: %d calories, %d g protein" % (round(eaten), round(peaten)))
    st.caption("Food data: Open Food Facts (ODbL, openfoodfacts.org), USDA FoodData Central (public domain), IFCT 2017 (ICMR-National Institute of Nutrition).")

# ----------------------------------------------------------------- MY DAY
elif page == "My Day":
    mu_band("My Day")
    st.caption(""+ quote_for(2))
    if not rows:
        st.info("You have not added any food today.")
        st.button("Add food", on_click=go, args=("Add Food",), use_container_width=True)
    else:
        df = pd.DataFrame(
            [
                {
                    "Time": r["time"],
                    "Food": "%s (%g %s)" % (r["food"], r["qty"], r["unit"]),
                    "Calories": round(r["kcal"]),
                    "Protein": round(r["protein"], 1),
                }
                for r in rows
            ]
        )
        mu_table(df)
        stat_card("Total calories", "%d" % round(eaten), "target %d" % round(target), None, st)
        stat_card("Total protein", "%d g" % round(peaten), "target %d g" % round(ptarget), None, st)
        st.divider()
        st.subheader("Remove food")
        if st.button("Undo last item", use_container_width=True):
            last_id = rows[-1]["id"]
            new_rows = [r for r in st.session_state.log if r["id"] != last_id]
            if save_log(new_rows):
                st.session_state.log = new_rows
                st.success("Removed the last item.")
                st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()
        labels = {r["id"]: "%s  %s  (%s %g %s, %d cal)" % (r["time"], r["food"], "", r["qty"], r["unit"], round(r["kcal"])) for r in rows}
        pick = st.selectbox("Or choose one to delete", list(labels.keys()), format_func=lambda i: labels[i])
        if st.button("Delete this item", use_container_width=True):
            new_rows = [r for r in st.session_state.log if r["id"] != pick]
            if save_log(new_rows):
                st.session_state.log = new_rows
                st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()
        with st.expander("Clear the whole day"):
            if st.button("Delete everything from today", use_container_width=True):
                t = today_str()
                new_rows = [r for r in st.session_state.log if r["date"] != t]
                if save_log(new_rows):
                    st.session_state.log = new_rows
                    st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()

# ---------------------------------------------------------------- WORKOUT
elif page == "Workout":
    mu_band("Workout")

    def is_cardio(name):
        return name in EXERCISES and EXERCISES[name]["cardio"]

    def reps_text(name, reps):
        if is_cardio(name):
            return "%d min" % reps
        if name in TIMED:
            return "%d sec" % reps
        return str(reps)


    def save_entry(name, sets_n, reps_n, weight_n):
        new_id = max([r["id"] for r in st.session_state.workout] + [0]) + 1
        entry = {
            "id": new_id,
            "date": today_str(),
            "time": now_local().strftime("%H:%M"),
            "exercise": name,
            "sets": int(sets_n),
            "reps": int(reps_n),
            "weight": float(weight_n),
        }
        new_rows = list(st.session_state.workout) + [entry]
        if not save_workout(new_rows):
            return False
        st.session_state.workout = new_rows
        return True

    def rerun_now():
        st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()

    # forget an old guided run when the day changes
    if st.session_state.get("guide_date") != today_str():
        st.session_state.guide_date = today_str()
        st.session_state.guide_started = False
        st.session_state.guide_idx = 0
        st.session_state.pop("mg_pick", None)
        st.session_state.pop("mg_saved", None)
        st.session_state.pop("no_gym", None)
        st.session_state.pop("no_gym_saved", None)

    weekday = now_local().weekday()
    title, sched_items = day_plan(prof["goal"], weekday)
    default_groups = [title] if title in GROUPS else []
    if "mg_pick" not in st.session_state:
        st.session_state.mg_pick = list(st.session_state.get("mg_saved", default_groups))
    st.caption("%s, goal: %s" % (now_local().strftime("%A"), prof["goal"]))
    if not st.session_state.guide_started:
        st.info(""+ quote_for(5))

    wrows = today_workout()
    items = st.session_state.get("guide_items", []) if st.session_state.guide_started else []

    # ---------- guided workout
    if not st.session_state.guide_started:
        if not sched_items:
            st.subheader("Rest day")
            st.info("Today is a rest day in your plan. Walk, stretch and sleep well. You can still pick muscles below and train if you want.")
        else:
            st.subheader("Today in your plan: %s" % title)
        picked = st.multiselect("What do you want to train today? (pick 1 to 3)", GROUPS, key="mg_pick")
        st.session_state.mg_saved = list(picked)
        if "no_gym" not in st.session_state:
            st.session_state.no_gym = bool(st.session_state.get("no_gym_saved", False))
        no_gym = st.checkbox("No gym today? Use no-equipment exercises (hostel room)", key="no_gym")
        st.session_state.no_gym_saved = bool(no_gym)
        chosen = [g for g in GROUPS if g in picked]
        sel_items = plan_for_groups(prof["goal"], chosen, no_gym)
        too_many = len(chosen) > 3
        if too_many:
            st.warning("Pick at most 3 groups.")
        # ---- pick the exercises for today: every one ticked until he unticks it
        head = st.container()
        picked_names = []
        _seen = set()
        if sel_items:
            if st.session_state.get("tick_day") != today_str():
                st.session_state.tick_day = today_str()
                st.session_state.ticks = {}
            ticks = st.session_state.get("ticks") or {}
            groups_in_order = []
            for nm, sn, rn, g in sel_items:
                if g not in groups_in_order:
                    groups_in_order.append(g)
            for g in groups_in_order:
                rows_g = [(nm, sn, rn) for nm, sn, rn, gg in sel_items if gg == g]
                def _tick_on(nm, _g=g):
                    _k = "%s|%s" % (_g, nm)
                    return bool(st.session_state.get("tick_" + _k, ticks.get(_k, True)))
                n_on = sum(1 for nm, sn, rn in rows_g if _tick_on(nm))
                with st.expander("%s \u00b7 %d of %d picked" % (g, n_on, len(rows_g)), expanded=True):
                    with st.container(key="exbox_" + g.replace(" ", "_")):
                        for nm, sn, rn in rows_g:
                            k = "%s|%s" % (g, nm)
                            on = st.checkbox(nm, value=bool(ticks.get(k, True)), key="tick_" + k)
                            ticks[k] = on
                            if is_cardio(nm):
                                hint = TIPS.get(nm) or ("%d min at a steady pace." % rn)
                            elif nm in TIMED:
                                hint = TIPS.get(nm) or ("Hold %d seconds." % rn)
                            else:
                                hint = TIPS.get(nm) or ("%d sets of %d reps." % (sn, rn))
                            st.caption(hint)
                            if on and nm not in _seen:
                                _seen.add(nm)
                                picked_names.append(nm)
            st.session_state.ticks = ticks
        start_items = [it for it in sel_items if it[0] in set(picked_names)]
        with head:
            if sel_items:
                st.markdown("<div class='pickline'><b>%d of %d picked</b>"
                            "<span>Untick anything you are not doing today.</span></div>"
                            % (len(picked_names), len({nm for nm, sn, rn, g in sel_items})),
                            unsafe_allow_html=True)
            if not chosen:
                st.caption("Pick at least one group to start.")
            elif not too_many and not picked_names:
                st.caption("Tick at least one exercise to start.")
            if st.button("Start workout", use_container_width=True, type="primary",
                         disabled=(not chosen or too_many or not picked_names)):
                st.session_state.guide_run = st.session_state.get("guide_run", 0) + 1
                st.session_state.celebrated = False
                ply_start(start_items, bool(no_gym),
                          plan_name="%s workout" % (chosen[0] if len(chosen) == 1 else "Gym"))
                rerun_now()
        if st.button("7 minute home workout, no equipment", key="home7", use_container_width=True):
            ply_start(HOME7, True, plan_name="7 minute home workout", timed=True)
            rerun_now()
        st.caption("The 7 minute one needs no gym: 2 warm up moves, 7 exercises, 2 stretches.")
    else:
        total = len(items)
        idx = st.session_state.guide_idx
        if idx >= total:
            st.success("Workout complete! Great job.")
            st.markdown("###"+ celebrate_line())
            if wrows and not st.session_state.get("celebrated", False):
                st.session_state.celebrated = True
                st.balloons()
            st.subheader("What you did today")
            if not wrows:
                st.write("You skipped everything today. That is okay. Try again tomorrow.")
            for r in wrows:
                if is_cardio(r["exercise"]):
                    st.write("%s - %d min"% (r["exercise"], r["reps"]))
                else:
                    wtxt = "body weight" if r["weight"] == 0 else "%g kg" % r["weight"]
                    st.write("%s - %d x %s, %s"% (r["exercise"], r["sets"], reps_text(r["exercise"], r["reps"]), wtxt))
            if wrows:
                kc = estimate_kcal(wrows, prof["weight"])
                st.subheader("You burned about %d kcal today"% kc)
                st.caption("Estimate only. Real numbers depend on your body and effort.")
                grp_list = []
                for it in items:
                    if it[3] not in grp_list:
                        grp_list.append(it[3])
                grp_key = "|".join(grp_list)
                st.subheader("How was it?")
                current = ""
                for r in st.session_state.ratings:
                    if r["date"] == today_str() and r["groups"] == grp_key:
                        current = r["rating"]
                rc1, rc2, rc3 = st.columns(3)
                chosen_rating = ""
                if rc1.button("Easy", key="rate_easy", use_container_width=True):
                    chosen_rating = "Easy"
                if rc2.button("Just right", key="rate_ok", use_container_width=True):
                    chosen_rating = "Just right"
                if rc3.button("Too hard", key="rate_hard", use_container_width=True):
                    chosen_rating = "Too hard"
                if chosen_rating:
                    new_r = [r for r in st.session_state.ratings if not (r["date"] == today_str() and r["groups"] == grp_key)]
                    new_r.append({"date": today_str(), "rating": chosen_rating, "groups": grp_key})
                    if save_rating(new_r):
                        st.session_state.ratings = new_r
                        current = chosen_rating
                if current == "Too hard":
                    st.info("Thanks! Got it. Next time I will keep your weights the same for these muscles.")
                elif current == "Easy":
                    st.info("Thanks! Got it. If you hit all your reps, weights will keep going up.")
                elif current == "Just right":
                    st.info("Thanks! Got it. Perfect level, keep going.")
            if st.button("Start again", use_container_width=True):
                st.session_state.celebrated = False
                st.session_state.guide_started = False
                st.session_state.guide_idx = 0
                rerun_now()
        else:
            nm, tsets, treps, grp = items[idx]
            st.subheader("Exercise %d of %d" % (idx + 1, total))
            st.caption("Muscle group: %s" % grp)
            st.info(""+ quote_for(6 + idx))
            st.progress(idx / float(total))
            st.markdown("## " + nm)
            exercise_visual(nm)
            st.caption("Form tip: " + TIPS.get(nm, GENERIC_TIP))
            k = "%s_%d_%d_%s" % (today_str(), st.session_state.get("guide_run", 0), idx, slug)
            if is_cardio(nm):
                st.write("Target: **%d minutes**" % treps)
                minutes = st.number_input("Minutes you did", min_value=0, max_value=600, value=int(treps), step=1, key="g_min_" + k)
                g_sets, g_reps, g_wt = 1, int(minutes), 0.0
            else:
                st.write("Target: **%d sets x %s**" % (tsets, reps_text(nm, treps)))
                c1, c2 = st.columns(2)
                g_sets = c1.number_input("Sets you did", min_value=0, max_value=20, value=int(tsets), step=1, key="g_sets_" + k)
                g_reps = c2.number_input(
                    "Seconds in each set" if nm in TIMED else "Reps in each set",
                    min_value=0, max_value=500, value=int(treps), step=1, key="g_reps_" + k,
                )
                if st.session_state.get("guide_nogym", False):
                    sug, sug_hint = 0.0, "No equipment today."
                else:
                    holds = set(
                        r["date"] for r in st.session_state.get("ratings", [])
                        if r["rating"] == "Too hard" and grp in r["groups"].split("|")
                    )
                    sug, sug_hint = suggest_weight(nm, prof["weight"], tsets, treps, st.session_state.workout, holds)
                if sug > 0:
                    st.write("**Suggested: %g kg** - %s"% (sug, sug_hint))
                else:
                    st.write("**Suggested: body weight** - %s"% sug_hint)
                st.caption("General guide only, not coaching. Stop if you feel pain.")
                g_wt = st.number_input("Weight in kg (0 = body weight)", min_value=0.0, max_value=500.0, value=float(sug), step=2.5, key="g_wt_" + k)
            if is_cardio(nm):
                show_timer("Exercise timer:"+ nm, treps * 60, [treps * 60, 300, 600, 1200])
            elif nm in TIMED:
                show_timer("Hold timer:"+ nm, treps, [treps, 30, 45, 60])
            else:
                show_timer("Rest timer (press Start after your set)", 60, [30, 60, 90, 120])
            b1, b2 = st.columns(2)
            if b1.button("Done - next", use_container_width=True, type="primary", key="g_done_"+ k):
                _ok = True
                if g_reps > 0 and g_sets > 0:
                    _ok = save_entry(nm, g_sets, g_reps, g_wt)
                if _ok:
                    st.session_state.guide_idx = idx + 1
                    rerun_now()
            if b2.button("⏭ Skip", use_container_width=True, key="g_skip_"+ k):
                st.session_state.guide_idx = idx + 1
                rerun_now()
            if st.button("⏹ Stop workout", key="g_stop_"+ k, use_container_width=True):
                st.session_state.guide_idx = total
                rerun_now()

    # ---------- timer when no exercise is open
    guide_open = st.session_state.guide_started and st.session_state.guide_idx < len(items)
    if not guide_open:
        with st.expander("Rest / exercise timer"):
            show_timer("Timer", 60, [30, 60, 90, 120])

    # ---------- extra exercise (manual)
    st.divider()
    with st.expander("Add extra exercise"):
        q = st.text_input("Type the exercise name (example: bench, squat, run)", key="wo_q").strip().lower()
        names = sorted(EXERCISES.keys())
        if q:
            hits = [n for n in names if q in n.lower() or any(q in a for a in EXERCISES[n]["aliases"])]
            words = q.split()
            if not hits and words:
                hits = [n for n in names if any(w in n.lower() or any(w in a for a in EXERCISES[n]["aliases"]) for w in words)]
        else:
            hits = names
        if not hits:
            st.warning("Exercise not found. Try another word.")
        else:
            ex_name = st.selectbox("Choose exercise (%d found)" % len(hits), hits, key="wo_ex")
            if is_cardio(ex_name):
                minutes = st.number_input("Minutes", min_value=1, max_value=600, value=20, step=1, key="wo_min")
                sets, reps, wt = 1, int(minutes), 0.0
            else:
                c1, c2 = st.columns(2)
                sets = c1.number_input("Sets", min_value=1, max_value=20, value=3, step=1, key="wo_sets")
                reps = c2.number_input("Reps in each set", min_value=1, max_value=500, value=10, step=1, key="wo_reps")
                wt = st.number_input("Weight in kg (0 = body weight)", min_value=0.0, max_value=500.0, value=0.0, step=2.5, key="wo_wt")
            if st.button("Add to today's workout", use_container_width=True):
                if save_entry(ex_name, sets, reps, wt):
                    st.success("Added: %s" % ex_name)
                    rerun_now()

    # ---------- today's table
    st.subheader("Today's workout log")
    wrows = today_workout()
    if not wrows:
        st.info("No exercise saved today.")
    else:
        df = pd.DataFrame(
            [
                {
                    "Exercise": r["exercise"],
                    "Sets": "-" if is_cardio(r["exercise"]) else str(r["sets"]),
                    "Reps": reps_text(r["exercise"], r["reps"]),
                    "Weight (kg)": "-" if is_cardio(r["exercise"]) else ("Body" if r["weight"] == 0 else "%g" % r["weight"]),
                }
                for r in wrows
            ]
        )
        mu_table(df)
        total_sets = sum(r["sets"] for r in wrows if not is_cardio(r["exercise"]))
        st.caption("%d exercises, %d sets in total" % (len(wrows), total_sets))
        if st.button("Undo last exercise", use_container_width=True):
            last_id = wrows[-1]["id"]
            new_rows = [r for r in st.session_state.workout if r["id"] != last_id]
            if save_workout(new_rows):
                st.session_state.workout = new_rows
                rerun_now()
        wlabels = {r["id"]: "%s  %s" % (r["time"], r["exercise"]) for r in wrows}
        wpick = st.selectbox("Or choose one to delete", list(wlabels.keys()), format_func=lambda i: wlabels[i], key="wo_del")
        if st.button("Delete this exercise", use_container_width=True):
            new_rows = [r for r in st.session_state.workout if r["id"] != wpick]
            if save_workout(new_rows):
                st.session_state.workout = new_rows
                rerun_now()

    # ---------- weekly plan
    st.divider()
    st.subheader("Weekly plan")
    st.caption("Plan for your goal: %s (change it in Profile)" % prof["goal"])
    _today_i = datetime.now().weekday()
    _rows = []
    for d in range(7):
        t, its = day_plan(prof["goal"], d)
        _ex = ", ".join(x[0] for x in its) if its else "Rest day. No training."
        _cls = "mu-plan-row mu-today" if d == _today_i else "mu-plan-row"
        _rows.append("<div class='%s'><div class='mu-plan-d'>%s<span>%s</span></div>"
                     "<div class='mu-plan-ex'>%s</div></div>" % (_cls, DAY_NAMES[d], t, _ex))
    st.markdown("<div class='mu-plan'>" + "".join(_rows) + "</div>", unsafe_allow_html=True)
    st.write(PLAN_TIPS.get(prof["goal"], ""))

# --------------------------------------------------------------- PROGRESS
elif page == "Progress":
    mu_band("Progress")
    st.caption(""+ quote_for(3))
    # one row per day from the whole log
    daily = {}
    for r in st.session_state.log:
        d = daily.setdefault(r["date"], {"kcal": 0.0, "protein": 0.0})
        d["kcal"] += r["kcal"]
        d["protein"] += r["protein"]
    all_days = pd.DataFrame(
        [{"Date": k, "Calories": round(v["kcal"]), "Protein (g)": round(v["protein"], 1)} for k, v in sorted(daily.items())]
    )
    st.subheader("Today")
    c1, c2 = st.columns(2)
    stat_card("Calories", "%d" % round(eaten), "target %d" % round(target), None, c1)
    stat_card("Protein", "%d g" % round(peaten), "target %d g" % round(ptarget), None, c2)

    def last_days(n):
        # last n days including today, missing days = 0
        out = []
        today = now_local().date()
        for i in range(n - 1, -1, -1):
            day = (today - timedelta(days=i)).strftime("%Y-%m-%d")
            v = daily.get(day, {"kcal": 0.0, "protein": 0.0})
            out.append({"Date": day[5:], "Calories": round(v["kcal"]), "Protein (g)": round(v["protein"], 1), "_has": day in daily})
        return pd.DataFrame(out)

    wk = last_days(7)
    try:
        best = {}
        for r in st.session_state.workout:
            nm_ = r["exercise"]
            if nm_ in EXERCISES and not EXERCISES[nm_]["cardio"] and r["weight"] > 0:
                if nm_ not in best or r["weight"] > best[nm_][0]:
                    best[nm_] = (r["weight"], r["date"])
        st.subheader("Personal records")
        if not best:
            st.caption("Log a workout with weight to see your best lifts here.")
        else:
            for nm_, (wt_, dt_) in sorted(best.items(), key=lambda kv: -kv[1][0]):
                st.write("**%s:** %g kg  (%s)" % (nm_, wt_, dt_))
    except Exception:
        pass
    try:
        week_days = set((now_local().date() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7))
        wo_days = set(r["date"] for r in st.session_state.workout if r["date"] in week_days)
        stat_card("Workouts this week","%d day%s"% (len(wo_days),""if len(wo_days) == 1 else"s"), None, None, st)
    except Exception:
        pass
    st.subheader("Last 7 days")
    if all_days.empty:
        st.info("No food saved yet. Add food and come back.")
    else:
        st.bar_chart(wk.set_index("Date")[["Calories"]], color="#22c55e")
        st.bar_chart(wk.set_index("Date")[["Protein (g)"]], color="#22c55e")
        used = wk[wk["_has"]]
        if len(used) > 0:
            avg_k = used["Calories"].mean()
            avg_p = used["Protein (g)"].mean()
            a1, a2 = st.columns(2)
            stat_card("Average calories", "%d" % round(avg_k), "on %d days with food" % len(used), None, a1)
            stat_card("Average protein", "%d g" % round(avg_p), None, None, a2)
        # streak: days in a row (ending today or yesterday) with food logged
        streak = 0
        day = now_local().date()
        if day.strftime("%Y-%m-%d") not in daily:
            day = day - timedelta(days=1)
        while day.strftime("%Y-%m-%d") in daily and streak < 3650:
            streak += 1
            day = day - timedelta(days=1)
        stat_card("Logging streak","%d day%s"% (streak,""if streak == 1 else"s"), None, None, st)
        hit = sum(1 for k, v in daily.items() if v["protein"] >= ptarget)
        st.caption("Days you reached your protein target: %d" % hit)

        st.subheader("Last 30 days")
        mo = last_days(30)
        st.line_chart(mo.set_index("Date")[["Calories"]], color="#22c55e")
        st.line_chart(mo.set_index("Date")[["Protein (g)"]], color="#22c55e")

        st.subheader("Past days")
        mu_table(all_days.iloc[::-1].reset_index(drop=True))

    st.divider()
    st.subheader("Body weight")
    w1, w2 = st.columns(2)
    wdate = w1.date_input("Date", value=now_local().date())
    wval = w2.number_input("Weight (kg)", min_value=25.0, max_value=250.0, value=float(prof["weight"]), step=0.1)
    if st.button("Save weight", use_container_width=True):
        key = wdate.strftime("%Y-%m-%d")
        rows_w = [r for r in st.session_state.weights if r["date"] != key]
        rows_w.append({"date": key, "weight": round(float(wval), 1)})
        rows_w.sort(key=lambda r: r["date"])
        ok_w = save_weights(rows_w)
        if ok_w:
            st.session_state.weights = rows_w
        ok_p = True
        if ok_w and key == today_str():
            newp = dict(st.session_state.profile)
            newp["weight"] = round(float(wval), 1)
            ok_p = save_profile(newp)
            if ok_p:
                st.session_state.profile = newp
        if ok_w and ok_p:
            st.success("Weight saved for %s" % key)
        elif ok_w and not ok_p:
            st.warning("Weight saved for %s, but your profile weight did NOT save. Press Save weight again." % key)
    ws = sorted(st.session_state.weights, key=lambda r: r["date"])
    if not ws:
        st.info("No weight saved yet. Add your weight above.")
    else:
        first, lastw = ws[0], ws[-1]
        diff = lastw["weight"] - first["weight"]
        m1, m2 = st.columns(2)
        stat_card("Latest weight", "%.1f kg" % lastw["weight"], lastw["date"], None, m1)
        stat_card("Change since first", "%+.1f kg" % diff, "first: %.1f kg" % first["weight"], None, m2)
        if len(ws) >= 2:
            wdf = pd.DataFrame(ws)
            wdf["date"] = pd.to_datetime(wdf["date"])
            st.line_chart(wdf.set_index("date")[["weight"]], color="#22c55e")
        else:
            st.caption("Add one more weight on another day to see the line chart.")
        with st.expander("All weights"):
            mu_table(pd.DataFrame(ws[::-1]))
        if st.button("Delete latest weight", use_container_width=True):
            new_w = ws[:-1]
            if save_weights(new_w):
                st.session_state.weights = new_w
                st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()

    st.divider()
    st.subheader("Body measurements (cm)")
    m_date = st.date_input("Measurement date", value=now_local().date(), key="m_date")
    mc1, mc2, mc3 = st.columns(3)
    m_chest = mc1.number_input("Chest", min_value=0.0, max_value=250.0, value=0.0, step=0.5, key="m_chest")
    m_waist = mc2.number_input("Waist", min_value=0.0, max_value=250.0, value=0.0, step=0.5, key="m_waist")
    m_arms = mc3.number_input("Arms", min_value=0.0, max_value=100.0, value=0.0, step=0.5, key="m_arms")
    st.caption("Leave a box at 0 if you did not measure it.")
    if st.button("Save measurements", use_container_width=True):
        if m_chest <= 0 and m_waist <= 0 and m_arms <= 0:
            st.error("Type at least one measurement.")
        else:
            mk = m_date.strftime("%Y-%m-%d")
            rows_m = [r for r in st.session_state.measure if r["date"] != mk]
            rows_m.append({"date": mk, "chest": float(m_chest), "waist": float(m_waist), "arms": float(m_arms)})
            rows_m.sort(key=lambda r: r["date"])
            if save_measure(rows_m):
                st.session_state.measure = rows_m
                st.success("Saved measurements for %s" % mk)
    ms = sorted(st.session_state.measure, key=lambda r: r["date"])
    if not ms:
        st.info("No measurements saved yet.")
    else:
        mm1, mm2, mm3 = st.columns(3)
        for col, key_, label in ((mm1, "chest", "Chest"), (mm2, "waist", "Waist"), (mm3, "arms", "Arms")):
            vals = [r[key_] for r in ms if r[key_] > 0]
            if vals:
                stat_card(label, "%g cm" % vals[-1], "%+.1f since first" % (vals[-1] - vals[0]), None, col)
            else:
                stat_card(label, "-", None, None, col)
        with st.expander("All measurements"):
            mu_table(pd.DataFrame(ms[::-1]))

# ---------------------------------------------------------------- PROFILE
else:
    mu_band("Profile")
    st.caption(""+ quote_for(4))
    c1, c2 = st.columns(2)
    age = c1.number_input("Age (years)", min_value=10, max_value=90, value=int(prof["age"]), step=1)
    gender = c2.selectbox("Gender", ["Male", "Female"], index=0 if prof["gender"] == "Male" else 1)
    c3, c4 = st.columns(2)
    height = c3.number_input("Height (cm)", min_value=100, max_value=230, value=int(prof["height"]), step=1)
    weight = c4.number_input("Weight (kg)", min_value=25.0, max_value=250.0, value=float(prof["weight"]), step=0.5)
    tw_default = float(prof.get("target_weight", 0) or 0)
    tweight = st.number_input("Target weight in kg (0 = no target)", min_value=0.0, max_value=250.0, value=tw_default, step=0.5)
    bt_now = body_type(prof)
    body_pick = st.selectbox("Body type", BODY_TYPES, index=BODY_TYPES.index(bt_now))
    st.caption("Lean build: protein from your weight now. Average build: halfway to your goal "
               "weight. Heavier build: protein from your goal weight.")
    act_list = list(ACTIVITY.keys())
    activity = st.selectbox("How active are you?", act_list, index=act_list.index(prof["activity"]))
    goal_list = list(GOALS.keys())
    goal = st.selectbox("Your goal", goal_list, index=goal_list.index(prof["goal"]))
    if st.button("Save profile", use_container_width=True, type="primary"):
        newp = {
            "age": int(age),
            "gender": gender,
            "height": int(height),
            "weight": float(weight),
            "activity": activity,
            "goal": goal,
            "body_type": body_pick,
            "target_weight": float(tweight),
            "start_weight": float(prof.get("start_weight", 0) or 0),
        }
        if float(tweight) != float(prof.get("target_weight", 0) or 0) or newp["start_weight"] <= 0:
            newp["start_weight"] = float(weight)  # goal starts from the weight you have now
        weight_changed = abs(float(weight) - float(prof["weight"])) > 0.001
        new_weights = None
        if weight_changed:
            todayk = today_str()
            new_weights = [r for r in st.session_state.weights if r["date"] != todayk] + [{"date": todayk, "weight": round(float(weight), 1)}]
            new_weights.sort(key=lambda r: r["date"])
        ok_w = True
        if weight_changed:
            ok_w = save_weights(new_weights)
        ok_p = save_profile(newp)
        # change the screen only for what really saved
        if ok_w and weight_changed:
            st.session_state.weights = new_weights
        if ok_p:
            st.session_state.profile = newp
        if ok_w and ok_p:
            st.success("Saved!")
            st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()
        elif ok_p and not ok_w:
            st.warning("Profile saved, but the new weight entry did NOT save. Add it again in Progress.")
        elif ok_w and not ok_p:
            st.warning("Weight entry saved, but the profile did NOT save. Press Save profile again.")
        else:
            st.error("Nothing was saved. Please try again.")
    st.divider()
    st.subheader("Your numbers")
    c5, c6 = st.columns(2)
    stat_card("BMI","%.1f"% bmi, bmi_label(bmi), None, c5)
    stat_card("BMR","%d cal"% round(bmr), None, None, c6)
    c7, c8 = st.columns(2)
    stat_card("Daily calories","%d"% round(target), None, None, c7)
    stat_card("Daily protein","%d g"% round(ptarget),"max %d g"% round(pmax), None, c8, show_ring=False)
    _lo, _hi = protein_band(prof)
    st.caption("Protein: %d g target, %d g max. That is %gx to %gx of %g kg, from your %s "
               "and your goal to %s."
               % (round(ptarget), round(pmax), _lo, _hi, protein_reference_weight(prof),
                  body_type(prof).lower(),
                  GOAL_PHRASE.get(str(prof.get("goal", "")).strip(), str(prof.get("goal", "")).lower())))
    st.button("Not you? Switch user", key="switch_profile", on_click=switch_user, use_container_width=True)
    st.button("Admin", key="admin_from_profile", on_click=lambda: st.session_state.update(admin_mode="ask"))
    st.caption("BMR = calories your body burns at rest. Daily calories = BMR x activity, then goal added or removed. These are estimates.")
