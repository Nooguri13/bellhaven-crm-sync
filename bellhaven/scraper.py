"""Scrape every Bellhaven community, including ones missing from the directory."""
import re
import requests
from bs4 import BeautifulSoup
from . import config


class ScrapeError(RuntimeError):
    pass


def _get(session, url):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def parse_detail(soup, url):
    fields = {dt.get_text(strip=True): dt.find_next_sibling("dd") for dt in soup.select("dl.detail dt")}
    try:
        lines = list(fields["Address"].stripped_strings)
        m = re.match(r"(.+),\s*([A-Z]{2})\s+(\d{5})", lines[-1])
        text = lambda k: fields[k].get_text(" ", strip=True) if k in fields else ""
        return {
            "slug": url.rstrip("/").rsplit("/", 1)[-1], "url": url,
            "name": soup.h1.get_text(" ", strip=True),
            "street": " ".join(lines[:-1]), "city": m[1], "state": m[2], "zip": m[3],
            "care": [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")],
            "administrator": text("Administrator"), "phone": text("Phone"),
        }
    except (KeyError, AttributeError, TypeError, IndexError) as e:
        raise ScrapeError(f"Page layout not understood: {url}") from e


def scrape(session=None):
    s = session or requests.Session()
    base, listed, stated = config.BASE_URL, [], None
    url, seen_pages = f"{base}/communities", set()
    while url and url not in seen_pages:
        seen_pages.add(url)
        soup = _get(s, url)
        m = re.search(r"(\d+) communities listed", soup.get_text(" "))
        stated = int(m[1]) if m else stated
        listed += [a["href"] for a in soup.select(".card h3 a")]
        nxt = next((a for a in soup.select(".pager a") if "Next" in a.get_text()), None)
        url = requests.compat.urljoin(url, nxt["href"]) if nxt else None
    listed = list(dict.fromkeys(listed))
    # Fail closed: a partial scrape would make healthy accounts look like orphans.
    if not listed or stated is None or len(listed) != stated:
        raise ScrapeError(f"Directory says {stated} communities but {len(listed)} were scraped; aborting")

    # Communities announced elsewhere (e.g. the homepage) but not yet in the directory.
    extra = {}
    for page in ("/", "/about"):
        for a in _get(s, base + page).select('a[href^="/communities/"]'):
            if a["href"] not in listed:
                extra.setdefault(a["href"], page)
    out = []
    for path in listed + list(extra):
        loc = parse_detail(_get(s, base + path), base + path)
        loc["found_on"] = f"linked from {extra[path]} only, not in directory" if path in extra else "directory"
        out.append(loc)
    return out
