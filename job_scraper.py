# """
# job_scraper.py - Capgemini + Tech Mahindra job extraction in ONE file.

# Setup:
#     pip install requests beautifulsoup4 pandas playwright
#     playwright install chromium        (only needed for Tech Mahindra)

# Usage:
#     python job_scraper.py              # Capgemini -> Tech Mahindra -> merged all_jobs.csv
#     python job_scraper.py capgemini    # only Capgemini   -> capgemini_jobs.csv
#     python job_scraper.py techm        # only Tech Mahindra -> techmahindra_jobs.csv
#     python job_scraper.py merge        # only merge the two existing CSVs -> all_jobs.csv

# Each site keeps its own CSV (so Tech Mahindra's resume logic keeps working);
# the merged file is built at the end.

# Formatting: locations are written as "Chennai" (first letter of each word capital);
# experience is split into "Minimum Experience" / "Maximum Experience" (5-13 -> 5 and 13).

# Filters (see the FILTERS block in CONFIG): title contains "data engineer",
# location in India, posted in the last 7 days.
#   - Capgemini: date comes from the API (indexed_at, falling back to update_date) and is
#     saved as a single posted_date column (indexed_at / update_date are not saved).
#   - Tech Mahindra: the listing shows NO posting date, so the date is "first seen by
#     this script" (first_seen). It only becomes meaningful after repeated runs.
# """
# import os
# import re
# import sys
# import time
# from datetime import date

# import pandas as pd
# import requests
# from bs4 import BeautifulSoup

# # =============================== CONFIG ===============================
# CG_OUT = "capgemini_jobs.csv"
# TM_OUT = "techmahindra_jobs.csv"
# ALL_OUT = "all_jobs.csv"

# # --- Capgemini ---
# CG_API_URL = "https://www.capgemini.com/wp-json/macs/v1/jobs"
# CG_HEADERS = {
#     "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
#                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
#     "Accept": "application/json",
# }
# CG_PAGE_SIZE = 11
# CG_COUNTRY = "in-en"
# CG_MAX_PAGES = None          # set e.g. 2 for a quick test
# CG_EXTRACT_EXPERIENCE = True  # Capgemini's API has no experience field: try to read "X-Y years" from the description
# EXP_MIN = "Minimum Experience"
# EXP_MAX = "Maximum Experience"
# CG_COLUMNS = ["id", "title", "location", EXP_MIN, EXP_MAX, "description_stripped",
#               "apply_job_link", "posted_date"]

# # --- Tech Mahindra ---
# TM_START_URLS = [
#     "https://careers.techmahindra.com/",                          # Home Recent Jobs
#     "https://careers.techmahindra.com/CurrentOpportunity.aspx",   # IT full list
# ]
# TM_DETAIL_URL = "https://careers.techmahindra.com/JobDetails.aspx"
# TM_FETCH_DETAILS = True
# TM_MAX_PAGES = 300           # set 1 for a quick test
# TM_RETRIES = 3
# TM_COLUMNS = ["title", EXP_MIN, EXP_MAX, "skills", "location", "apply_link", "summary", "job_id", "first_seen"]
# TM_MODE = {"v": None}        # auto-detects whether APPLY opens a new tab or the same tab
# TM_OLD = {}                  # rows from a previous run (resume)

# # --- FILTERS (applied to both sites) ---
# ROLE_KEYWORDS = ["data engineer",
#     "data analyst",
#     "business analyst",
#     "analyst",
#     "software engineer"]   # keep a job if its title contains any of these (case-insensitive)
# DAYS =30                          # keep jobs from the last N days
# KEEP_UNKNOWN_DATE = False           # rows whose date can't be read: keep (True) or drop (False)
# # Used for Tech Mahindra (Capgemini is already limited to India by country code "in-en").
# # Add any Indian city you see in the "skipped locations" printout at the end of a run.
# INDIA_KEYWORDS = [
#     "india", "bangalore", "bengaluru", "hyderabad", "pune", "chennai", "mumbai", "navi mumbai",
#     "noida", "gurgaon", "gurugram", "delhi", "kolkata", "ahmedabad", "kochi", "cochin",
#     "coimbatore", "thiruvananthapuram", "trivandrum", "nagpur", "indore", "jaipur",
#     "bhubaneswar", "vijayawada", "visakhapatnam", "vizag", "mysore", "mysuru", "chandigarh",
#     "mohali", "lucknow", "nashik", "vadodara", "madurai", "mangalore", "mangaluru", "bhopal",
#     "patna", "ranchi", "raipur", "hubli", "belgaum", "belagavi", "guwahati", "dehradun",
#     "faridabad", "ghaziabad", "greater noida", "thane", "surat", "rajkot", "udaipur",
#     "tirupati", "nellore", "warangal", "kakinada", "pondicherry", "puducherry", "jamshedpur",
# ]

# # --- Merged output ---
# ALL_COLUMNS = [
#     "company", "job_id", "title", "location", EXP_MIN, EXP_MAX, "skills",
#     "description", "apply_link", "posted_date",
# ]


# # ============================== SHARED ================================
# def clean(s):
#     s = str(s).replace("\xa0", " ").replace("Â", " ")
#     return re.sub(r"\s+", " ", s).strip()


# def format_location(loc):
#     """CHENNAI -> Chennai, 'navi MUMBAI, pune' -> 'Navi Mumbai, Pune'."""
#     if loc is None:
#         return ""
#     return re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), clean(loc))


# def _num(x):
#     f = float(x)
#     return str(int(f)) if f.is_integer() else str(f)


# def parse_experience(text):
#     """'5-13' -> ('5','13'); '5 to 8 Years' -> ('5','8'); '3+' -> ('3',''); '4' -> ('4','4'); no number -> ('','')."""
#     t = clean(text or "").lower()
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)", t)
#     if m:
#         return _num(m.group(1)), _num(m.group(2))
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(\+)?", t)
#     if not m:
#         return "", ""
#     lo = _num(m.group(1))
#     return lo, ("" if m.group(2) else lo)


# def cg_experience(description):
#     """Capgemini: only trusts an explicit range like '3-5 years' / '3 to 5 yrs' in the description."""
#     t = clean(description or "").lower()
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", t)
#     return (_num(m.group(1)), _num(m.group(2))) if m else ("", "")


# def is_role_match(title):
#     t = clean(title or "").lower()
#     return any(k in t for k in ROLE_KEYWORDS)


# def is_india(location):
#     loc = clean(location or "").lower()
#     return any(k in loc for k in INDIA_KEYWORDS)


# def parse_date(v):
#     """Return a naive-UTC Timestamp, or None if the value can't be read."""
#     if v is None:
#         return None
#     s = str(v).strip()
#     if not s or s.lower() in ("nan", "none", "nat"):
#         return None
#     try:
#         if re.fullmatch(r"\d{9,13}(\.\d+)?", s):        # epoch seconds or milliseconds
#             n = float(s)
#             if n > 1e11:
#                 n /= 1000.0
#             ts = pd.to_datetime(n, unit="s", utc=True)
#         else:
#             ts = pd.to_datetime(s, utc=True)
#     except Exception:
#         return None
#     if pd.isna(ts):
#         return None
#     return ts.tz_convert(None)


