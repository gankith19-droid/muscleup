# diet_app.py  (version 35)  - run with:  streamlit run diet_app.py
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
# Invite codes. Put them in Streamlit Secrets, for example:
#   invite_codes = ["YOURCODE123", "ANOTHERCODE456"]
# When the list is empty or missing, no invite is asked (open app).
INVITE_CODES = []
try:
    if "invite_codes" in st.secrets:
        _ic = st.secrets["invite_codes"]
        if isinstance(_ic, str):
            _ic = [_ic]
        INVITE_CODES = [str(c).strip() for c in _ic if str(c).strip()]
except Exception:
    INVITE_CODES = []


# Once a code is accepted, this browser remembers it for a year, so the code is
# asked only one time per device. The cookie never holds the code itself, only a
# hash of it, and it stops working as soon as the code in Secrets is changed.
INVITE_COOKIE = "mu_invite_ok"
INVITE_COOKIE_DAYS = 365
INVITE_SALT = "muscleup-invite-v1"
_INVITE_CM = None
_INVITE_CM_TRIED = False


def invite_hash(code):
    return hashlib.pbkdf2_hmac("sha256", str(code).encode("utf-8"),
                               INVITE_SALT.encode("utf-8"), 20000).hex()


def invite_cookie_manager():
    """The cookie helper, or None when it is not installed or not usable."""
    global _INVITE_CM, _INVITE_CM_TRIED
    if _INVITE_CM_TRIED:
        return _INVITE_CM
    _INVITE_CM_TRIED = True
    try:
        import extra_streamlit_components as stx
        _INVITE_CM = stx.CookieManager(key="mu_invite_cookie")
    except Exception:
        _INVITE_CM = None
    return _INVITE_CM


def invite_cookie_matches():
    """True when this browser already passed the invite. Never raises."""
    cm = invite_cookie_manager()
    if cm is None:
        return False
    try:
        val = cm.get(cookie=INVITE_COOKIE)
    except Exception:
        return False
    if not val:
        return False
    try:
        for c in INVITE_CODES:
            if hmac.compare_digest(str(val), invite_hash(c)):
                return True
    except Exception:
        return False
    return False


def invite_remember(code):
    """Remember a correct code on this device. Silent when it cannot."""
    cm = invite_cookie_manager()
    if cm is None:
        return False
    val = invite_hash(code)
    try:
        cm.set(INVITE_COOKIE, val, max_age=INVITE_COOKIE_DAYS * 24 * 3600, path="/")
        return True
    except Exception:
        pass
    try:
        cm.set(INVITE_COOKIE, val, expires_at=now_local() + timedelta(days=INVITE_COOKIE_DAYS), path="/")
        return True
    except Exception:
        pass
    try:
        cm.set(INVITE_COOKIE, val, path="/")
        return True
    except Exception:
        return False


def invite_ok():
    if not INVITE_CODES:
        return True
    if st.session_state.get("invite_ok"):
        return True
    try:
        k = st.query_params.get("key", "")
        if isinstance(k, (list, tuple)):
            k = k[0] if k else ""
        if str(k).strip() in INVITE_CODES:
            st.session_state.invite_ok = True
            invite_remember(str(k).strip())
            return True
    except Exception:
        pass
    # this device may already have been let in
    if invite_cookie_matches():
        st.session_state.invite_ok = True
        return True
    # the cookie helper needs one extra pass before it can hand back its value
    if not st.session_state.get("invite_cookie_checked"):
        st.session_state.invite_cookie_checked = True
        if invite_cookie_manager() is not None:
            rerun_app()
    return False


APP_NAME = "MuscleUp"   # <- change the app name here (one place only)
LOGO_FILE = "logo.png"  # put logo.png in the same folder as this file

st.set_page_config(page_title=APP_NAME, page_icon="💪", layout="centered")

# finish remembering a code accepted on the previous run
_pending_invite = st.session_state.pop("invite_pending", None)
if _pending_invite and INVITE_CODES:
    invite_remember(_pending_invite)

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
                "<div style='text-align:center;font-size:110px;line-height:1.1'>💪</div>",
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
    st.info("💡 How to: " + cue)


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
    <button id="rs" style="font-size:20px;padding:12px 16px;border:0;border-radius:10px;background:#2a3142;color:#fafafa">↺</button>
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


# ------------------------------------------------------------------ PIN login
PIN_MAX_FAILS = 5
PIN_LOCK_MINUTES = 15


def pin_path(slug):
    return os.path.join(BASE_DIR, "diet_pin_%s.json" % slug)


