import json
import os
import re
import requests
import psycopg2
import urllib.parse
import socket
from bs4 import BeautifulSoup
from datetime import date

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
GROUP_ID = os.getenv("TELEGRAM_GROUP_ID")
DATABASE_URL = os.getenv("DATABASE_URL")

# Assamtenders — NO "Assam" (appears in every footer/org name on this site)
WATCHLIST = [
    "Jorhat", "Sivasagar", "Sibsagar", "Charaideo", "Nazira",
    "Sonari", "Amguri", "Demow", "Lakwa",
    "Simaluguri", "Moran", "Duliajan", "Tinsukia",
    "Dibrugarh", "Golaghat", "Mariani", "Bhojo"
]

# Etenders — all-India site so include "Assam" to catch Assam tenders
ETENDERS_WATCHLIST = [
    "Jorhat", "Sivasagar", "Sibsagar", "Charaideo", "Nazira",
    "Sonari", "Amguri", "Demow", "Lakwa",
    "Simaluguri", "Moran", "Duliajan", "Tinsukia",
    "Dibrugarh", "Golaghat", "Mariani", "Bhojo",
    "Assam"
]

# PMGSY — filters by Location field from detail page
PMGSY_WATCHLIST = [
    "Sivasagar", "Charaideo", "Moran", "Sonari", "Sepon",
    "Nazira", "Jorhat", "Golaghat", "Dibrugarh", "Tinsukia",
    "Duliajan", "Lakwa", "Amguri", "Demow", "Simaluguri",
    "Mariani", "Sibsagar"
]

# ONGC — filters by Location field
ONGC_WATCHLIST = [
    "Sivasagar", "Jorhat", "Nazira", "Moran", "Duliajan",
    "Tinsukia", "Dibrugarh", "Golaghat", "Charaideo",
    "Sonari", "Lakwa", "Geleki", "Naharkatia",
    "Sibsagar", "Amguri"
]

SITES = [
    {
        "name": "assamtenders",
        "display": "Assamtenders",
        "url": "https://assamtenders.gov.in/",
        "api": "https://assamtenders.gov.in/nggepnic_home_service/home",
        "watchlist": WATCHLIST,
    },
    {
        "name": "etenders",
        "display": "Etenders",
        "url": "https://etenders.gov.in/",
        "api": "https://etenders.gov.in/nggepnic_home_service/home",
        "watchlist": ETENDERS_WATCHLIST,
    },
]

PMGSY_URL = "https://pmgsytendersasm.gov.in/"
ONGC_URL = "https://tenders.ongc.co.in/web/tendersweb"
TENDER_FILE = "seen_tenders.json"


# ── Database ──────────────────────────────────────────────────────────────────

def get_conn():
    url = DATABASE_URL.strip()
    parsed = urllib.parse.urlparse(url)
    ipv4 = socket.getaddrinfo(parsed.hostname, parsed.port or 5432, socket.AF_INET)[0][4][0]
    return psycopg2.connect(
        host=ipv4,
        port=parsed.port or 5432,
        dbname=parsed.path.lstrip("/"),
        user=parsed.username,
        password=parsed.password,
        sslmode="require",
        connect_timeout=10
    )