# def best_date(*values):
#     for v in values:
#         d = parse_date(v)
#         if d is not None:
#             return d
#     return None


# def fmt_date(d):
#     return d.strftime("%Y-%m-%d") if d is not None else ""


# def cutoff():
#     return pd.Timestamp.now(tz="UTC").tz_convert(None).normalize() - pd.Timedelta(days=DAYS)


# def keep_by_date(d):
#     if d is None:
#         return KEEP_UNKNOWN_DATE
#     return d >= cutoff()


# # ============================== CAPGEMINI =============================
# def cg_pick(job, words, exclude=()):
#     """Return the first non-empty value whose key contains any of the words."""
#     for k, v in job.items():
#         kl = k.lower()
#         if any(w in kl for w in words) and not any(x in kl for x in exclude) and v:
#             return v
#     return None


# def cg_parse_job(job):
#     desc = job.get("description_stripped") or ""
#     if not desc and job.get("description"):
#         desc = BeautifulSoup(job["description"], "html.parser").get_text("\n")

#     loc = job.get("location") or cg_pick(job, ("location", "city"), exclude=("country",))
#     if isinstance(loc, list):
#         loc = ", ".join(str(x) for x in loc)
#     lo, hi = cg_experience(desc) if CG_EXTRACT_EXPERIENCE else ("", "")

#     return {
#         "id": job.get("id"),
#         "title": job.get("title"),
#         "location": format_location(loc),
#         EXP_MIN: lo,
#         EXP_MAX: hi,
#         "description_stripped": desc,
#         "indexed_at": job.get("indexed_at"),
#         "update_date": cg_pick(job, ("updated", "update", "modified")),
#         "apply_job_link": cg_pick(job, ("apply",), exclude=("count",)) or cg_pick(job, ("url", "link")),
#     }


# def cg_fetch_page(page, retries=3):
#     for attempt in range(1, retries + 1):
#         r = None
#         try:
#             r = requests.get(
#                 CG_API_URL,
#                 params={"country_code": CG_COUNTRY, "size": CG_PAGE_SIZE, "page": page},
#                 headers=CG_HEADERS, timeout=30,
#             )
#             if r.status_code == 200:
# #                 return r.json()
# #             print(f"[Capgemini] page {page}: status {r.status_code}, retry {attempt}")
# #         except ValueError:
# #             print(f"[Capgemini] page {page}: not JSON -> {r.text[:150]!r}, retry {attempt}")
# #         except requests.RequestException as e:
# #             print(f"[Capgemini] page {page}: {e}, retry {attempt}")
# #         time.sleep(3 * attempt)
# #     return None


# # def scrape_capgemini(max_pages=CG_MAX_PAGES):
# #     rows, page, total, scanned = [], 1, None, 0
# #     while True:
# #         payload = cg_fetch_page(page)
# #         if payload is None:
# #             print(f"[Capgemini] page {page} failed. Saving what we have so far.")
# #             break

# #         if total is None:
# #             total = payload.get("count")
# #             print("[Capgemini] total jobs on site:", total)

# #         jobs = payload.get("data") or []
# #         if not jobs:
# #             break

# #         if page == 1:
# #             print("[Capgemini] job keys:", list(jobs[0].keys()))
# #             for j in jobs[:3]:
# #                 print("[Capgemini] sample dates (indexed_at | update):",
# #                       j.get("indexed_at"), "|", cg_pick(j, ("updated", "update", "modified")))

# #         scanned += len(jobs)
# #         for j in jobs:
# #             r = cg_parse_job(j)
# #             if not is_role_match(r["title"]):
# #                 continue
# #             d = best_date(r["indexed_at"], r["update_date"])
# #             if not keep_by_date(d):
# #                 continue
# #             r["posted_date"] = fmt_date(d)
# #             rows.append(r)
# #         print(f"[Capgemini] page {page}: scanned {scanned}, matching so far {len(rows)}")

# #         if (total and scanned >= total) or (max_pages and page >= max_pages):
# #             break
# #         page += 1
# #         time.sleep(1.5)

# #     df = pd.DataFrame(rows, columns=CG_COLUMNS).drop_duplicates(subset="id")
# #     df.to_csv(CG_OUT, index=False, encoding="utf-8-sig")
# #     print(f"[Capgemini] saved {len(df)} matching jobs -> {CG_OUT}")
# #     return df


# # # ============================ TECH MAHINDRA ===========================
# # TM_JS_CARDS = r"""
# # () => {
# #   const ok = el => { const t = el.innerText || ''; return /Skill/i.test(t) && /Experience/i.test(t) && /Location/i.test(t); };
# #   const sel = 'td, div, li, article';
# #   const all = [...document.querySelectorAll(sel)].filter(ok);
# #   const cards = all.filter(el => ![...el.querySelectorAll(sel)].some(ok));
# #   return cards.map(el => {
# #     const code = el.querySelector('input[id$="HdnJobCode"]');
# #     return { text: el.innerText || '', code: code ? code.value : '' };
# #   });
# # }
# # """
# # TM_JS_NUMS = r"""
# # () => [...document.querySelectorAll('a')].map(a => (a.innerText || '').trim())
# #         .filter(t => /^\d+$/.test(t)).map(Number)
# # """


# # def tm_settle(pg, t=8000):
# #     try:
# #         pg.wait_for_load_state("networkidle", timeout=t)
# #     except Exception:
# #         pass


# # def tm_load_old():
# #     try:
# #         df = pd.read_csv(TM_OUT, dtype=str).fillna("")
# #     except Exception:
# #         return {}
# #     if "first_seen" not in df.columns:
# #         df["first_seen"] = ""
# #     if EXP_MIN not in df.columns or EXP_MAX not in df.columns:      # CSV from an older version
# #         pairs = [parse_experience(e) for e in df["experience"]] if "experience" in df.columns else [("", "")] * len(df)
# #         df[EXP_MIN] = [a for a, _ in pairs]
# #         df[EXP_MAX] = [b for _, b in pairs]
# #     df["location"] = df["location"].map(format_location)
# #     # rows saved by an older version of the script have no first_seen: use the file's save date
# #     file_day = date.fromtimestamp(os.path.getmtime(TM_OUT)).isoformat()
# #     df.loc[df["first_seen"] == "", "first_seen"] = file_day
# #     return {r["job_id"]: r for r in df.to_dict("records") if r.get("job_id")}


# # def tm_save(rows):
# #     ids = {r["job_id"] for r in rows if r["job_id"]}
# #     # keeps relevant old rows not reached yet (also remembers their first_seen date)
# #     extra = [o for j, o in TM_OLD.items()
# #              if j not in ids and is_role_match(o.get("title", "")) and is_india(o.get("location", ""))]
# #     pd.DataFrame(rows + extra, columns=TM_COLUMNS).to_csv(TM_OUT, index=False, encoding="utf-8-sig")