def hash_pin(pin, salt):
    return hashlib.pbkdf2_hmac("sha256", str(pin).encode("utf-8"), str(salt).encode("utf-8"), 60000).hex()


def read_pin_record(slug_):
    if supa_on():
        rec = db_load(slug_, "pin")  # raises if the read failed
        if isinstance(rec, dict) and rec.get("hash") and rec.get("salt"):
            return rec
        return None
    try:
        if os.path.exists(pin_path(slug_)):
            with open(pin_path(slug_), "r", encoding="utf-8") as f:
                rec = json.load(f)
            if isinstance(rec, dict) and rec.get("hash") and rec.get("salt"):
                return rec
    except Exception:
        pass
    return st.session_state.get("pin_mem", {}).get(slug_)

def write_pin_record(slug_, rec):
    if supa_on():
        db_save(slug_, "pin", rec)  # raises on failure; callers decide
        return
    try:
        with open(pin_path(slug_), "w", encoding="utf-8") as f:
            json.dump(rec, f)
        return
    except Exception:
        pass
    mem = st.session_state.get("pin_mem", {})
    mem[slug_] = rec
    st.session_state.pin_mem = mem

def choose_user(name):
    name = clean_name(name)
    if not make_slug(name):
        return False
    st.session_state.user = name
    st.session_state.auth_name = ""
    write_user_param(name)
    return True


def switch_user():
    st.session_state.user = ""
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
    for pat, pre in (("diet_profile_*.json", "diet_profile_"), ("diet_pin_*.json", "diet_pin_"),
                     ("diet_log_*.csv", "diet_log_"), ("diet_workout_*.csv", "diet_workout_")):
        for p in glob.glob(os.path.join(BASE_DIR, pat)):
            b = os.path.basename(p)
            slugs.add(b[len(pre):-(5 if b.endswith(".json") else 4)])
    today = now_local().date()
    rows = []
    for sl in sorted(slugs):
        name = sl
        has_pin = False
        try:
            with open(pin_path(sl), "r", encoding="utf-8") as f:
                pr = json.load(f)
            has_pin = True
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
                     "Days with food": len(set(food)), "PIN set": "yes" if has_pin else "no"})
    return rows


if st.session_state.get("admin_mode") and not st.session_state.user:
    st.title("🔒 Admin")
    if not ADMIN_PIN:
        st.error("Admin is off. Set admin_pin in Streamlit Secrets to turn it on.")
        st.button("← Back", key="admin_back_off", on_click=lambda: st.session_state.update(admin_mode=""))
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
        st.button("← Back", key="admin_back", on_click=lambda: st.session_state.update(admin_mode=""))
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
        st.metric("Registered users", len(arows))
        st.caption("Read only. Shows who has files on this server.")
        if arows:
            st.dataframe(pd.DataFrame(arows), use_container_width=True, hide_index=True)
    st.button("Close admin", key="admin_close", on_click=lambda: st.session_state.update(admin_mode=""))
    st.stop()

if not st.session_state.user:
    # a name in the web address only fills in the name. The PIN is still needed once per session.
    if not st.session_state.auth_name:
        remembered = read_user_param()
        if remembered and make_slug(remembered):
            st.session_state.auth_name = remembered

