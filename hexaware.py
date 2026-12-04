"""
Hexaware India job scraper  (FIXED: Location + Posted Date now come from the site's own API)
---------------------------------
Collects: Job ID, Job Title, Location, Min/Max Experience, Job Link,
Posted Date, Job Description (plain text, no HTML tags)  ->  hexaware_jobs.csv

Why Location / Posted Date were blank before:
    Hexaware's careers site is an Oracle Cloud (HCM) site. It has NO schema.org
    JSON-LD block, so the old code found nothing. Now we read the data from the
    site's REST API (same data the page itself uses). The old JSON-LD / page-text
    method is kept only as a fallback.

Setup (run once):
    pip install playwright beautifulsoup4 pandas
    playwright install chromium

Run:
    python hexaware_job_scraper.py

Tip: set HEADLESS = False to watch the browser while debugging.
Old rows that have a blank Location or Posted Date are automatically re-scraped.
"""

import html
import json
import os
import random
import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import pandas as pd
from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

# ----------------------------- CONFIG ---------------------------------
# India-only search. If the site ignores the filter, open the site, set Country = India
# in its filters, copy the address-bar URL and paste it here (keep it as-is).
SEARCH_URL = "https://fa-etqo-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/jobs?location=India&locationId=300000000446279&locationLevel=country&mode=location"
# Role filter: keep a job only if its TITLE contains one of these (case-insensitive).
ROLE_KEYWORDS = ["data engineer"]
ROLE_FILTER = False               # False = keep every role (True = only ROLE_KEYWORDS)
MATCH_DESCRIPTION = False         # True = also match keywords inside the job description
DAYS_BACK = 30                    # keep only jobs posted in the last N days (None = no date filter)
KEEP_IF_NO_DATE = True            # keep jobs whose posted date can't be found
INDIA_ONLY = True                 # extra safety: drop any job whose country is not India
PAGE_SIZE = 10                    # jobs per results page (pagination uses ?from=0,10,20...)
MAX_PAGES = 5                     # safety cap; stops earlier when no new jobs appear
OUTPUT_CSV = "hexaware_jobs.csv"
HEADLESS = True
MIN_DELAY, MAX_DELAY = 1.5, 3.5   # polite random delay between requests (seconds)
RETRIES = 3
JOB_LINK_SELECTOR = "a[href*='/job/']"
COLUMNS = ["Job ID", "Job Title", "Location", "Min Experience", "Max Experience",
           "Job Link", "Posted Date", "Job Description"]

# Derived from SEARCH_URL (no need to edit)
_u = urlparse(SEARCH_URL)
ORIGIN = f"{_u.scheme}://{_u.netloc}"
_m = re.search(r"/sites/([^/]+)", _u.path)
SITE_NUMBER = _m.group(1) if _m else "CX_1"
# -----------------------------------------------------------------------


def pause():
    time.sleep(random.uniform(MIN_DELAY, MAX_DELAY))