# # def tm_parse_card(c):
# #     lines = [l.strip() for l in c["text"].split("\n") if l.strip()]
# #     lines = [l for l in lines if l.upper() not in ("APPLY/SHORTLIST", "APPLY", "SHORTLIST")]
# #     if lines and lines[0].upper() in ("IT", "BPS"):
# #         lines = lines[1:]
# #     t = " ".join(lines)
# #     skills = re.search(r"Skill(?:s| Set)\s*:\s*(.*?)\s*Experience", t, re.I)
# #     exp = re.search(r"Experience\s*:\s*(.*?)\s*Location", t, re.I)
# #     loc = re.search(r"Location\s*:\s*(.*)$", t, re.I)
# #     lo, hi = parse_experience(exp.group(1) if exp else "")
# #     return {
# #         "title": clean(lines[0]) if lines else "",
# #         EXP_MIN: lo,
# #         EXP_MAX: hi,
# #         "skills": clean(skills.group(1)) if skills else "",
# #         "location": format_location(loc.group(1)) if loc else "",
# #         "apply_link": TM_DETAIL_URL,
# #         "summary": "",
# #         "job_id": c["code"].strip(),
# #         "first_seen": date.today().isoformat(),
# #     }


# # def tm_go_next(page, visited):
# #     nums = sorted(n for n in set(page.evaluate(TM_JS_NUMS)) if n not in visited)
# #     if nums:
# #         visited.add(nums[0])
# #         label = str(nums[0])
# #         page.get_by_role("link", name=label, exact=True).first.click()
# #         return label
# #     for label in (">>", "Next", ">"):
# #         l = page.get_by_role("link", name=label, exact=True)
# #         if l.count():
# #             l.first.click()
# #             return label
# #     return None


# # def tm_replay(page, url, nav_path):
# #     """Go back to the listing and click through to the same page number."""
# #     page.goto(url, wait_until="domcontentloaded")
# #     tm_settle(page)
# #     time.sleep(2)
# #     for label in nav_path:
# #         page.get_by_role("link", name=label, exact=True).first.click()
# #         tm_settle(page)
# #         time.sleep(1.5)


# # def tm_apply_button(page, code):
# #     inp = page.locator(f'input[id$="HdnJobCode"][value="{code}"]')
# #     card = page.locator("div", has=inp).filter(has_text=re.compile("apply", re.I)).last
# #     return card.locator("a:has-text('APPLY'), button:has-text('APPLY'), input[value*='APPLY' i]").first


# # def tm_parse_detail(dp):
# #     body = clean(dp.inner_text("body"))
# #     m = re.search(r"Job Summary\s*(.*)", body)
# #     summary = m.group(1) if m else ""
# #     summary = re.split(r"\s(?:Why TechM|Terms of Use|© ?20)", summary)[0]
# #     return {"summary": summary[:6000]}


# # def tm_fetch_detail(ctx, page, code, url, nav_path):
# #     btn = tm_apply_button(page, code)
# #     if btn.count() == 0:
# #         return None

# #     dp = page
# #     if TM_MODE["v"] in (None, "tab"):
# #         try:
# #             with ctx.expect_page(timeout=5000 if TM_MODE["v"] is None else 20000) as pi:
# #                 btn.click()
# #             dp = pi.value
# #             TM_MODE["v"] = "tab"
# #         except Exception:
# #             if TM_MODE["v"] == "tab":
# #                 return None
# #             TM_MODE["v"] = "same"
# #             dp = page
# #     else:
# #         btn.click()

# #     try:
# #         dp.wait_for_load_state("domcontentloaded")
# #     except Exception:
# #         pass
# #     tm_settle(dp, 10000)
# #     try:
# #         dp.wait_for_selector("text=Job Summary", timeout=25000)
# #     except Exception:
# #         pass
# #     time.sleep(1)
# #     info = tm_parse_detail(dp)

# #     if dp is page:
# #         try:
# #             page.go_back(wait_until="domcontentloaded", timeout=30000)
# #             tm_settle(page)
# #         except Exception:
# #             pass
# #         time.sleep(1)
# #         ok = page.locator(f'input[id$="HdnJobCode"][value="{code}"]').count() > 0
# #         if not ok or "JobDetails" in page.url:
# #             tm_replay(page, url, nav_path)
# #     else:
# #         dp.close()
# #     return info


# # def tm_fetch_with_retry(ctx, page, code, url, nav_path):
# #     info = None
# #     for attempt in range(1, TM_RETRIES + 1):
# #         try:
# #             info = tm_fetch_detail(ctx, page, code, url, nav_path)
# #         except Exception as e:
# #             print(f"    attempt {attempt} error: {str(e)[:80]}")
# #             info = None
# #             try:
# #                 tm_replay(page, url, nav_path)
# #             except Exception:
# #                 pass
# #         if info and info["summary"]:
# #             return info
# #         print(f"    attempt {attempt}: summary empty, retrying...")
# #         if "JobDetails" in page.url or page.locator(f'input[id$="HdnJobCode"][value="{code}"]').count() == 0:
# #             try:
# #                 tm_replay(page, url, nav_path)
# #             except Exception:
# #                 pass
# #         time.sleep(2)
# #     return info


# # def scrape_techm():
# #     from playwright.sync_api import sync_playwright   # imported here so Capgemini runs without it

# #     TM_OLD.clear()
# #     TM_OLD.update(tm_load_old())
# #     TM_MODE["v"] = None
# #     print(f"[TechM] previously saved jobs: {len(TM_OLD)} (those with a summary are skipped)")
# #     rows, seen, skipped_loc = [], set(), set()

# #     with sync_playwright() as p:
# #         browser = p.chromium.launch(headless=False)
# #         ctx = browser.new_context(viewport={"width": 1400, "height": 900})
# #         ctx.set_default_timeout(90000)
# #         page = ctx.new_page()

# #         for url in TM_START_URLS:
# #             print("\n== Scraping:", url)
# #             page.goto(url, wait_until="domcontentloaded")
# #             tm_settle(page, 15000)
# #             time.sleep(3)
# #             for txt in ("Accept", "Accept All", "I Agree"):
# #                 try:
# #                     b = page.get_by_role("button", name=txt)
# #                     if b.count():
# #                         b.first.click()
# #                         time.sleep(1)
# #                         break
# #                 except Exception:
# #                     pass

# #             visited, nav_path, stale = {1}, [], 0
# #             for i in range(TM_MAX_PAGES):
# #                 cards = page.evaluate(TM_JS_CARDS)
# #                 new_rows, todo, fresh = [], [], 0
# #                 for c in cards:
# #                     row = tm_parse_card(c)
# #                     key = row["job_id"] or (row["title"], row["skills"], row[EXP_MIN], row[EXP_MAX], row["location"])
# #                     if not row["title"] or key in seen:
# #                         continue
# #                     seen.add(key)
# #                     fresh += 1
# #                     if not is_role_match(row["title"]):
# #                         continue
# #                     if not is_india(row["location"]):
# #                         skipped_loc.add(row["location"])
# #                         continue
# #                     old = TM_OLD.get(row["job_id"])
# #                     if old:
# #                         row["first_seen"] = old.get("first_seen") or row["first_seen"]
# #                     if old and old.get("summary"):
# #                         row["summary"] = old["summary"]
# #                     else:
# #                         todo.append(row)
# #                     rows.append(row)
# #                     new_rows.append(row)
# #                 print(f"[TechM] page step {i+1}: {len(cards)} cards, {fresh} unseen, "
# #                       f"{len(new_rows)} matching, {len(todo)} need summary, total {len(rows)}")
# #                 tm_save(rows)