if not st.session_state.user:
    st.title("👋 " + APP_NAME)
    if not invite_ok():
        st.write("MuscleUp is invite only. Type your invite code to start.")
        typed_key = st.text_input("Invite code", max_chars=30, key="invite_in")
        if st.button("Continue", use_container_width=True, type="primary", key="invite_go"):
            if typed_key.strip() in INVITE_CODES:
                st.session_state.invite_ok = True
                st.session_state.invite_pending = typed_key.strip()
                rerun_app()
            else:
                st.error("Wrong invite code. Ask your friend for one.")
        st.stop()
    aname = st.session_state.auth_name
    if not aname:
        # ---- step 1: type your name
        st.write("Type your name to start.")
        typed = st.text_input("Your name", max_chars=30)
        if st.button("Continue", use_container_width=True, type="primary"):
            if make_slug(typed):
                st.session_state.auth_name = clean_name(typed)
                rerun_app()
            else:
                st.error("Please type your name (letters or numbers).")
        st.caption("Your food and workout data is private with your PIN.")
        st.button("·", key="admin_link", on_click=lambda: st.session_state.update(admin_mode="ask"))
        st.stop()
    # ---- step 2: PIN
    aslug = make_slug(aname)
    try:
        rec = read_pin_record(aslug)
    except Exception as e:
        _supa_note_fail(e)
        st.error("Could not check your PIN online. Please refresh and try again.")
        st.stop()
    st.subheader("Hi, %s" % aname)
    if rec is None:
        st.write("Make a 4-digit PIN. You will use it to open your data.")
        p1 = st.text_input("New PIN (4 digits)", type="password", max_chars=4, key="pin_new1")
        p2 = st.text_input("Type the PIN again", type="password", max_chars=4, key="pin_new2")
        if st.button("Save PIN and start", use_container_width=True, type="primary"):
            if not (p1.isdigit() and len(p1) == 4):
                st.error("The PIN must be exactly 4 numbers.")
            elif p1 != p2:
                st.error("The two PINs are not the same.")
            else:
                salt = os.urandom(8).hex()
                new_rec = {"salt": salt, "hash": hash_pin(p1, salt), "fails": 0, "locked_until": 0, "name": aname}
                if supa_on():
                    try:
                        created = db_create(aslug, "pin", new_rec)
                    except Exception as e:
                        _supa_note_fail(e)
                        st.error("Could not save your PIN online. Please try again.")
                        st.stop()
                    if not created:
                        st.error("This name already has a PIN. Please type your PIN to open it.")
                        st.stop()
                else:
                    write_pin_record(aslug, new_rec)
                choose_user(aname)
                rerun_app()
        st.caption("Remember this PIN. If you forget it, your data cannot be opened.")
    else:
        now_ts = time.time()
        locked_left = float(rec.get("locked_until", 0) or 0) - now_ts
        if locked_left > 0:
            st.error("Too many tries. Please wait %d minutes and try again." % (int(locked_left // 60) + 1))
        else:
            pin = st.text_input("Your PIN (4 digits)", type="password", max_chars=4, key="pin_enter")
            if st.button("Open", use_container_width=True, type="primary"):
                ok = pin.isdigit() and len(pin) == 4 and hash_pin(pin, rec["salt"]) == rec["hash"]
                if ok:
                    rec["fails"] = 0
                    rec["locked_until"] = 0
                    try:
                        write_pin_record(aslug, rec)
                    except Exception as e:
                        _supa_note_fail(e)
                    choose_user(aname)
                    rerun_app()
                else:
                    rec["fails"] = int(rec.get("fails", 0) or 0) + 1
                    if rec["fails"] >= PIN_MAX_FAILS:
                        rec["fails"] = 0
                        rec["locked_until"] = now_ts + PIN_LOCK_MINUTES * 60
                    try:
                        write_pin_record(aslug, rec)
                    except Exception as e:
                        _supa_note_fail(e)
                    st.error("Name or PIN is wrong.")
    st.button("← Use a different name", key="pin_back", on_click=forget_name, use_container_width=True)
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


def protein_range(prof):
    """(target, max) protein in grams: 1.2x and 1.6x of the reference weight."""
    ref = protein_reference_weight(prof)
    if ref <= 0:
        return 0.0, 0.0
    return round(ref * 1.2), round(ref * 1.6)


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


# ------------------------------------------------------------------ XP + levels
# XP is worked out from what is already saved (food, workout, water, weight),
# so there is no extra counter to store and it can never disagree with the logs.
XP_FOOD_DAY = 20      # any food logged that day
XP_MUSCLE = 20        # for each muscle group trained that day
XP_PROTEIN_DAY = 20   # reached the protein target that day
XP_WATER_DAY = 10     # reached the water target that day
XP_WEIGHT_DAY = 5     # weight logged that day
XP_STREAK_BONUS = 10  # per day of the current streak

# (XP needed, level name). The last one is the top level.
LEVELS = [
    (0, "Rookie"),
    (100, "Starter"),
    (250, "Mover"),
    (450, "Regular"),
    (700, "Grinder"),
    (1000, "Strong"),
    (1400, "Athlete"),
    (1900, "Beast"),
    (2500, "Machine"),
    (3200, "Champion"),
    (4000, "Legend"),
    (5000, "Titan"),
]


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


def day_muscles(rows):
    """The muscle groups trained in a day's workout rows."""
    out = set()
    for r in rows:
        try:
            out.add(exercise_muscle(r.get("exercise")))
        except Exception:
            pass
    out.discard("")
    return out


def xp_breakdown():
    """(total XP, XP earned today, today's lines). Reads only what is saved."""
    prot_by_day = {}
    for r in st.session_state.log:
        d = str(r.get("date", "") or "")
        if d:
            try:
                prot_by_day[d] = prot_by_day.get(d, 0.0) + float(r.get("protein", 0) or 0)
            except Exception:
                prot_by_day.setdefault(d, 0.0)
    food_days = set(prot_by_day.keys())
    wo_by_day = {}
    for r in st.session_state.workout:
        d = str(r.get("date", "") or "")
        if d:
            wo_by_day.setdefault(d, []).append(r)
    wt_days = set(str(r.get("date", "") or "") for r in st.session_state.weights)
    water = st.session_state.water or {}
    try:
        target_g = float(ptarget)
    except Exception:
        target_g = 0.0
    today = today_str()
    total = 0
    today_xp = 0
    today_parts = []
    for d in sorted(food_days | set(wo_by_day.keys()) | wt_days | set(water.keys())):
        if not d:
            continue
        x = 0
        parts = []
        if d in food_days:
            x += XP_FOOD_DAY
            parts.append("Food logged: %d XP" % XP_FOOD_DAY)
        muscles = day_muscles(wo_by_day.get(d, []))
        if muscles:
            m_xp = XP_MUSCLE * len(muscles)
            x += m_xp
            parts.append("Workout: %d muscle%s = %d XP" % (len(muscles), "" if len(muscles) == 1 else "s", m_xp))
        if target_g > 0 and prot_by_day.get(d, 0.0) >= target_g:
            x += XP_PROTEIN_DAY
            parts.append("Protein target hit: %d XP" % XP_PROTEIN_DAY)
        try:
            if float(water.get(d, 0) or 0) >= WATER_TARGET:
                x += XP_WATER_DAY
                parts.append("Water target hit: %d XP" % XP_WATER_DAY)
        except Exception:
            pass
        if d in wt_days:
            x += XP_WEIGHT_DAY
            parts.append("Weight logged: %d XP" % XP_WEIGHT_DAY)
        total += x
        if d == today:
            today_xp = x
            today_parts = parts
    try:
        total += XP_STREAK_BONUS * streak_days()
    except Exception:
        pass
    return total, today_xp, today_parts


def level_info(xp):
    """(level number, level name, progress 0-1, XP to next level, next level number)."""
    idx = 0
    for i, (need, name) in enumerate(LEVELS):
        if xp >= need:
            idx = i
    need, name = LEVELS[idx]
    if idx + 1 < len(LEVELS):
        nxt_need, _ = LEVELS[idx + 1]
        span = float(nxt_need - need)
        frac = (xp - need) / span if span > 0 else 1.0
        return idx + 1, name, max(0.0, min(1.0, frac)), max(0, nxt_need - xp), idx + 2
    return idx + 1, name, 1.0, 0, idx + 1


def go(page):
    st.session_state.page = page


# ----------------------------------------------------------------- nav bar
PAGES = [
    ("Home", "🏠 Home"),
    ("Add Food", "➕ Add"),
    ("My Day", "📋 Day"),
    ("Progress", "📈 Progress"),
    ("Workout", "🏋️ Workout"),
    ("Profile", "👤 Profile"),
]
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
st.divider()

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
    st.title("🏠 Home")
    st.write("Hello, **%s**!" % st.session_state.user)
    st.caption("Today: " + now_local().strftime("%d %B %Y"))
    st.info("💬 " + quote_of_the_day())
    remaining = target - eaten
    c1, c2 = st.columns(2)
    c1.metric("🔥 Calories eaten", "%d" % round(eaten), "of %d" % round(target), delta_color="off")
    c2.metric("⚡ Calories left", "%d" % round(remaining) if remaining >= 0 else "0")
    st.progress(min(1.0, eaten / target if target else 0.0))
    if remaining < 0:
        st.error("You are %d calories over today's target." % round(-remaining))
    c3, c4 = st.columns(2)
    c3.metric("💪 Protein eaten", "%d g" % round(peaten), "of %d g" % round(ptarget), delta_color="off")
    c4.metric("⚖️ BMI", "%.1f" % bmi, bmi_label(bmi), delta_color="off")
    st.progress(min(1.0, peaten / ptarget if ptarget else 0.0))
    if peaten < ptarget:
        st.info("Protein left: %d g" % round(ptarget - peaten))
    else:
        st.success("Protein target done! 🎉")
    st.write("")
    gs = goal_status(prof)
    if gs:
        g_start, g_cur, g_tar, g_pct = gs
        st.subheader("🎯 Goal: %g kg to %g kg" % (g_cur, g_tar))
        st.progress(g_pct)
        if g_pct >= 1.0:
            st.success("Goal reached! 🏆")
        else:
            st.caption("%d%% there (started at %g kg)" % (round(g_pct * 100), g_start))
    else:
        st.caption("🎯 Set a target weight in Profile to see your goal bar.")
    sk = streak_days()
    if sk > 0:
        st.subheader("🔥 %d day streak" % sk)
    else:
        st.subheader("🔥 No streak yet")
        st.caption("Log food or a workout today to start your streak.")
    xp_total, xp_today, xp_parts = xp_breakdown()
    lvl_no, lvl_name, lvl_frac, xp_to_next, next_lvl = level_info(xp_total)
    st.subheader("⭐ Level %d - %s" % (lvl_no, lvl_name))
    st.progress(lvl_frac)
    if xp_to_next > 0:
        st.caption("%d XP in total. %d XP more for Level %d." % (xp_total, xp_to_next, next_lvl))
    else:
        st.caption("%d XP in total. Top level reached!" % xp_total)
    if xp_today > 0:
        st.caption("Today you earned %d XP." % xp_today)
        for _line in xp_parts:
            st.caption("· " + _line)
    else:
        st.caption("Log food or a workout today to earn XP.")
    if lvl_no > int(st.session_state.get("xp_level_seen", lvl_no)):
        st.success("🎉 LEVEL UP! You are now Level %d - %s." % (lvl_no, lvl_name))
        try:
            st.balloons()
        except Exception:
            pass
    st.session_state.xp_level_seen = lvl_no
    with st.expander("ℹ️ How XP works"):
        st.write("You earn XP for logging food, water and weight, for every muscle group you "
                 "train, and for reaching your protein and water targets. Keep your streak alive "
                 "for bonus XP.")
    st.write("")
    glasses = st.session_state.water.get(today_str(), 0)
    st.subheader("💧 Water: %d/%d glasses" % (glasses, WATER_TARGET))
    st.progress(min(1.0, glasses / float(WATER_TARGET)))
    w1, w2 = st.columns([3, 1])
    w1.button("💧 +1 glass", key="water_add", on_click=add_water, args=(1,), use_container_width=True)
    w2.button("−1", key="water_sub", on_click=add_water, args=(-1,), use_container_width=True)
    if glasses >= WATER_TARGET:
        st.success("Water target done! 💦")
    st.write("")
    st.button("➕ Add food now", on_click=go, args=("Add Food",), use_container_width=True)
    st.button("🔄 Not you? Switch user", key="switch_home", on_click=switch_user, use_container_width=True)

# --------------------------------------------------------------- ADD FOOD
elif page == "Add Food":
    st.title("➕ Add Food")
    st.caption("💬 " + quote_for(1))
    # ---- photo of the meal (AI)
    with st.expander("📷 Photo of your meal (AI)", expanded=False):
        pkey = photo_api_key()
        if not pkey:
            st.info("Photo mode is not set up yet. You can still add food by typing below.")
        else:
            st.caption("Take a photo or choose one. The AI guesses the foods and amounts.")
            st.warning("🔒 Privacy: your photo is sent to Google AI to read the food. "
                       "Google may keep it and may use it to improve its products. "
                       "Take food-only photos. No people, faces, names or personal papers in the picture.")
            src_mode = st.radio("Photo from", ["Camera", "Gallery"], horizontal=True, key="photo_src")
            img = None
            if src_mode == "Camera":
                img = st.camera_input("Take a photo of your plate", key="photo_cam")
            else:
                img = st.file_uploader("Choose a photo", type=["jpg", "jpeg", "png", "webp"], key="photo_upl")
            if img is not None:
                if st.button("🔍 Find the foods", use_container_width=True, key="photo_go"):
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
                    st.dataframe(pd.DataFrame(calc), use_container_width=True, hide_index=True)
                    st.caption("Untick Keep to remove an item. Change the grams if the AI guessed wrong. "
                               "These numbers are an AI estimate - check the grams.")
                    st.subheader("%d calories, %.1f g protein" % (sum(c["Calories"] for c in calc), sum(c["Protein (g)"] for c in calc)))
                    if st.button("✅ Add to log", use_container_width=True, key="photo_add"):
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
            elif st.button("🌐 Search online for more", use_container_width=True, key="online_go"):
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
        if st.button("✅ Add to my day", use_container_width=True):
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
    st.title("📋 My Day")
    st.caption("💬 " + quote_for(2))
    if not rows:
        st.info("You have not added any food today.")
        st.button("➕ Add food", on_click=go, args=("Add Food",), use_container_width=True)
    else:
        df = pd.DataFrame(
            [
                {
                    "Time": r["time"],
                    "Food": r["food"],
                    "Amount": "%g %s" % (r["qty"], r["unit"]),
                    "Calories": round(r["kcal"]),
                    "Protein (g)": round(r["protein"], 1),
                }
                for r in rows
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)
        st.metric("Total calories", "%d" % round(eaten), "target %d" % round(target), delta_color="off")
        st.metric("Total protein", "%d g" % round(peaten), "target %d g" % round(ptarget), delta_color="off")
        st.divider()
        st.subheader("Remove food")
        if st.button("↩️ Undo last item", use_container_width=True):
            last_id = rows[-1]["id"]
            new_rows = [r for r in st.session_state.log if r["id"] != last_id]
            if save_log(new_rows):
                st.session_state.log = new_rows
                st.success("Removed the last item.")
                st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()
        labels = {r["id"]: "%s  %s  (%s %g %s, %d cal)" % (r["time"], r["food"], "", r["qty"], r["unit"], round(r["kcal"])) for r in rows}
        pick = st.selectbox("Or choose one to delete", list(labels.keys()), format_func=lambda i: labels[i])
        if st.button("🗑️ Delete this item", use_container_width=True):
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
    st.title("🏋️ Workout")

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

    weekday = now_local().weekday()
    title, sched_items = day_plan(prof["goal"], weekday)
    default_groups = [title] if title in GROUPS else []
    if "mg_pick" not in st.session_state:
        st.session_state.mg_pick = default_groups
    st.caption("%s, goal: %s" % (now_local().strftime("%A"), prof["goal"]))
    if not st.session_state.guide_started:
        st.info("💬 " + quote_for(5))

    wrows = today_workout()
    items = st.session_state.get("guide_items", []) if st.session_state.guide_started else []

    # ---------- guided workout
    if not st.session_state.guide_started:
        if not sched_items:
            st.subheader("😴 Rest day")
            st.info("Today is a rest day in your plan. Walk, stretch and sleep well. You can still pick muscles below and train if you want.")
        else:
            st.subheader("Today in your plan: %s" % title)
        picked = st.multiselect("What do you want to train today? (pick 1 to 3)", GROUPS, key="mg_pick")
        no_gym = st.checkbox("🏠 No gym today? Use no-equipment exercises (hostel room)", key="no_gym")
        chosen = [g for g in GROUPS if g in picked]
        sel_items = plan_for_groups(prof["goal"], chosen, no_gym)
        too_many = len(chosen) > 3
        if too_many:
            st.warning("Pick at most 3 groups.")
        if not chosen:
            st.caption("Pick at least one group to start.")
        last_g = ""
        for n, (nm, sn, rn, g) in enumerate(sel_items, 1):
            if g != last_g:
                st.markdown("**%s**" % g)
                last_g = g
            if is_cardio(nm):
                st.write("%d. %s - %d min" % (n, nm, rn))
            else:
                st.write("%d. %s - %d x %s" % (n, nm, sn, reps_text(nm, rn)))
        if st.button("▶️ Start workout", use_container_width=True, type="primary", disabled=(not chosen or too_many)):
            st.session_state.guide_items = sel_items
            st.session_state.guide_nogym = bool(no_gym)
            st.session_state.guide_run = st.session_state.get("guide_run", 0) + 1
            st.session_state.celebrated = False
            st.session_state.guide_started = True
            st.session_state.guide_idx = 0
            rerun_now()
    else:
        total = len(items)
        idx = st.session_state.guide_idx
        if idx >= total:
            st.success("🎉 Workout complete! Great job.")
            st.markdown("### 🏆 " + celebrate_line())
            if wrows and not st.session_state.get("celebrated", False):
                st.session_state.celebrated = True
                st.balloons()
            st.subheader("What you did today")
            if not wrows:
                st.write("You skipped everything today. That is okay. Try again tomorrow.")
            for r in wrows:
                if is_cardio(r["exercise"]):
                    st.write("✅ %s - %d min" % (r["exercise"], r["reps"]))
                else:
                    wtxt = "body weight" if r["weight"] == 0 else "%g kg" % r["weight"]
                    st.write("✅ %s - %d x %s, %s" % (r["exercise"], r["sets"], reps_text(r["exercise"], r["reps"]), wtxt))
            if wrows:
                kc = estimate_kcal(wrows, prof["weight"])
                st.subheader("🔥 You burned about %d kcal today" % kc)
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
                if rc1.button("😄 Easy", key="rate_easy", use_container_width=True):
                    chosen_rating = "Easy"
                if rc2.button("👌 Just right", key="rate_ok", use_container_width=True):
                    chosen_rating = "Just right"
                if rc3.button("🥵 Too hard", key="rate_hard", use_container_width=True):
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
            if st.button("🔁 Start again", use_container_width=True):
                st.session_state.celebrated = False
                st.session_state.guide_started = False
                st.session_state.guide_idx = 0
                rerun_now()
        else:
            nm, tsets, treps, grp = items[idx]
            st.subheader("Exercise %d of %d" % (idx + 1, total))
            st.caption("Muscle group: %s" % grp)
            st.info("💬 " + quote_for(6 + idx))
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
                    st.write("💡 **Suggested: %g kg** - %s" % (sug, sug_hint))
                else:
                    st.write("💡 **Suggested: body weight** - %s" % sug_hint)
                st.caption("General guide only, not coaching. Stop if you feel pain.")
                g_wt = st.number_input("Weight in kg (0 = body weight)", min_value=0.0, max_value=500.0, value=float(sug), step=2.5, key="g_wt_" + k)
            if is_cardio(nm):
                show_timer("⏱️ Exercise timer: " + nm, treps * 60, [treps * 60, 300, 600, 1200])
            elif nm in TIMED:
                show_timer("⏱️ Hold timer: " + nm, treps, [treps, 30, 45, 60])
            else:
                show_timer("😮‍💨 Rest timer (press Start after your set)", 60, [30, 60, 90, 120])
            b1, b2 = st.columns(2)
            if b1.button("✅ Done - next", use_container_width=True, type="primary", key="g_done_" + k):
                _ok = True
                if g_reps > 0 and g_sets > 0:
                    _ok = save_entry(nm, g_sets, g_reps, g_wt)
                if _ok:
                    st.session_state.guide_idx = idx + 1
                    rerun_now()
            if b2.button("⏭️ Skip", use_container_width=True, key="g_skip_" + k):
                st.session_state.guide_idx = idx + 1
                rerun_now()
            if st.button("⏹️ Stop workout", key="g_stop_" + k, use_container_width=True):
                st.session_state.guide_idx = total
                rerun_now()

    # ---------- timer when no exercise is open
    guide_open = st.session_state.guide_started and st.session_state.guide_idx < len(items)
    if not guide_open:
        with st.expander("⏱️ Rest / exercise timer"):
            show_timer("⏱️ Timer", 60, [30, 60, 90, 120])

    # ---------- extra exercise (manual)
    st.divider()
    with st.expander("➕ Add extra exercise"):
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
            if st.button("✅ Add to today's workout", use_container_width=True):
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
        st.dataframe(df, use_container_width=True, hide_index=True)
        total_sets = sum(r["sets"] for r in wrows if not is_cardio(r["exercise"]))
        st.caption("%d exercises, %d sets in total" % (len(wrows), total_sets))
        if st.button("↩️ Undo last exercise", use_container_width=True):
            last_id = wrows[-1]["id"]
            new_rows = [r for r in st.session_state.workout if r["id"] != last_id]
            if save_workout(new_rows):
                st.session_state.workout = new_rows
                rerun_now()
        wlabels = {r["id"]: "%s  %s" % (r["time"], r["exercise"]) for r in wrows}
        wpick = st.selectbox("Or choose one to delete", list(wlabels.keys()), format_func=lambda i: wlabels[i], key="wo_del")
        if st.button("🗑️ Delete this exercise", use_container_width=True):
            new_rows = [r for r in st.session_state.workout if r["id"] != wpick]
            if save_workout(new_rows):
                st.session_state.workout = new_rows
                rerun_now()

    # ---------- weekly plan
    st.divider()
    st.subheader("📅 Weekly plan")
    st.caption("Plan for your goal: %s (change it in Profile)" % prof["goal"])
    for d in range(7):
        t, its = day_plan(prof["goal"], d)
        if its:
            st.write("**%s - %s:** %s" % (DAY_NAMES[d], t, ", ".join(x[0] for x in its)))
        else:
            st.write("**%s - %s**" % (DAY_NAMES[d], t))
    st.write(PLAN_TIPS.get(prof["goal"], ""))

# --------------------------------------------------------------- PROGRESS
elif page == "Progress":
    st.title("📈 Progress")
    st.caption("💬 " + quote_for(3))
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
    c1.metric("Calories", "%d" % round(eaten), "target %d" % round(target), delta_color="off")
    c2.metric("Protein", "%d g" % round(peaten), "target %d g" % round(ptarget), delta_color="off")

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
        st.subheader("🏆 Personal records")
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
        st.metric("🏋️ Workouts this week", "%d day%s" % (len(wo_days), "" if len(wo_days) == 1 else "s"))
    except Exception:
        pass
    st.subheader("Last 7 days")
    if all_days.empty:
        st.info("No food saved yet. Add food and come back.")
    else:
        st.bar_chart(wk.set_index("Date")[["Calories"]])
        st.bar_chart(wk.set_index("Date")[["Protein (g)"]])
        used = wk[wk["_has"]]
        if len(used) > 0:
            avg_k = used["Calories"].mean()
            avg_p = used["Protein (g)"].mean()
            a1, a2 = st.columns(2)
            a1.metric("Average calories", "%d" % round(avg_k), "on %d days with food" % len(used), delta_color="off")
            a2.metric("Average protein", "%d g" % round(avg_p))
        # streak: days in a row (ending today or yesterday) with food logged
        streak = 0
        day = now_local().date()
        if day.strftime("%Y-%m-%d") not in daily:
            day = day - timedelta(days=1)
        while day.strftime("%Y-%m-%d") in daily and streak < 3650:
            streak += 1
            day = day - timedelta(days=1)
        st.metric("🔥 Logging streak", "%d day%s" % (streak, "" if streak == 1 else "s"))
        hit = sum(1 for k, v in daily.items() if v["protein"] >= ptarget)
        st.caption("Days you reached your protein target: %d" % hit)

        st.subheader("Last 30 days")
        mo = last_days(30)
        st.line_chart(mo.set_index("Date")[["Calories"]])
        st.line_chart(mo.set_index("Date")[["Protein (g)"]])

        st.subheader("Past days")
        st.dataframe(all_days.iloc[::-1].reset_index(drop=True), use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("⚖️ Body weight")
    w1, w2 = st.columns(2)
    wdate = w1.date_input("Date", value=now_local().date())
    wval = w2.number_input("Weight (kg)", min_value=25.0, max_value=250.0, value=float(prof["weight"]), step=0.1)
    if st.button("💾 Save weight", use_container_width=True):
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
        m1.metric("Latest weight", "%.1f kg" % lastw["weight"], lastw["date"], delta_color="off")
        m2.metric("Change since first", "%+.1f kg" % diff, "first: %.1f kg" % first["weight"], delta_color="off")
        if len(ws) >= 2:
            wdf = pd.DataFrame(ws)
            wdf["date"] = pd.to_datetime(wdf["date"])
            st.line_chart(wdf.set_index("date")[["weight"]])
        else:
            st.caption("Add one more weight on another day to see the line chart.")
        with st.expander("All weights"):
            st.dataframe(pd.DataFrame(ws[::-1]), use_container_width=True, hide_index=True)
        if st.button("↩️ Delete latest weight", use_container_width=True):
            new_w = ws[:-1]
            if save_weights(new_w):
                st.session_state.weights = new_w
                st.rerun() if hasattr(st, "rerun") else st.experimental_rerun()

    st.divider()
    st.subheader("📏 Body measurements (cm)")
    m_date = st.date_input("Measurement date", value=now_local().date(), key="m_date")
    mc1, mc2, mc3 = st.columns(3)
    m_chest = mc1.number_input("Chest", min_value=0.0, max_value=250.0, value=0.0, step=0.5, key="m_chest")
    m_waist = mc2.number_input("Waist", min_value=0.0, max_value=250.0, value=0.0, step=0.5, key="m_waist")
    m_arms = mc3.number_input("Arms", min_value=0.0, max_value=100.0, value=0.0, step=0.5, key="m_arms")
    st.caption("Leave a box at 0 if you did not measure it.")
    if st.button("💾 Save measurements", use_container_width=True):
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
                col.metric(label, "%g cm" % vals[-1], "%+.1f since first" % (vals[-1] - vals[0]), delta_color="off")
            else:
                col.metric(label, "-")
        with st.expander("All measurements"):
            st.dataframe(pd.DataFrame(ms[::-1]), use_container_width=True, hide_index=True)

# ---------------------------------------------------------------- PROFILE
else:
    st.title("👤 Profile")
    st.caption("💬 " + quote_for(4))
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
    if st.button("💾 Save profile", use_container_width=True):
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
    c5.metric("⚖️ BMI", "%.1f" % bmi, bmi_label(bmi), delta_color="off")
    c6.metric("🔥 BMR", "%d cal" % round(bmr))
    c7, c8 = st.columns(2)
    c7.metric("🎯 Daily calories", "%d" % round(target))
    c8.metric("💪 Daily protein", "%d g" % round(ptarget), "max %d g" % round(pmax), delta_color="off")
    st.caption("Protein: %d g target, %d g max. That is 1.2x to 1.6x of %g kg, from your %s."
               % (round(ptarget), round(pmax), protein_reference_weight(prof), body_type(prof).lower()))
    st.button("🔄 Not you? Switch user", key="switch_profile", on_click=switch_user, use_container_width=True)
    st.caption("BMR = calories your body burns at rest. Daily calories = BMR x activity, then goal added or removed. These are estimates.")