def safe_goto(page, url):
    """Open a URL with retries and exponential backoff."""
    for attempt in range(1, RETRIES + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except PWTimeout:
                pass  # busy sites may never go idle; the DOM is usually ready anyway
            return True
        except Exception as e:
            print(f"  [retry {attempt}/{RETRIES}] {url} -> {e}")
            time.sleep(2 ** attempt)
    return False


def dismiss_cookie_banner(page):
    """Close the cookie popup so it can't block clicks or hide content."""
    selectors = [
        "#onetrust-accept-btn-handler",
        "section[ph-module='gdpr'] button.phw-s-accept-btn",
        "section[ph-module='gdpr'] button[data-ph-at-id*='accept' i]",
    ]
    for sel in selectors:
        try:
            btn = page.locator(sel).first
            btn.wait_for(state="visible", timeout=3000)
            btn.click()
            page.wait_for_timeout(1000)
            return
        except Exception:
            continue
    # Fallback: any button inside the popup whose text says accept/agree/allow
    try:
        page.locator("section[ph-module='gdpr']").get_by_role(
            "button", name=re.compile(r"accept|agree|allow", re.I)
        ).first.click(timeout=3000)
        page.wait_for_timeout(1000)
        return
    except Exception:
        pass
    # Last resort: hide the popup with CSS so it can't intercept anything
    page.add_style_tag(content="section[ph-module='gdpr'], #onetrust-consent-sdk "
                               "{display:none !important;}")


def clean_url(href, page):
    """Make the link absolute and drop query/fragment so duplicates collapse."""
    absolute = page.evaluate("u => new URL(u, location.href).href", href)
    return absolute.split("?")[0].split("#")[0]


def page_url(n):
    """SEARCH_URL with ?from=N&s=1 added, keeping any filters already in the URL."""
    parts = urlparse(SEARCH_URL)
    q = dict(parse_qsl(parts.query))
    q.update({"from": n * PAGE_SIZE, "s": 1})
    return urlunparse(parts._replace(query=urlencode(q)))


def is_india(countries, location_text):
    """True if the job is in India. Unknown location -> keep it (can't tell)."""
    codes = {str(c).strip().lower() for c in countries if c}
    if codes:
        return bool(codes & {"in", "ind", "india"})
    return (not location_text) or "india" in location_text.lower()


def matches_role(title, description):
    """True if the title (and optionally the description) mentions a wanted role keyword."""
    if not ROLE_FILTER:
        return True
    haystack = title.lower() + (" " + description.lower() if MATCH_DESCRIPTION else "")
    return any(k in haystack for k in ROLE_KEYWORDS)


def is_recent(posted):
    """True if 'posted' (YYYY-MM-DD) is within the last DAYS_BACK days."""
    if not DAYS_BACK:
        return True
    try:
        d = datetime.strptime(posted[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return KEEP_IF_NO_DATE
    return d >= date.today() - timedelta(days=DAYS_BACK)


def clean_description(raw):
    """Turn escaped or raw HTML into plain text with sensible line breaks."""
    text = raw or ""
    # The site's HTML may be escaped (&lt;p&gt;), sometimes twice -> unescape until stable
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    # Keep paragraph/line structure before removing tags
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|ul|ol|h[1-6]|tr)>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    # Strip whatever tags remain
    text = BeautifulSoup(text, "html.parser").get_text()
    # Tidy whitespace
    text = text.replace("\xa0", " ")
    # Collapse all line breaks/extra spaces into ONE single paragraph
    return " ".join(text.split())


def collect_job_links(page):
    """Load results pages directly with ?from=N and collect unique job URLs."""
    links = {}
    for page_no in range(MAX_PAGES):
        url = page_url(page_no)
        if not safe_goto(page, url):
            print(f"Could not open {url} - stopping.")
            break
        if page_no == 0:
            dismiss_cookie_banner(page)

        try:
            page.wait_for_selector(JOB_LINK_SELECTOR, timeout=15000)
        except PWTimeout:
            print("No job links on this page - reached the end.")
            break

        before = len(links)
        for a in page.locator(JOB_LINK_SELECTOR).all():
            href = a.get_attribute("href")
            if href:
                links[clean_url(href, page)] = True
        print(f"Results page {page_no + 1}: {len(links)} unique links so far")

        if len(links) == before:          # nothing new -> last page
            break
        pause()
    return list(links)


def parse_experience(text):
    """Return (min, max) years from phrases like '3-5 years', '5+ years', '2 to 4 yrs'."""
    m = re.search(r"years? of experience[^0-9]{0,40}(\d+)\s*(?:\+|(?:-|–|to)\s*(\d+))?",
                  text, re.I) or \
        re.search(r"(\d+)\s*(?:\+|(?:-|–|to)\s*(\d+))?\s*(?:years|yrs)", text, re.I)
    if not m:
        return "", ""
    return m.group(1), m.group(2) or ""


def get_jobposting_jsonld(soup):
    """Find the schema.org JobPosting block, if the page has one (fallback only)."""
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            blob = json.loads(tag.string or "")
        except json.JSONDecodeError:
            continue
        for item in (blob if isinstance(blob, list) else [blob]):
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


# ------------------------- Oracle HCM REST API -------------------------
def fetch_job_api(page, job_id):
    """Get one job's details from the site's REST API. Returns {} if it fails."""
    if not job_id:
        return {}
    url = (f"{ORIGIN}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails"
           f"?expand=all&onlyData=true"
           f"&finder=ById;Id=%22{job_id}%22,siteNumber={SITE_NUMBER}")
    for attempt in range(1, RETRIES + 1):
        try:
            r = page.request.get(url, headers={"Accept": "application/json"}, timeout=30000)
            if r.ok:
                items = r.json().get("items") or []
                if items:
                    return items[0]
            else:
                print(f"  [api {r.status}] job {job_id}, attempt {attempt}")
        except Exception as e:
            print(f"  [api error] job {job_id}, attempt {attempt}: {str(e)[:80]}")
        time.sleep(2 * attempt)
    return {}


def api_locations(api):
    """Return (location_text, [country codes]) from the API record."""
    places, countries = [], []

    def add(name, country=None):
        name = (name or "").strip()
        if name and name not in places:
            places.append(name)
        if country:
            countries.append(country)

    add(api.get("PrimaryLocation"), api.get("PrimaryLocationCountry"))
    for key in ("secondaryLocations", "otherWorkLocations", "workLocation"):
        extra = api.get(key) or []
        extra = extra if isinstance(extra, list) else [extra]
        for e in extra:
            if not isinstance(e, dict):
                continue
            name = e.get("Name") or e.get("LocationName") or e.get("TownOrCity")
            add(name, e.get("Country") or e.get("CountryCode"))
    return " | ".join(places), countries


def api_description(api):
    """Join description + responsibilities + qualifications into clean text."""
    chunks = []
    for key in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr",
                "ExternalQualificationsStr", "CorporateDescriptionStr"):
        v = api.get(key)
        if v:
            chunks.append(clean_description(v))
    return " ".join(chunks)


def parse_job(page, url):
    """Extract one job's details: REST API first, JSON-LD / page text as fallback."""
    # ---- Job ID (from the URL: .../job/12345/...) ----
    m = re.search(r"/job/([^/?#]+)", url)
    job_id = m.group(1) if m else ""

    api = fetch_job_api(page, job_id)

    if not safe_goto(page, url):
        return None
    dismiss_cookie_banner(page)
    soup = BeautifulSoup(page.content(), "html.parser")
    data = get_jobposting_jsonld(soup)          # usually empty on this site

    if not api and not data:
        print(f"  [warn] no API data and no JSON-LD for {url}")

    # ---- Title ----
    h1 = soup.find("h1")
    title = api.get("Title") or data.get("title") or (h1.get_text(strip=True) if h1 else "")

    # ---- Location ----
    location, countries = api_locations(api)
    if not location:                            # fallback: JSON-LD
        locs = data.get("jobLocation") or []
        locs = locs if isinstance(locs, list) else [locs]
        places = []
        for loc in locs:
            addr = (loc or {}).get("address", {}) or {}
            parts = [addr.get("addressLocality"), addr.get("addressRegion"),
                     addr.get("addressCountry")]
            places.append(", ".join(str(p) for p in parts if p))
            c = addr.get("addressCountry")
            countries.append(c.get("name") if isinstance(c, dict) else c)
        location = " | ".join(p for p in places if p)

    if INDIA_ONLY and not is_india(countries, location):
        print(f"  [skip - not India] {location}")
        return None

    # ---- Description ----
    description = api_description(api)
    if not description and data.get("description"):
        description = clean_description(data["description"])
    if not description:
        main = soup.find("main") or soup
        description = clean_description(main.get_text("\n", strip=True))

    if not matches_role(title, description):
        print(f"  [skip - not a data engineering role] {title}")
        return None

    # ---- Posted date ----
    posted = (api.get("ExternalPostedStartDate") or api.get("PostedDate")
              or data.get("datePosted") or "")[:10]
    if not is_recent(posted):
        print(f"  [skip - older than {DAYS_BACK} days] {posted}")
        return None

    if not location or not posted:
        print(f"  [warn] job {job_id}: location='{location}' posted='{posted}' "
              f"| api keys: {sorted(api.keys())[:15]}")

    exp_min, exp_max = parse_experience(description)

    return {
        "Job ID": job_id,
        "Job Title": title,
        "Location": location,
        "Min Experience": exp_min,
        "Max Experience": exp_max,
        "Job Link": url,
        "Posted Date": posted,
        "Job Description": description,
    }


def main():
    done = set()
    if os.path.exists(OUTPUT_CSV):                       # resume support
        old = pd.read_csv(OUTPUT_CSV, encoding="utf-8-sig", dtype=str).fillna("")
        # Remove HTML tags from rows saved by earlier runs, too
        old["Job Description"] = old["Job Description"].apply(clean_description)
        # Rows saved with blank Location / Posted Date are dropped so they get re-scraped
        bad = (old["Location"].str.strip() == "") | (old["Posted Date"].str.strip() == "")
        if bad.any():
            print(f"Re-scraping {int(bad.sum())} old rows that had blank Location/Posted Date")
        old = old[~bad]
        try:
            old.to_csv(OUTPUT_CSV, index=False, encoding="utf-8-sig")
        except PermissionError:
            raise SystemExit(f"Close {OUTPUT_CSV} in Excel first, then run again.")
        done = set(old["Job Link"])
        print(f"Resuming: {len(done)} jobs already saved (descriptions cleaned)")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        ctx = browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
            locale="en-US",
            viewport={"width": 1366, "height": 900},
        )
        page = ctx.new_page()

        links = [l for l in collect_job_links(page) if l not in done]
        print(f"{len(links)} new jobs to scrape")

        for i, url in enumerate(links, 1):
            try:
                row = parse_job(page, url)
            except Exception as e:                        # one bad page must not kill the run
                print(f"  [skip] {url} -> {e}")
                continue
            if row:
                pd.DataFrame([row], columns=COLUMNS).to_csv(
                    OUTPUT_CSV, mode="a", index=False,
                    header=not os.path.exists(OUTPUT_CSV), encoding="utf-8-sig")
                print(f"[{i}/{len(links)}] {row['Job ID']} - {row['Job Title']} | "
                      f"{row['Location']} | {row['Posted Date']}")
            pause()

        browser.close()
    print(f"Done -> {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