# #                 if TM_FETCH_DETAILS:
# #                     for r in todo:
# #                         if not r["job_id"]:
# #                             continue
# #                         info = tm_fetch_with_retry(ctx, page, r["job_id"], url, nav_path)
# #                         if info:
# #                             r.update(info)
# #                         print(f"  {r['title']} | summary {len(r['summary'])} chars")
# #                         tm_save(rows)

# #                 if not cards:
# #                     break
# #                 stale = stale + 1 if not fresh else 0
# #                 if stale >= 2:
# #                     break
# #                 label = tm_go_next(page, visited)
# #                 if not label:
# #                     break
# #                 nav_path.append(label)
# #                 tm_settle(page)
# #                 time.sleep(2)

# #         browser.close()

# #     tm_save(rows)
# #     blank = sum(1 for r in rows if not r["summary"])
# #     print(f"\n[TechM] done: {len(rows)} matching jobs -> {TM_OUT} | summaries still empty: {blank}")
# #     if skipped_loc:
# #         print("[TechM] Data Engineer jobs skipped because the location isn't in INDIA_KEYWORDS "
# #               "(add any Indian city you see here):")
# #         for loc in sorted(skipped_loc):
# #             print("   -", loc)


# # # =============================== MERGE ================================
# # def _load_csv(path):
# #     # dtype=str keeps ids exactly as scraped
# #     try:
# #         return pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
# #     except FileNotFoundError:
# #         print(f"[merge] {path} not found, skipping")
# #     except pd.errors.EmptyDataError:
# #         print(f"[merge] {path} is empty, skipping")
# #     return None


# # def merge_all():
# #     parts = []

# #     cap = _load_csv(CG_OUT)
# #     if cap is not None:
# #         # one date column: use the saved posted_date; for CSVs from older versions, rebuild it
# #         for c in ("indexed_at", "update_date", "posted_date"):
# #             if c not in cap.columns:
# #                 cap[c] = ""
# #         cap["posted_date"] = [p or fmt_date(best_date(a, b))
# #                               for p, a, b in zip(cap["posted_date"], cap["indexed_at"], cap["update_date"])]
# #         if EXP_MIN not in cap.columns or EXP_MAX not in cap.columns:    # CSV from an older version
# #             descs = cap["description_stripped"] if "description_stripped" in cap.columns else [""] * len(cap)
# #             pairs = [cg_experience(d) if CG_EXTRACT_EXPERIENCE else ("", "") for d in descs]
# #             cap[EXP_MIN] = [a for a, _ in pairs]
# #             cap[EXP_MAX] = [b for _, b in pairs]
# #         cap = cap.rename(columns={
# #             "id": "job_id",
# #             "description_stripped": "description",
# #             "apply_job_link": "apply_link",
# #         })
# #         cap["company"] = "Capgemini"
# #         parts.append(cap)

# #     tm = _load_csv(TM_OUT)
# #     if tm is not None:
# #         if "first_seen" not in tm.columns:
# #             tm["first_seen"] = ""
# #         tm["posted_date"] = tm["first_seen"]          # Tech Mahindra: date first seen by this script
# #         if EXP_MIN not in tm.columns or EXP_MAX not in tm.columns:      # CSV from an older version
# #             pairs = [parse_experience(e) for e in tm["experience"]] if "experience" in tm.columns else [("", "")] * len(tm)
# #             tm[EXP_MIN] = [a for a, _ in pairs]
# #             tm[EXP_MAX] = [b for _, b in pairs]
# #         tm = tm.rename(columns={"summary": "description"})
# #         tm["company"] = "Tech Mahindra"
# #         parts.append(tm)

# #     if not parts:
# #         print("[merge] nothing to merge")
# #         return

# #     df = pd.concat(parts, ignore_index=True)
# #     for c in ALL_COLUMNS:
# #         if c not in df.columns:
# #             df[c] = ""
# #     df = df[ALL_COLUMNS]

# #     if df.empty:
# #         df.to_csv(ALL_OUT, index=False, encoding="utf-8-sig")
# #         print(f"[merge] no jobs to merge -> empty {ALL_OUT}")
# #         return

# #     for c in ("title", "location", "skills", "description"):
# #         df[c] = df[c].map(clean)
# #     df["location"] = df["location"].map(format_location)

# #     # final filters: role, India (Tech Mahindra only), last N days
# #     is_tm = df["company"] == "Tech Mahindra"
# #     ok_role = df["title"].map(is_role_match)
# #     ok_loc = ~is_tm | df["location"].map(is_india)
# #     ok_date = df["posted_date"].map(lambda v: keep_by_date(parse_date(v)))
# #     df = df[ok_role & ok_loc & ok_date]

# #     # de-duplicate per company (ids from different sites can clash)
# #     has_id = df["job_id"] != ""
# #     dup_by_id = has_id & df.duplicated(["company", "job_id"])
# #     dup_no_id = ~has_id & df.duplicated(["company", "title", "location", EXP_MIN, EXP_MAX, "skills"])
# #     df = df[~(dup_by_id | dup_no_id)].sort_values("posted_date", ascending=False)

# #     df.to_csv(ALL_OUT, index=False, encoding="utf-8-sig")
# #     print(df["company"].value_counts().to_string() if len(df) else "(no matching jobs)")
# #     print(f"[merge] saved {len(df)} jobs -> {ALL_OUT}")


# # # =============================== MAIN =================================
# # def main():
# #     what = sys.argv[1].lower() if len(sys.argv) > 1 else "all"
# #     if what not in ("all", "capgemini", "techm", "merge"):
# #         print(__doc__)
# #         return

# #     if what in ("all", "capgemini"):
# #         try:
# #             scrape_capgemini()
# #         except Exception as e:
# #             print(f"[Capgemini] failed: {e}")

# #     if what in ("all", "techm"):
# #         try:
# #             scrape_techm()
# #         except Exception as e:
# #             print(f"[TechM] failed: {e}")

# #     if what in ("all", "merge"):
# #         merge_all()


# # if __name__ == "__main__":
# #     main()



# """
# job_scraper.py - Capgemini + Tech Mahindra job extraction in ONE file.

# Setup:
#     pip install requests beautifulsoup4 pandas playwright
#     playwright install chromium        (only needed for Tech Mahindra)

# Usage:
#     python job_scraper.py              # Capgemini -> Tech Mahindra -> merged all_jobs.csv + SQLite
#     python job_scraper.py capgemini    # only Capgemini   -> capgemini_jobs.csv
#     python job_scraper.py techm        # only Tech Mahindra -> techmahindra_jobs.csv
#     python job_scraper.py merge        # only merge the two existing CSVs -> all_jobs.csv + SQLite

# Each site keeps its own CSV (so Tech Mahindra's resume logic keeps working);
# the merged file is built at the end and also saved to a SQLite database
# (jobs.db, table 'jobs'). Re-running updates existing rows (no duplicates).