def save_to_db(title, ref, closing, opening, source, location=""):
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO alerts (type, title, ref, closing, opening, date_found, source, location)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (ref, title) DO NOTHING
        """, ("tender", title, ref, closing, opening, date.today(), source, location))
        conn.commit()
        cur.close()
        conn.close()
        print(f"Saved to DB: {title[:50]}")
    except Exception as e:
        print(f"DB save error: {type(e).__name__}: {e}")


def save_last_run():
    from datetime import datetime, timezone, timedelta
    IST = timezone(timedelta(hours=5, minutes=30))
    now = datetime.now(IST).strftime("%d %b %Y %I:%M %p IST")
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO bot_meta (key, value) VALUES ('last_run', %s)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, (now,))
        conn.commit()
        cur.close()
        conn.close()
        print(f"Last run saved: {now}")
    except Exception as e:
        print(f"DB meta save error: {e}")


# ── JSON ──────────────────────────────────────────────────────────────────────

def load_json(filename):
    try:
        with open(filename, "r") as f:
            return json.load(f)
    except:
        return []


def save_json(filename, data):
    with open(filename, "w") as f:
        json.dump(data, f, indent=2)


# ── Telegram ──────────────────────────────────────────────────────────────────

def send_telegram(message):
    if not BOT_TOKEN:
        print("Telegram credentials missing")
        return
    for target in [CHAT_ID, GROUP_ID]:
        if not target:
            continue
        try:
            resp = requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={
                    "chat_id": target,
                    "text": message,
                    "parse_mode": "HTML"
                },
                timeout=30
            )
            if not resp.ok:
                print(f"Telegram API error for {target}: {resp.status_code} {resp.text}")
        except requests.RequestException as e:
            print(f"Telegram error for {target}: {e}")


def warn_once(key, message):
    """Send a Telegram warning to the owner at most once per day per key."""
    from datetime import datetime, timezone, timedelta
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT value FROM bot_meta WHERE key = %s", (f"warn_{key}",))
        row = cur.fetchone()
        if row and row[0] == today:
            cur.close(); conn.close()
            return
        cur.execute("""
            INSERT INTO bot_meta (key, value) VALUES (%s, %s)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """, (f"warn_{key}", today))
        conn.commit()
        cur.close(); conn.close()
    except Exception as e:
        print(f"warn_once DB error: {e}")
    if BOT_TOKEN and CHAT_ID:
        try:
            requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                          json={"chat_id": CHAT_ID, "text": message, "parse_mode": "HTML"}, timeout=30)
        except requests.RequestException as e:
            print(f"Telegram error: {e}")


# ── Mumbai relay (portals block GitHub's overseas servers) ───────────────────

RELAY_URL = os.getenv("RELAY_URL", "").strip().rstrip("/")
RELAY_SECRET = os.getenv("RELAY_SECRET", "").strip()


class RelayResponse:
    def __init__(self, status, text, url, headers):
        self.status_code = status
        self.text = text
        self.url = url
        self.headers = headers

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for {self.url}")


class RelaySession:
    """Looks like requests.Session but sends every request through the
    Mumbai relay, keeping cookies between calls."""

    def __init__(self):
        self.headers = {}
        self.cookies = {}

    def request(self, method, url, json=None, timeout=30, **kwargs):
        hdrs = dict(self.headers)
        body = None
        if json is not None:
            import json as _json
            body = _json.dumps(json)
            hdrs.setdefault("Content-Type", "application/json")
        try:
            r = requests.post(
                f"{RELAY_URL}/api/tender",
                json={"url": url, "method": method, "headers": hdrs,
                      "body": body, "cookies": self.cookies},
                headers={"x-relay-secret": RELAY_SECRET},
                timeout=timeout + 35,
            )
        except requests.RequestException:
            raise
        if r.status_code != 200:
            raise requests.RequestException(f"relay {r.status_code}: {r.text[:150]}")
        data = r.json()
        self.cookies.update(data.get("cookies") or {})
        return RelayResponse(data.get("status", 0), data.get("body", ""),
                             data.get("url", url), data.get("headers") or {})

    def get(self, url, timeout=30, **kwargs):
        return self.request("GET", url, timeout=timeout)

    def post(self, url, json=None, timeout=30, **kwargs):
        return self.request("POST", url, json=json, timeout=timeout)


def make_session():
    """Use the relay when RELAY_URL/RELAY_SECRET are set, else a normal session."""
    if RELAY_URL and RELAY_SECRET:
        return RelaySession()
    return requests.Session()


# ── Helpers ───────────────────────────────────────────────────────────────────

def strip_number(title):
    return re.sub(r'^\d+\.\s*', '', title).strip()


def truncate(text, length=75):
    return text if len(text) <= length else text[:length].rstrip() + "..."


def extract_section(text, start_marker, end_marker):
    start = text.find(start_marker)
    if start == -1:
        return []
    end = text.find(end_marker, start)
    if end == -1:
        return []
    return [l.strip() for l in text[start:end].splitlines() if l.strip()]


def parse_entries(lines):
    entries = []
    try:
        idx = lines.index("Bid Opening Date") + 1
    except ValueError:
        return entries
    data = lines[idx:]
    for i in range(0, len(data), 4):
        chunk = data[i:i + 4]
        if len(chunk) < 4:
            continue
        entries.append({
            "title":   chunk[0],
            "ref":     chunk[1],
            "closing": chunk[2],
            "opening": chunk[3]
        })
    return entries


def in_pmgsy_watchlist(location):
    return any(place.lower() in location.lower() for place in PMGSY_WATCHLIST)


def in_ongc_watchlist(location):
    return any(place.lower() in location.lower() for place in ONGC_WATCHLIST)


# ── Process NIC sites ─────────────────────────────────────────────────────────

def fetch_nic_detail(session, link):
    """Fetch a NIC tender detail page using session cookies and extract
    location, pincode, tender value, product category, and tender ID.
    """
    details = {"location": "", "pincode": "", "value": "", "category": "", "tender_id": ""}
    try:
        resp = session.get(link, timeout=30)
        if resp.status_code != 200 or "Stale Session" in resp.text:
            return details

        dsoup = BeautifulSoup(resp.text, "html.parser")
        dtext = dsoup.get_text("\n", strip=True)

        # Match Location that is immediately followed by Pincode to avoid
        # grabbing an earlier unrelated "Location" link from the nav menu
        # (e.g. "Tenders by Location")
        loc_pin_match = re.search(r"Location\s*\n(.+)\s*\nPincode\s*\n(\d+)", dtext)
        if loc_pin_match:
            details["location"] = loc_pin_match.group(1).strip()
            details["pincode"] = loc_pin_match.group(2).strip()

        value_match = re.search(r"Tender Value in ₹\s*\n([\d,]+)", dtext)
        if value_match:
            details["value"] = value_match.group(1).strip()

        category_match = re.search(r"Product Category\s*\n(.+)", dtext)
        if category_match:
            details["category"] = category_match.group(1).strip()

        tid_match = re.search(r"Tender ID\s*\n(\S+)", dtext)
        if tid_match:
            details["tender_id"] = tid_match.group(1).strip()

    except requests.RequestException as e:
        print(f"Detail fetch failed: {e}")

    return details


def process_site(site, seen_tenders):
    name = site["name"]
    display = site["display"]
    url = site["url"]
    watchlist = site["watchlist"]

    print(f"\n--- Processing {name} ---")

    api = site["api"]
    session = make_session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": url.rstrip("/"),
        "Referer": url,
    })

    data = None
    for attempt in range(3):
        print(f"{name}: Attempt {attempt + 1}/3...")
        data = _pmgsy_post(session, "get-home-page-active-tenders", {}, api=api)
        if data and data.get("latestTenders", {}).get("latestTendersList"):
            break
        data = None

    tenders = []
    if data:
        for item in data["latestTenders"]["latestTendersList"]:
            tenders.append({
                "title": re.sub(r"\s+", " ", item.get("tenderTitle") or "").strip(),
                "ref": item.get("referenceNo", ""),
                "closing": item.get("closingDate", ""),
                "opening": item.get("BidOpeningDate", ""),
                "id": item.get("id", ""),
            })
    print(f"Tenders found: {len(tenders)}")
    if not tenders:
        warn_once(f"{name}_zero", f"⚠️ <b>{display}</b>: the site returned no tenders. It may have changed — please check the scraper.")
        return False

    updated = False

    for tender in tenders:
        title = strip_number(tender["title"])
        unique_ref = f"{name}|{tender['ref']}"

        if unique_ref in seen_tenders:
            print(f"{name}: {title[:70]} (already seen)")
            continue

        # Quick title-based check first — if it matches, we can skip
        # opening the detail page just to confirm location; the title
        # itself already tells us it's a watchlist match.
        title_matched = next((p for p in watchlist if p.lower() in title.lower()), None)

        # Always fetch detail page (unless already confirmed via title)
        # so we catch tenders whose title is generic but whose actual
        # Location field is in our watchlist districts.
        details = {"location": "", "pincode": "", "value": "", "category": "", "tender_id": ""}
        detail = _pmgsy_post(session, "tender-details", {"workItemId": tender["id"]}, api=api)
        if detail:
            try:
                wi = detail["tenderOtherInfo"]["tenderWorkItemDetails"]
                details = {
                    "location": (wi.get("location") or "").strip(),
                    "pincode": str(wi.get("pincode") or ""),
                    "value": wi.get("tenderValue") or "",
                    "category": wi.get("productCategory") or "",
                    "tender_id": detail.get("tenderDetails", {}).get("tenderId", ""),
                }
            except (KeyError, TypeError) as e:
                print(f"{name}: unexpected detail format: {e}")

        location_matched = next((p for p in watchlist if p.lower() in details["location"].lower()), None) if details["location"] else None

        matched = title_matched or location_matched

        if not matched:
            print(f"{name}: {title[:70]} → Location: {details['location'] or 'N/A'} (no match)")
            continue

        print(f"{name}: {title[:70]} → Location: {details['location'] or 'N/A'} MATCHED via {'title' if title_matched else 'location field'}")

        save_to_db(title, tender["ref"], tender["closing"], tender["opening"], name, details["location"])

        location_display = details["location"] or matched
        msg = (
            f"🚨 <b>NEW TENDER</b> · {display}\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>{truncate(title)}</b>\n\n"
            + (f"📍 <b>Location:</b> {location_display}\n" if location_display else "")
            + (f"📮 <b>Pincode:</b> {details['pincode']}\n" if details["pincode"] else "")
            + (f"💰 <b>Value:</b> ₹{details['value']}\n" if details["value"] else "")
            + (f"🏷 <b>Category:</b> {details['category']}\n" if details["category"] else "")
            + f"📎 <b>Ref:</b> {tender['ref']}\n"
            + (f"🆔 <b>Tender ID:</b> {details['tender_id']}\n" if details["tender_id"] else "")
            + f"📅 <b>Closing:</b> {tender['closing']}\n\n"
            f"🔗 <a href=\"{url}\">View on {display}</a>"
        )
        send_telegram(msg)
        seen_tenders.append(unique_ref)
        updated = True
        print(f"NEW TENDER: {title}")

    return updated


# ── PMGSY Scraper ─────────────────────────────────────────────────────────────

PMGSY_API = "https://pmgsytendersasm.gov.in/nggepnic_home_service/home"


def _pmgsy_find_token(obj):
    """Return the first string value whose key contains 'token' (any depth)."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if "token" in k.lower() and isinstance(v, str) and v:
                return v
        for v in obj.values():
            found = _pmgsy_find_token(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _pmgsy_find_token(v)
            if found:
                return found
    return ""


def _pmgsy_get_token(session, api=None):
    api = api or PMGSY_API
    """The new PMGSY site hands out an anonymous token via getToken.
    Exact URL/format is not confirmed, so try the likely variants and log
    what happens so it can be tuned from the Actions log."""
    for method in ("POST", "GET"):
        url = f"{api}/getToken"
        try:
            r = session.request(method, url, json={} if method == "POST" else None, timeout=30)
            print(f"PMGSY: getToken {method} → {r.status_code} {r.text[:80].replace(chr(10), ' ')}")
            if r.status_code != 200:
                continue
            token = _pmgsy_find_token(r.json()) if "json" in r.headers.get("Content-Type", "") else ""
            if token:
                return token
            if r.text.strip() and len(r.text) < 4000 and "<" not in r.text[:5]:
                return r.text.strip().strip('"')
        except (requests.RequestException, ValueError) as e:
            print(f"PMGSY: getToken {method} failed: {e}")
    return ""


def _pmgsy_post(session, path, payload, retry_with_token=True, api=None):
    api = api or PMGSY_API
    url = f"{api}/{path}"
    for attempt in range(2):
        try:
            r = session.post(url, json=payload, timeout=45)
            if r.status_code in (401, 403) and retry_with_token and attempt == 0:
                token = _pmgsy_get_token(session, api)
                if token:
                    session.headers["authorization"] = f"Bearer {token}"
                    session.headers["client-security-token"] = token
                    continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            print(f"PMGSY: {path} failed (attempt {attempt + 1}): {e}")
    return None


def fetch_pmgsy_tenders():
    session = make_session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-IN,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": "https://pmgsytendersasm.gov.in",
        "Referer": "https://pmgsytendersasm.gov.in/",
    })

    print("\n--- Processing pmgsy ---")
    data = None
    for attempt in range(3):
        print(f"PMGSY: Attempt {attempt + 1}/3...")
        data = _pmgsy_post(session, "get-home-page-active-tenders", {})
        if data and data.get("latestTenders", {}).get("latestTendersList"):
            break
        data = None

    if not data:
        print("PMGSY: could not load tender list")
        warn_once("pmgsy_zero", "⚠️ <b>PMGSY Assam</b>: the site returned no tenders. It may have changed again — please check the scraper.")
        return []

    items = data["latestTenders"]["latestTendersList"]
    print(f"PMGSY: Found {len(items)} tenders")

    results = []
    for item in items:
        road_code = (item.get("tenderTitle") or "").strip()
        detail_title = road_code
        location = pincode = value = category = tender_id = ""

        detail = _pmgsy_post(session, "tender-details", {"workItemId": item.get("id", "")})
        if detail:
            try:
                wi = detail["tenderOtherInfo"]["tenderWorkItemDetails"]
                wd = re.sub(r"\s+", " ", wi.get("workDescription") or "").strip()
                if wd:
                    detail_title = wd
                location = (wi.get("location") or "").strip()
                pincode = str(wi.get("pincode") or "")
                value = wi.get("tenderValue") or ""
                category = wi.get("productCategory") or ""
                tender_id = detail.get("tenderDetails", {}).get("tenderId", "")
            except (KeyError, TypeError) as e:
                print(f"PMGSY: unexpected detail format for {road_code}: {e}")
        print(f"PMGSY: {road_code} → Location: {location} Pincode: {pincode} Value: {value} Category: {category} TenderID: {tender_id}")

        results.append({
            "title": detail_title,
            "road_code": road_code,
            "ref": item.get("referenceNo", ""),
            "closing": item.get("closingDate", ""),
            "opening": item.get("BidOpeningDate", ""),
            "location": location,
            "pincode": pincode,
            "value": value,
            "category": category,
            "tender_id": tender_id,
        })

    return results


