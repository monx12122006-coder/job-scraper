import re
import time
import requests
import pandas as pd
from bs4 import BeautifulSoup

API_URL = "https://www.capgemini.com/wp-json/macs/v1/jobs"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "application/json",
}
PAGE_SIZE = 11
COUNTRY = "in-en"
OUTPUT_FILE = "capgemini_jobs.csv"


def pick(job, words, exclude=()):
    """Key name la intha words irukkura first non-empty value-a edukkum."""
    for k, v in job.items():
        kl = k.lower()
        if any(w in kl for w in words) and not any(x in kl for x in exclude) and v:
            return v
    return None


def parse_job(job):
    desc = job.get("description_stripped") or ""
    if not desc and job.get("description"):
        desc = BeautifulSoup(job["description"], "html.parser").get_text("\n")

    loc = job.get("location") or pick(job, ("location", "city"), exclude=("country",))
    if isinstance(loc, list):
        loc = ", ".join(str(x) for x in loc)

    return {
        "id": job.get("id"),
        "title": job.get("title"),
        "location": loc,
        "description_stripped": desc,
        "indexed_at": job.get("indexed_at"),
        "update_date": pick(job, ("updated", "update", "modified")),
        "apply_job_link": pick(job, ("apply",), exclude=("count",)) or pick(job, ("url", "link")),
    }


def fetch_page(page, retries=3):
    for attempt in range(1, retries + 1):
        r = None
        try:
            r = requests.get(
                API_URL,
                params={"country_code": COUNTRY, "size": PAGE_SIZE, "page": page},
                headers=HEADERS, timeout=30,
            )
            if r.status_code == 200:
                return r.json()
            print(f"Page {page}: status {r.status_code}, retry {attempt}")
        except ValueError:
            print(f"Page {page}: JSON illa -> {r.text[:150]!r}, retry {attempt}")
        except requests.RequestException as e:
            print(f"Page {page}: {e}, retry {attempt}")
        time.sleep(3 * attempt)
    return None


def scrape(max_pages=None):
    rows, page, total = [], 1, None
    while True:
        payload = fetch_page(page)
        if payload is None:
            print(f"Page {page} fail aachu. Ivlo varaikum irukkura data save pannren.")
            break

        if total is None:
            total = payload.get("count")
            print("Total jobs:", total)

        jobs = payload.get("data") or []
        if not jobs:
            break

        if page == 1:
            print("JOB KEYS:", list(jobs[0].keys()))

        rows.extend(parse_job(j) for j in jobs)
        print(f"Page {page}: {len(jobs)} jobs (total {len(rows)})")

        if (total and len(rows) >= total) or (max_pages and page >= max_pages):
            break
        page += 1
        time.sleep(1.5)
    return rows


if __name__ == "__main__":
    data = scrape()  # test-ku: scrape(max_pages=2)
    df = pd.DataFrame(data).drop_duplicates(subset="id")
    df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
    print(f"Saved {len(df)} jobs -> {OUTPUT_FILE}")