# Formatting: locations are written as "Chennai" (first letter of each word capital);
# experience is split into "Minimum Experience" / "Maximum Experience" (5-13 -> 5 and 13).

# Filters (see the FILTERS block in CONFIG): title contains one of ROLE_KEYWORDS,
# location in India, posted in the last DAYS days.
#   - Capgemini: date comes from the API (indexed_at, falling back to update_date) and is
#     saved as a single posted_date column (indexed_at / update_date are not saved).
#   - Tech Mahindra: the listing shows NO posting date, so the date is "first seen by
#     this script" (first_seen). It only becomes meaningful after repeated runs.
# """
# import os
# import re
# import sqlite3
# import sys
# import time
# from datetime import date

# import pandas as pd
# import requests
# from bs4 import BeautifulSoup

# # =============================== CONFIG ===============================
# CG_OUT = "capgemini_jobs.csv"
# TM_OUT = "techmahindra_jobs.csv"
# ALL_OUT = "all_jobs.csv"

# # --- SQL (SQLite) ---
# SQL_ENABLED = True
# DB_PATH = "jobs.db"          # SQLite file, auto-created
# DB_TABLE = "jobs"

# # --- Capgemini ---
# CG_API_URL = "https://www.capgemini.com/wp-json/macs/v1/jobs"
# CG_HEADERS = {
#     "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
#                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
#     "Accept": "application/json",
# }
# CG_PAGE_SIZE = 11
# CG_COUNTRY = "in-en"
# CG_MAX_PAGES = None          # set e.g. 2 for a quick test
# CG_EXTRACT_EXPERIENCE = True  # Capgemini's API has no experience field: try to read "X-Y years" from the description
# EXP_MIN = "Minimum Experience"
# EXP_MAX = "Maximum Experience"
# CG_COLUMNS = ["id", "title", "location", EXP_MIN, EXP_MAX, "description_stripped",
#               "apply_job_link", "posted_date"]

# # --- Tech Mahindra ---
# TM_START_URLS = [
#     "https://careers.techmahindra.com/",                          # Home Recent Jobs
#     "https://careers.techmahindra.com/CurrentOpportunity.aspx",   # IT full list
# ]
# TM_DETAIL_URL = "https://careers.techmahindra.com/JobDetails.aspx"
# TM_FETCH_DETAILS = True
# TM_MAX_PAGES = 300           # set 1 for a quick test
# TM_RETRIES = 3
# TM_COLUMNS = ["title", EXP_MIN, EXP_MAX, "skills", "location", "apply_link", "summary", "job_id", "first_seen"]
# TM_MODE = {"v": None}        # auto-detects whether APPLY opens a new tab or the same tab
# TM_OLD = {}                  # rows from a previous run (resume)

# # --- FILTERS (applied to both sites) ---
# ROLE_KEYWORDS = ["data engineer",
#     "data analyst",
#     "business analyst",
#     "analyst",
#     "software engineer"]   # keep a job if its title contains any of these (case-insensitive)
# DAYS = 30                          # keep jobs from the last N days
# KEEP_UNKNOWN_DATE = False           # rows whose date can't be read: keep (True) or drop (False)
# # Used for Tech Mahindra (Capgemini is already limited to India by country code "in-en").
# # Add any Indian city you see in the "skipped locations" printout at the end of a run.
# INDIA_KEYWORDS = [
#     "india", "bangalore", "bengaluru", "hyderabad", "pune", "chennai", "mumbai", "navi mumbai",
#     "noida", "gurgaon", "gurugram", "delhi", "kolkata", "ahmedabad", "kochi", "cochin",
#     "coimbatore", "thiruvananthapuram", "trivandrum", "nagpur", "indore", "jaipur",
#     "bhubaneswar", "vijayawada", "visakhapatnam", "vizag", "mysore", "mysuru", "chandigarh",
#     "mohali", "lucknow", "nashik", "vadodara", "madurai", "mangalore", "mangaluru", "bhopal",
#     "patna", "ranchi", "raipur", "hubli", "belgaum", "belagavi", "guwahati", "dehradun",
#     "faridabad", "ghaziabad", "greater noida", "thane", "surat", "rajkot", "udaipur",
#     "tirupati", "nellore", "warangal", "kakinada", "pondicherry", "puducherry", "jamshedpur",
# ]

# # --- Merged output ---
# ALL_COLUMNS = [
#     "company", "job_id", "title", "location", EXP_MIN, EXP_MAX, "skills",
#     "description", "apply_link", "posted_date",
# ]


# # ============================== SHARED ================================
# def clean(s):
#     s = str(s).replace("\xa0", " ").replace("Â", " ")
#     return re.sub(r"\s+", " ", s).strip()


# def format_location(loc):
#     """CHENNAI -> Chennai, 'navi MUMBAI, pune' -> 'Navi Mumbai, Pune'."""
#     if loc is None:
#         return ""
#     return re.sub(r"[A-Za-z]+", lambda m: m.group(0).capitalize(), clean(loc))


# def _num(x):
#     f = float(x)
#     return str(int(f)) if f.is_integer() else str(f)


# def parse_experience(text):
#     """'5-13' -> ('5','13'); '5 to 8 Years' -> ('5','8'); '3+' -> ('3',''); '4' -> ('4','4'); no number -> ('','')."""
#     t = clean(text or "").lower()
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)", t)
#     if m:
#         return _num(m.group(1)), _num(m.group(2))
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(\+)?", t)
#     if not m:
#         return "", ""
#     lo = _num(m.group(1))
#     return lo, ("" if m.group(2) else lo)


# def cg_experience(description):
#     """Capgemini: only trusts an explicit range like '3-5 years' / '3 to 5 yrs' in the description."""
#     t = clean(description or "").lower()
#     m = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", t)
#     return (_num(m.group(1)), _num(m.group(2))) if m else ("", "")


# def is_role_match(title):
#     t = clean(title or "").lower()
#     return any(k in t for k in ROLE_KEYWORDS)


# def is_india(location):
#     loc = clean(location or "").lower()
#     return any(k in loc for k in INDIA_KEYWORDS)


# def parse_date(v):
#     """Return a naive-UTC Timestamp, or None if the value can't be read."""
#     if v is None:
#         return None
#     s = str(v).strip()
#     if not s or s.lower() in ("nan", "none", "nat"):
#         return None
#     try:
#         if re.fullmatch(r"\d{9,13}(\.\d+)?", s):        # epoch seconds or milliseconds
#             n = float(s)
#             if n > 1e11:
#                 n /= 1000.0
#             ts = pd.to_datetime(n, unit="s", utc=True)
#         else:
#             ts = pd.to_datetime(s, utc=True)
#     except Exception:
#         return None
#     if pd.isna(ts):
#         return None
#     return ts.tz_convert(None)


# def best_date(*values):
#     for v in values:
#         d = parse_date(v)
#         if d is not None:
#             return d
#     return None


# def fmt_date(d):
#     return d.strftime("%Y-%m-%d") if d is not None else ""


# def cutoff():
#     return pd.Timestamp.now(tz="UTC").tz_convert(None).normalize() - pd.Timedelta(days=DAYS)