def process_pmgsy(seen_tenders):
    tenders = fetch_pmgsy_tenders()
    if not tenders:
        return False

    updated = False

    for tender in tenders:
        if not in_pmgsy_watchlist(tender["location"]):
            print(f"PMGSY: Skipping {tender['road_code']} — Location: {tender['location']} not in watchlist")
            continue

        unique_ref = f"pmgsy|{tender['road_code']}"
        if unique_ref in seen_tenders:
            continue

        save_to_db(tender["title"], tender["road_code"], tender["closing"], tender["opening"], "pmgsy", tender["location"])

        msg = (
            f"🚨 <b>NEW TENDER</b> · PMGSY Assam\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>{truncate(tender['title'])}</b>\n\n"
            f"📍 <b>Location:</b> {tender['location']}\n"
            + (f"📮 <b>Pincode:</b> {tender['pincode']}\n" if tender['pincode'] else "")
            + (f"💰 <b>Value:</b> ₹{tender['value']}\n" if tender['value'] else "")
            + (f"🏷 <b>Category:</b> {tender['category']}\n" if tender['category'] else "")
            + f"📎 <b>Ref:</b> {tender['ref']}\n"
            f"🛣 <b>Road Code:</b> {tender['road_code']}\n"
            + (f"🆔 <b>Tender ID:</b> {tender['tender_id']}\n" if tender['tender_id'] else "")
            + f"📅 <b>Closing:</b> {tender['closing']}\n\n"
            f"🔗 <a href=\"{PMGSY_URL}\">View on PMGSY Assam</a>"
        )
        send_telegram(msg)
        seen_tenders.append(unique_ref)
        updated = True
        print(f"NEW PMGSY TENDER: {tender['title'][:60]} [{tender['location']}]")

    return updated


