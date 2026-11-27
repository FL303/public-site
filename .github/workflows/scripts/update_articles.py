#!/usr/bin/env python3
"""Add new platformengineering.org and weaveintelligence.io blog posts to
content/community/articles.md (internaldeveloperplatforms.org).

Usage: update_articles.py <path/to/articles.md> [--days N]

- Finds posts published in the last N days (default 7) on both blogs.
- Skips any post whose URL is already anywhere in articles.md.
- Writes lines in the house format, newest first, at the top of the
  current year's section:
  - [Title](URL) *Name, Role @ Company & Name, Role @ Company*
- Prints the added lines (and warnings) to stdout; exit code 0 either way.
"""
import argparse
import datetime as dt
import email.utils
import html
import json
import re
import os
import sys
import time
import urllib.request

PE_RSS = "https://platformengineering.org/blog/rss.xml"
WEAVE_SITEMAP = "https://weaveintelligence.io/sitemap.xml"
UA = {"User-Agent": "Mozilla/5.0 (articles-updater; +https://internaldeveloperplatform.org)"}

warnings = []

# Optional name -> job title overrides (wins over what the blog shows).
# Use for bylines that can't be split into "Role @ Company" automatically.
OVERRIDES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "author_titles.json")
OVERRIDES = json.load(open(OVERRIDES_FILE, encoding="utf-8")) if os.path.exists(OVERRIDES_FILE) else {}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def norm_url(u):
    return u.split("?")[0].split("#")[0].rstrip("/").lower()


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def fmt_title(job, name=""):
    """'CEO, Weave Intelligence' -> 'CEO @ Weave Intelligence'."""
    if name in OVERRIDES:
        return OVERRIDES[name]
    job = clean(job)
    if " @ " in job:
        return job
    if job.count(", ") > 1:
        warnings.append(f"ambiguous job title for {name}: '{job}' - add it to author_titles.json")
    if ", " in job:
        role, company = job.rsplit(", ", 1)
        return f"{role} @ {company}"
    return job


def json_ld(page):
    out = []
    for blk in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S):
        try:
            data = json.loads(blk)
        except Exception:
            continue
        for d in data if isinstance(data, list) else [data]:
            if isinstance(d, dict):
                out.append(d)
    return out


# ---------- platformengineering.org ----------

def pe_posts(since):
    rss = get(PE_RSS)
    for item in re.findall(r"<item>(.*?)</item>", rss, re.S):
        link = re.search(r"<link>(.*?)</link>", item).group(1).strip()
        title = clean(re.sub(r"<!\[CDATA\[|\]\]>", "", re.search(r"<title>(.*?)</title>", item, re.S).group(1)))
        date = email.utils.parsedate_to_datetime(re.search(r"<pubDate>(.*?)</pubDate>", item).group(1))
        if date >= since:
            yield {"url": link, "title": title, "date": date, "site": "pe"}


def pe_authors(page):
    head = page[: page.find("Published on")] if "Published on" in page else page[:400000]
    authors = []
    for m in re.finditer(r'class="blog9_author-wrapper([^"]*)"(.*?)(?=class="blog9_author-wrapper|$)', head, re.S):
        if "w-condition-invisible" in m.group(1):
            continue
        parts = [clean(x) for x in re.sub(r"<[^>]+>", "\n", m.group(2)).split("\n")]
        parts = [p for p in parts if p and p not in (">", "•") and not p.startswith("<")]
        if len(parts) >= 2:
            authors.append((parts[0], fmt_title(parts[1], parts[0])))
        elif parts:
            authors.append((parts[0], ""))
    return authors


# ---------- weaveintelligence.io ----------

def weave_posts(since):
    sm = get(WEAVE_SITEMAP)
    urls = sorted(set(re.findall(r"<loc>(https://weaveintelligence\.io/blog/[^<]+)</loc>", sm)))
    for u in urls:
        post = None
        for attempt in range(3):  # the site sometimes serves a page without its data; retry
            try:
                page = get(u)
                post = next((d for d in json_ld(page) if d.get("@type") == "BlogPosting"), None)
            except Exception as e:
                page = ""
                if attempt == 2:
                    warnings.append(f"could not fetch {u}: {e}")
            if post:
                break
            time.sleep(3)
        if not post or not post.get("datePublished"):
            warnings.append(f"no BlogPosting data on {u}")
            continue
        date = dt.datetime.fromisoformat(post["datePublished"].replace("Z", "+00:00"))
        if date < since:
            continue
        auth = post.get("author") or []
        auth = auth if isinstance(auth, list) else [auth]
        authors = [(clean(a.get("name", "")), fmt_title(a.get("jobTitle", ""), clean(a.get("name", "")))) for a in auth if isinstance(a, dict)]
        yield {"url": u, "title": clean(post.get("headline", "")), "date": date, "site": "weave",
               "authors": authors}


def dedupe(md):
    """Drop repeated links within the same year section (keeps the first one)."""
    out, seen, removed = [], set(), []
    for line in md.splitlines(keepends=True):
        if line.startswith("## "):
            seen = set()
        m = re.match(r"- \[.*?\]\((https?://[^)\s]+)\)", line)
        if m:
            key = norm_url(m.group(1))
            if key in seen:
                removed.append(line.strip())
                continue
            seen.add(key)
        out.append(line)
    for r in removed:
        warnings.append(f"removed duplicate: {r}")
    return "".join(out)


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("articles_md")
    ap.add_argument("--days", type=int, default=7)
    args = ap.parse_args()

    original = open(args.articles_md, encoding="utf-8").read()
    md = dedupe(original)
    existing = {norm_url(u) for u in re.findall(r"\]\((https?://[^)\s]+)\)", md)}
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)

    posts = []
    for p in list(pe_posts(since)) + list(weave_posts(since)):
        if norm_url(p["url"]) in existing or norm_url(p["url"]) in {norm_url(x["url"]) for x in posts}:
            continue
        if p["site"] == "pe":
            try:
                p["authors"] = pe_authors(get(p["url"]))
            except Exception as e:
                warnings.append(f"could not fetch {p['url']}: {e}")
                p["authors"] = []
        if not p["authors"] or any(not t for _, t in p["authors"]):
            warnings.append(f"missing author or job title, please check: {p['url']}")
        posts.append(p)

    posts.sort(key=lambda p: p["date"], reverse=True)
    lines = []
    for p in posts:
        byline = " & ".join(f"{n}, {t}" if t else n for n, t in p["authors"])
        lines.append(f"- [{p['title']}]({p['url']}) *{byline}*")

    if lines:
        year = str(dt.date.today().year)
        heading = f"## {year}\n"
        if heading in md:
            md = md.replace(heading, heading + "\n".join(lines) + "\n", 1)
        else:  # new year: put a new section above the first year heading
            m = re.search(r"^## \d{4}\s*$", md, re.M)
            block = heading + "\n".join(lines) + "\n\n"
            md = md[: m.start()] + block + md[m.start():] if m else md + "\n" + block
    if md != original:
        open(args.articles_md, "w", encoding="utf-8").write(md)

    print("\n".join(lines) if lines else "No new posts.")
    for w in warnings:
        print(f"WARNING: {w}", file=sys.stderr)


if __name__ == "__main__":
    main()