# def keep_by_date(d):
#     if d is None:
#         return KEEP_UNKNOWN_DATE
#     return d >= cutoff()


# # ============================== CAPGEMINI =============================
# def cg_pick(job, words, exclude=()):
#     """Return the first non-empty value whose key contains any of the words."""
#     for k, v in job.items():
#         kl = k.lower()
#         if any(w in kl for w in words) and not any(x in kl for x in exclude) and v:
#             return v
#     return None


# def cg_parse_job(job):
#     desc = job.get("description_stripped") or ""
#     if not desc and job.get("description"):
#         desc = BeautifulSoup(job["description"], "html.parser").get_text("\n")

#     loc = job.get("location") or cg_pick(job, ("location", "city"), exclude=("country",))
#     if isinstance(loc, list):
#         loc = ", ".join(str(x) for x in loc)
#     lo, hi = cg_experience(desc) if CG_EXTRACT_EXPERIENCE else ("", "")

#     return {
#         "id": job.get("id"),
#         "title": job.get("title"),
#         "location": format_location(loc),
#         EXP_MIN: lo,
#         EXP_MAX: hi,
#         "description_stripped": desc,
#         "indexed_at": job.get("indexed_at"),
#         "update_date": cg_pick(job, ("updated", "update", "modified")),
#         "apply_job_link": cg_pick(job, ("apply",), exclude=("count",)) or cg_pick(job, ("url", "link")),
#     }


# def cg_fetch_page(page, retries=3):
#     for attempt in range(1, retries + 1):
#         r = None
#         try:
#             r = requests.get(
#                 CG_API_URL,
#                 params={"country_code": CG_COUNTRY, "size": CG_PAGE_SIZE, "page": page},
#                 headers=CG_HEADERS, timeout=30,
#             )
#             if r.status_code == 200:
#                 return r.json()
#             print(f"[Capgemini] page {page}: status {r.status_code}, retry {attempt}")
#         except ValueError:
#             print(f"[Capgemini] page {page}: not JSON -> {r.text[:150]!r}, retry {attempt}")
#         except requests.RequestException as e:
#             print(f"[Capgemini] page {page}: {e}, retry {attempt}")
#         time.sleep(3 * attempt)
#     return None


# def scrape_capgemini(max_pages=CG_MAX_PAGES):
#     rows, page, total, scanned = [], 1, None, 0
#     while True:
#         payload = cg_fetch_page(page)
#         if payload is None:
#             print(f"[Capgemini] page {page} failed. Saving what we have so far.")
#             break

#         if total is None:
#             total = payload.get("count")
#             print("[Capgemini] total jobs on site:", total)

#         jobs = payload.get("data") or []
#         if not jobs:
#             break

#         if page == 1:
#             print("[Capgemini] job keys:", list(jobs[0].keys()))
#             for j in jobs[:3]:
#                 print("[Capgemini] sample dates (indexed_at | update):",
#                       j.get("indexed_at"), "|", cg_pick(j, ("updated", "update", "modified")))

#         scanned += len(jobs)
#         for j in jobs:
#             r = cg_parse_job(j)
#             if not is_role_match(r["title"]):
#                 continue
#             d = best_date(r["indexed_at"], r["update_date"])
#             if not keep_by_date(d):
#                 continue
#             r["posted_date"] = fmt_date(d)
#             rows.append(r)
#         print(f"[Capgemini] page {page}: scanned {scanned}, matching so far {len(rows)}")

#         if (total and scanned >= total) or (max_pages and page >= max_pages):
#             break
#         page += 1
#         time.sleep(1.5)

#     df = pd.DataFrame(rows, columns=CG_COLUMNS).drop_duplicates(subset="id")
#     df.to_csv(CG_OUT, index=False, encoding="utf-8-sig")
#     print(f"[Capgemini] saved {len(df)} matching jobs -> {CG_OUT}")
#     return df


# # ============================ TECH MAHINDRA ===========================
# TM_JS_CARDS = r"""
# () => {
#   const ok = el => { const t = el.innerText || ''; return /Skill/i.test(t) && /Experience/i.test(t) && /Location/i.test(t); };
#   const sel = 'td, div, li, article';
#   const all = [...document.querySelectorAll(sel)].filter(ok);
#   const cards = all.filter(el => ![...el.querySelectorAll(sel)].some(ok));
#   return cards.map(el => {
#     const code = el.querySelector('input[id$="HdnJobCode"]');
#     return { text: el.innerText || '', code: code ? code.value : '' };
#   });
# }
# """
# TM_JS_NUMS = r"""
# () => [...document.querySelectorAll('a')].map(a => (a.innerText || '').trim())
#         .filter(t => /^\d+$/.test(t)).map(Number)
# """


# def tm_settle(pg, t=8000):
#     try:
#         pg.wait_for_load_state("networkidle", timeout=t)
#     except Exception:
#         pass


# def tm_load_old():
#     try:
#         df = pd.read_csv(TM_OUT, dtype=str).fillna("")
#     except Exception:
#         return {}
#     if "first_seen" not in df.columns:
#         df["first_seen"] = ""
#     if EXP_MIN not in df.columns or EXP_MAX not in df.columns:      # CSV from an older version
#         pairs = [parse_experience(e) for e in df["experience"]] if "experience" in df.columns else [("", "")] * len(df)
#         df[EXP_MIN] = [a for a, _ in pairs]
#         df[EXP_MAX] = [b for _, b in pairs]
#     df["location"] = df["location"].map(format_location)
#     # rows saved by an older version of the script have no first_seen: use the file's save date
#     file_day = date.fromtimestamp(os.path.getmtime(TM_OUT)).isoformat()
#     df.loc[df["first_seen"] == "", "first_seen"] = file_day
#     return {r["job_id"]: r for r in df.to_dict("records") if r.get("job_id")}


# def tm_save(rows):
#     ids = {r["job_id"] for r in rows if r["job_id"]}
#     # keeps relevant old rows not reached yet (also remembers their first_seen date)
#     extra = [o for j, o in TM_OLD.items()
#              if j not in ids and is_role_match(o.get("title", "")) and is_india(o.get("location", ""))]
#     pd.DataFrame(rows + extra, columns=TM_COLUMNS).to_csv(TM_OUT, index=False, encoding="utf-8-sig")


# def tm_parse_card(c):
#     lines = [l.strip() for l in c["text"].split("\n") if l.strip()]
#     lines = [l for l in lines if l.upper() not in ("APPLY/SHORTLIST", "APPLY", "SHORTLIST")]
#     if lines and lines[0].upper() in ("IT", "BPS"):
#         lines = lines[1:]
#     t = " ".join(lines)
#     skills = re.search(r"Skill(?:s| Set)\s*:\s*(.*?)\s*Experience", t, re.I)
#     exp = re.search(r"Experience\s*:\s*(.*?)\s*Location", t, re.I)
#     loc = re.search(r"Location\s*:\s*(.*)$", t, re.I)
#     lo, hi = parse_experience(exp.group(1) if exp else "")
#     return {
#         "title": clean(lines[0]) if lines else "",
#         EXP_MIN: lo,
#         EXP_MAX: hi,
#         "skills": clean(skills.group(1)) if skills else "",
#         "location": format_location(loc.group(1)) if loc else "",
#         "apply_link": TM_DETAIL_URL,
#         "summary": "",
#         "job_id": c["code"].strip(),
#         "first_seen": date.today().isoformat(),
#     }