# ── ONGC Scraper ─────────────────────────────────────────────────────────────

def fetch_ongc_tenders():
    resp = None
    for attempt in range(3):
        try:
            print(f"ONGC: Attempt {attempt + 1}/3...")
            resp = requests.get(
                ONGC_URL,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                timeout=90
            )
            resp.raise_for_status()
            break
        except requests.RequestException as e:
            print(f"ONGC: Attempt {attempt + 1} failed: {e}")
            if attempt == 2:
                print("ONGC: All attempts failed, skipping")
                return []

    soup = BeautifulSoup(resp.text, "html.parser")
    text = soup.get_text("\n", strip=True)
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    results = []
    tender_id_pattern = re.compile(r'^[A-Z0-9]{3,}[0-9]{2,}', re.IGNORECASE)
    uploaded_pattern = re.compile(r'^Uploaded on (\d{4}-\d{2}-\d{2})')

    i = 0
    while i < len(lines):
        line = lines[i]
        if tender_id_pattern.match(line) and i + 3 < len(lines):
            next_line = lines[i + 1]
            uploaded_match = uploaded_pattern.match(next_line)
            if uploaded_match:
                tender_id = line.strip()
                upload_date = uploaded_match.group(1)
                title = lines[i + 2] if i + 2 < len(lines) else ""
                meta = lines[i + 3] if i + 3 < len(lines) else ""
                loc_match = re.findall(r'\[([^\]]+)\]', meta)
                location = loc_match[0] if loc_match else ""
                category = loc_match[1] if len(loc_match) > 1 else ""
                print(f"ONGC: {tender_id} → [{location}] {title[:50]}")
                if in_ongc_watchlist(location):
                    results.append({
                        "tender_id": tender_id,
                        "title": title,
                        "location": location,
                        "category": category,
                        "upload_date": upload_date,
                        "ref": tender_id,
                    })
                i += 4
                continue
        i += 1

    print(f"ONGC: Found {len(results)} watchlist tenders")
    return results