# def tm_go_next(page, visited):
#     nums = sorted(n for n in set(page.evaluate(TM_JS_NUMS)) if n not in visited)
#     if nums:
#         visited.add(nums[0])
#         label = str(nums[0])
#         page.get_by_role("link", name=label, exact=True).first.click()
#         return label
#     for label in (">>", "Next", ">"):
#         l = page.get_by_role("link", name=label, exact=True)
#         if l.count():
#             l.first.click()
#             return label
#     return None


# def tm_replay(page, url, nav_path):
#     """Go back to the listing and click through to the same page number."""
#     page.goto(url, wait_until="domcontentloaded")
#     tm_settle(page)
#     time.sleep(2)
#     for label in nav_path:
#         page.get_by_role("link", name=label, exact=True).first.click()
#         tm_settle(page)
#         time.sleep(1.5)


# def tm_apply_button(page, code):
#     inp = page.locator(f'input[id$="HdnJobCode"][value="{code}"]')
#     card = page.locator("div", has=inp).filter(has_text=re.compile("apply", re.I)).last
#     return card.locator("a:has-text('APPLY'), button:has-text('APPLY'), input[value*='APPLY' i]").first


# def tm_parse_detail(dp):
#     body = clean(dp.inner_text("body"))
#     m = re.search(r"Job Summary\s*(.*)", body)
#     summary = m.group(1) if m else ""
#     summary = re.split(r"\s(?:Why TechM|Terms of Use|© ?20)", summary)[0]
#     return {"summary": summary[:6000]}


# def tm_fetch_detail(ctx, page, code, url, nav_path):
#     btn = tm_apply_button(page, code)
#     if btn.count() == 0:
#         return None

#     dp = page
#     if TM_MODE["v"] in (None, "tab"):
#         try:
#             with ctx.expect_page(timeout=5000 if TM_MODE["v"] is None else 20000) as pi:
#                 btn.click()
#             dp = pi.value
#             TM_MODE["v"] = "tab"
#         except Exception:
#             if TM_MODE["v"] == "tab":
#                 return None
#             TM_MODE["v"] = "same"
#             dp = page
#     else:
#         btn.click()

#     try:
#         dp.wait_for_load_state("domcontentloaded")
#     except Exception:
#         pass
#     tm_settle(dp, 10000)
#     try:
#         dp.wait_for_selector("text=Job Summary", timeout=25000)
#     except Exception:
#         pass
#     time.sleep(1)
#     info = tm_parse_detail(dp)

#     if dp is page:
#         try:
#             page.go_back(wait_until="domcontentloaded", timeout=30000)
#             tm_settle(page)
#         except Exception:
#             pass
#         time.sleep(1)
#         ok = page.locator(f'input[id$="HdnJobCode"][value="{code}"]').count() > 0
#         if not ok or "JobDetails" in page.url:
#             tm_replay(page, url, nav_path)
#     else:
#         dp.close()
#     return info


# def tm_fetch_with_retry(ctx, page, code, url, nav_path):
#     info = None
#     for attempt in range(1, TM_RETRIES + 1):
#         try:
#             info = tm_fetch_detail(ctx, page, code, url, nav_path)
#         except Exception as e:
#             print(f"    attempt {attempt} error: {str(e)[:80]}")
#             info = None
#             try:
#                 tm_replay(page, url, nav_path)
#             except Exception:
#                 pass
#         if info and info["summary"]:
#             return info
#         print(f"    attempt {attempt}: summary empty, retrying...")
#         if "JobDetails" in page.url or page.locator(f'input[id$="HdnJobCode"][value="{code}"]').count() == 0:
#             try:
#                 tm_replay(page, url, nav_path)
#             except Exception:
#                 pass
#         time.sleep(2)
#     return info


# def scrape_techm():
#     from playwright.sync_api import sync_playwright   # imported here so Capgemini runs without it

#     TM_OLD.clear()
#     TM_OLD.update(tm_load_old())
#     TM_MODE["v"] = None
#     print(f"[TechM] previously saved jobs: {len(TM_OLD)} (those with a summary are skipped)")
#     rows, seen, skipped_loc = [], set(), set()

#     with sync_playwright() as p:
#         browser = p.chromium.launch(headless=False)
#         ctx = browser.new_context(viewport={"width": 1400, "height": 900})
#         ctx.set_default_timeout(90000)
#         page = ctx.new_page()

#         for url in TM_START_URLS:
#             print("\n== Scraping:", url)
#             page.goto(url, wait_until="domcontentloaded")
#             tm_settle(page, 15000)
#             time.sleep(3)
#             for txt in ("Accept", "Accept All", "I Agree"):
#                 try:
#                     b = page.get_by_role("button", name=txt)
#                     if b.count():
#                         b.first.click()
#                         time.sleep(1)
#                         break
#                 except Exception:
#                     pass

#             visited, nav_path, stale = {1}, [], 0
#             for i in range(TM_MAX_PAGES):
#                 cards = page.evaluate(TM_JS_CARDS)
#                 new_rows, todo, fresh = [], [], 0
#                 for c in cards:
#                     row = tm_parse_card(c)
#                     key = row["job_id"] or (row["title"], row["skills"], row[EXP_MIN], row[EXP_MAX], row["location"])
#                     if not row["title"] or key in seen:
#                         continue
#                     seen.add(key)
#                     fresh += 1
#                     if not is_role_match(row["title"]):
#                         continue
#                     if not is_india(row["location"]):
#                         skipped_loc.add(row["location"])
#                         continue
#                     old = TM_OLD.get(row["job_id"])
#                     if old:
#                         row["first_seen"] = old.get("first_seen") or row["first_seen"]
#                     if old and old.get("summary"):
#                         row["summary"] = old["summary"]
#                     else:
#                         todo.append(row)
#                     rows.append(row)
#                     new_rows.append(row)
#                 print(f"[TechM] page step {i+1}: {len(cards)} cards, {fresh} unseen, "
#                       f"{len(new_rows)} matching, {len(todo)} need summary, total {len(rows)}")
#                 tm_save(rows)

#                 if TM_FETCH_DETAILS:
#                     for r in todo:
#                         if not r["job_id"]:
#                             continue
#                         info = tm_fetch_with_retry(ctx, page, r["job_id"], url, nav_path)
#                         if info:
#                             r.update(info)
#                         print(f"  {r['title']} | summary {len(r['summary'])} chars")
#                         tm_save(rows)

#                 if not cards:
#                     break
#                 stale = stale + 1 if not fresh else 0
#                 if stale >= 2:
#                     break
#                 label = tm_go_next(page, visited)
#                 if not label:
#                     break
#                 nav_path.append(label)
#                 tm_settle(page)
#                 time.sleep(2)

#         browser.close()