def process_ongc(seen_tenders):
    print("\n--- Processing ONGC ---")
    tenders = fetch_ongc_tenders()
    if not tenders:
        return False

    updated = False

    for tender in tenders:
        unique_ref = f"ongc|{tender['ref']}"
        if unique_ref in seen_tenders:
            continue

        save_to_db(tender["title"], tender["ref"], "", "", "ongc", tender["location"])

        msg = (
            f"🚨 <b>NEW TENDER</b> · ONGC\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"<b>{truncate(tender['title'])}</b>\n\n"
            f"📍 <b>Location:</b> {tender['location']}\n"
            f"🏷 <b>Category:</b> {tender['category']}\n"
            f"📎 <b>Ref:</b> {tender['ref']}\n"
            f"📅 <b>Uploaded:</b> {tender['upload_date']}\n\n"
            f"🔗 <a href=\"{ONGC_URL}\">View on ONGC</a>"
        )
        send_telegram(msg)
        seen_tenders.append(unique_ref)
        updated = True
        print(f"NEW ONGC TENDER: {tender['title'][:60]} [{tender['location']}]")

    return updated


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    seen_tenders = load_json(TENDER_FILE)
    print(f"Seen tenders loaded: {len(seen_tenders)}")

    any_update = False

    for site in SITES:
        updated = process_site(site, seen_tenders)
        if updated:
            any_update = True

    if process_pmgsy(seen_tenders):
        any_update = True

    if process_ongc(seen_tenders):
        any_update = True

    print(f"\nSaving tenders: {len(seen_tenders)}")

    save_json(TENDER_FILE, seen_tenders)

    save_last_run()
    print("Done")


if __name__ == "__main__":
    main()