#     tm_save(rows)
#     blank = sum(1 for r in rows if not r["summary"])
#     print(f"\n[TechM] done: {len(rows)} matching jobs -> {TM_OUT} | summaries still empty: {blank}")
#     if skipped_loc:
#         print("[TechM] Data Engineer jobs skipped because the location isn't in INDIA_KEYWORDS "
#               "(add any Indian city you see here):")
#         for loc in sorted(skipped_loc):
#             print("   -", loc)


# # ================================ SQL =================================
# def save_to_sql(df):
#     """Save merged jobs to SQLite. (company, job_id) is unique, so re-runs update rows instead of duplicating."""
#     if df is None or df.empty:
#         print("[sql] no rows to save")
#         return

#     con = sqlite3.connect(DB_PATH)
#     try:
#         con.execute(f"""
#             CREATE TABLE IF NOT EXISTS {DB_TABLE} (
#                 id               INTEGER PRIMARY KEY AUTOINCREMENT,
#                 company          TEXT NOT NULL,
#                 job_id           TEXT,
#                 title            TEXT,
#                 location         TEXT,
#                 min_experience   TEXT,
#                 max_experience   TEXT,
#                 skills           TEXT,
#                 description      TEXT,
#                 apply_link       TEXT,
#                 posted_date      TEXT,
#                 scraped_at       TEXT DEFAULT CURRENT_TIMESTAMP,
#                 UNIQUE (company, job_id)
#             )
#         """)

#         sql = f"""
#             INSERT INTO {DB_TABLE}
#                 (company, job_id, title, location, min_experience, max_experience,
#                  skills, description, apply_link, posted_date)
#             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
#             ON CONFLICT (company, job_id) DO UPDATE SET
#                 title          = excluded.title,
#                 location       = excluded.location,
#                 min_experience = excluded.min_experience,
#                 max_experience = excluded.max_experience,
#                 skills         = excluded.skills,
#                 description    = excluded.description,
#                 apply_link     = excluded.apply_link,
#                 posted_date    = excluded.posted_date
#         """
#         data = [
#             (r["company"], r["job_id"] or None, r["title"], r["location"], r[EXP_MIN], r[EXP_MAX],
#              r["skills"], r["description"], r["apply_link"], r["posted_date"])
#             for r in df.to_dict("records")
#         ]
#         con.executemany(sql, data)
#         con.commit()
#         total = con.execute(f"SELECT COUNT(*) FROM {DB_TABLE}").fetchone()[0]
#         print(f"[sql] upserted {len(data)} rows -> {DB_PATH} (table '{DB_TABLE}' now has {total} rows)")
#     finally:
#         con.close()


# # =============================== MERGE ================================
# def _load_csv(path):
#     # dtype=str keeps ids exactly as scraped
#     try:
#         return pd.read_csv(path, dtype=str, encoding="utf-8-sig").fillna("")
#     except FileNotFoundError:
#         print(f"[merge] {path} not found, skipping")
#     except pd.errors.EmptyDataError:
#         print(f"[merge] {path} is empty, skipping")
#     return None


# def merge_all():
#     parts = []

#     cap = _load_csv(CG_OUT)
#     if cap is not None:
#         # one date column: use the saved posted_date; for CSVs from older versions, rebuild it
#         for c in ("indexed_at", "update_date", "posted_date"):
#             if c not in cap.columns:
#                 cap[c] = ""
#         cap["posted_date"] = [p or fmt_date(best_date(a, b))
#                               for p, a, b in zip(cap["posted_date"], cap["indexed_at"], cap["update_date"])]
#         if EXP_MIN not in cap.columns or EXP_MAX not in cap.columns:    # CSV from an older version
#             descs = cap["description_stripped"] if "description_stripped" in cap.columns else [""] * len(cap)
#             pairs = [cg_experience(d) if CG_EXTRACT_EXPERIENCE else ("", "") for d in descs]
#             cap[EXP_MIN] = [a for a, _ in pairs]
#             cap[EXP_MAX] = [b for _, b in pairs]
#         cap = cap.rename(columns={
#             "id": "job_id",
#             "description_stripped": "description",
#             "apply_job_link": "apply_link",
#         })
#         cap["company"] = "Capgemini"
#         parts.append(cap)

#     tm = _load_csv(TM_OUT)
#     if tm is not None:
#         if "first_seen" not in tm.columns:
#             tm["first_seen"] = ""
#         tm["posted_date"] = tm["first_seen"]          # Tech Mahindra: date first seen by this script
#         if EXP_MIN not in tm.columns or EXP_MAX not in tm.columns:      # CSV from an older version
#             pairs = [parse_experience(e) for e in tm["experience"]] if "experience" in tm.columns else [("", "")] * len(tm)
#             tm[EXP_MIN] = [a for a, _ in pairs]
#             tm[EXP_MAX] = [b for _, b in pairs]
#         tm = tm.rename(columns={"summary": "description"})
#         tm["company"] = "Tech Mahindra"
#         parts.append(tm)

#     if not parts:
#         print("[merge] nothing to merge")
#         return

#     df = pd.concat(parts, ignore_index=True)
#     for c in ALL_COLUMNS:
#         if c not in df.columns:
#             df[c] = ""
#     df = df[ALL_COLUMNS]

#     if df.empty:
#         df.to_csv(ALL_OUT, index=False, encoding="utf-8-sig")
#         print(f"[merge] no jobs to merge -> empty {ALL_OUT}")
#         return

#     for c in ("title", "location", "skills", "description"):
#         df[c] = df[c].map(clean)
#     df["location"] = df["location"].map(format_location)

#     # final filters: role, India (Tech Mahindra only), last N days
#     is_tm = df["company"] == "Tech Mahindra"
#     ok_role = df["title"].map(is_role_match)
#     ok_loc = ~is_tm | df["location"].map(is_india)
#     ok_date = df["posted_date"].map(lambda v: keep_by_date(parse_date(v)))
#     df = df[ok_role & ok_loc & ok_date]

#     # de-duplicate per company (ids from different sites can clash)
#     has_id = df["job_id"] != ""
#     dup_by_id = has_id & df.duplicated(["company", "job_id"])
#     dup_no_id = ~has_id & df.duplicated(["company", "title", "location", EXP_MIN, EXP_MAX, "skills"])
#     df = df[~(dup_by_id | dup_no_id)].sort_values("posted_date", ascending=False)

#     df.to_csv(ALL_OUT, index=False, encoding="utf-8-sig")
#     print(df["company"].value_counts().to_string() if len(df) else "(no matching jobs)")
#     print(f"[merge] saved {len(df)} jobs -> {ALL_OUT}")

#     if SQL_ENABLED:
#         save_to_sql(df)


# # =============================== MAIN =================================
# def main():
#     what = sys.argv[1].lower() if len(sys.argv) > 1 else "all"
#     if what not in ("all", "capgemini", "techm", "merge"):
#         print(__doc__)
#         return

#     if what in ("all", "capgemini"):
#         try:
#             scrape_capgemini()
#         except Exception as e:
#             print(f"[Capgemini] failed: {e}")

#     if what in ("all", "techm"):
#         try:
#             scrape_techm()
#         except Exception as e:
#             print(f"[TechM] failed: {e}")

#     if what in ("all", "merge"):
#         merge_all()


# if __name__ == "__main__":
#     main()




