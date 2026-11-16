"""Reading SPK's bulletin, and deciding which fund a paragraph is about.

The whole difficulty is that the source is a PDF of a legal bulletin laid out in
multi-column tables. Extracted text arrives with fund names broken across lines
and columns interleaved — a real line from bulletin 2026/49 reads

    "Portföy Yönetimi AŞ Yedinci Girişim  Sermayesi"

with the manager's brand name stranded on the line above and the fund type on
the line below. So nothing here matches line by line. Text is normalised into a
single whitespace-collapsed string per item first, and every comparison happens
against that.

Matching is deliberately asymmetric:

* A **fund** match requires the fund's own title to appear, which is a long and
  distinctive string. False positives are unlikely and false negatives are
  expected — a title mangled badly enough by the extractor is simply missed.
* A **manager** match requires the brand token before the word PORTFÖY, which is
  short. "AK" alone would match half the bulletin, so the token is required to
  sit immediately before PORTFÖY, the way the manager's own name is written.

A missed match costs the operator one item on a page. An invented one attaches a
regulatory decision to a fund it has nothing to do with, so the rules lean
towards missing.
"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass
from datetime import date

import httpx

from platform_observability import get_logger

logger = get_logger(__name__)

SPK_BASE = "https://spk.gov.tr"
BULLETIN_INDEX = "{base}/spk-bultenleri/{year}-yili-spk-bultenleri"

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; cryptoplatform-research/0.1)"}

#: Bulletin PDFs live under a content-hash path, so the link has to be read from
#: the index rather than constructed.
_BULLETIN_LINK = re.compile(r'href="(https://spk\.gov\.tr/data/[^"]+/(\d{4})-(\d+)\.pdf)"', re.I)

#: The bulletin's own numbering. Sections are lettered ("A. DUYURU VE İLKE
#: KARARLARI"), items inside them numbered. Splitting on the numbering keeps a
#: decision together with its own text instead of chopping at page breaks.
#: A heading is a single letter, a dot, then an all-caps phrase. Three
#: characters is enough of a phrase: real bulletins carry "B. DİĞER" alongside
#: "A. DUYURU VE İLKE KARARLARI", and a longer minimum silently folded every
#: item under a short heading into the previous section.
_SECTION = re.compile(r"^([A-ZÇĞİÖŞÜ])\.\s+([A-ZÇĞİÖŞÜ\s,]{3,})$")
_ITEM = re.compile(r"^(\d{1,2})\.\s+(.+)$")

#: A manager is written "<brand> PORTFÖY YÖNETİMİ A.Ş." or "... PORTFÖY A.Ş.".
_MANAGER_BRAND = re.compile(r"^(.+?)\s+PORTF[OÖ]Y\b")

#: Below this an item is a heading fragment rather than a decision.
_MIN_ITEM_CHARS = 60

#: The bulletin prints its own number and date together in the header, e.g.
#: "2026/54  28/08/2026". Without reading it every decision would carry the
#: ingest timestamp, which sorts a bulletin from March above one from last week
#: and tells the reader a decision was published today when it was not.
_BULLETIN_DATE = re.compile(r"(\d{4})\s*/\s*(\d{1,3})\s+(\d{2})/(\d{2})/(\d{4})")


def bulletin_date(text: str, *, year: int, number: int) -> date | None:
    """The date this bulletin was published, read from its own header."""
    for raw_year, raw_number, day, month, stamp_year in _BULLETIN_DATE.findall(text):
        if int(raw_year) == year and int(raw_number) == number:
            try:
                return date(int(stamp_year), int(month), int(day))
            except ValueError:
                return None
    return None


#: Fund-industry vocabulary, for news that concerns the sector without naming a
#: manager. Of 75 items across the three Turkish economy feeds on 2026-08-31,
#: exactly one mentioned "portföy" and it named no company — so requiring a
#: manager empties this source entirely, while the item in question (an SPK rule
#: on fund concentration) is squarely relevant to a fund investor. Terms are
#: narrow on purpose: "fon" alone also means a government fund, a capital
#: increase fund and a background image.
_SECTOR_TERMS = re.compile(r"YATIRIM FON|PORTFOY YONET|SEMSIYE FON|KATILMA PAY|TEFAS|FON SEPET|EMEKLILIK FON")


def is_sector_news(text: str) -> bool:
    """Whether an item is about the fund industry, without naming a manager."""
    return _SECTOR_TERMS.search(normalise(text)) is not None


@dataclass(frozen=True)
class BulletinRef:
    """One weekly bulletin, as listed on the index page."""

    year: int
    number: int
    url: str


@dataclass(frozen=True)
class BulletinItem:
    """One numbered decision inside a bulletin.

    ``key`` and ``reference`` are separate on purpose. The reference is the
    bulletin's own numbering and is what the page shows, but it is NOT unique:
    bulletin 2026/53 contains two items that both resolve to "F1", because a
    section heading laid out inside a table is not recognised as one. Keying on
    it would let the second item silently overwrite the first. The key is
    positional instead — same PDF, same order, same key — and unique by
    construction.
    """

    key: str
    reference: str
    heading: str
    text: str


def normalise(text: str) -> str:
    """Upper-case, accent-folded, whitespace-collapsed — the comparison form.

    Turkish casing is not the default one: ``i`` upper-cases to ``İ`` and ``ı``
    to ``I``. Folding both to ASCII sidesteps a whole class of near-miss where
    the bulletin writes "İncir" and the fund registry writes "INCIR".
    """
    folded = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in folded if not unicodedata.combining(ch))
    for source, target in (("ı", "i"), ("İ", "I"), ("ş", "s"), ("Ş", "S"), ("ğ", "g"), ("Ğ", "G")):
        stripped = stripped.replace(source, target)
    return re.sub(r"\s+", " ", stripped).upper().strip()


def parse_bulletin_index(html: str) -> list[BulletinRef]:
    """Every bulletin PDF the index lists, newest first."""
    seen: dict[tuple[int, int], BulletinRef] = {}
    for url, year, number in _BULLETIN_LINK.findall(html):
        key = (int(year), int(number))
        seen.setdefault(key, BulletinRef(year=key[0], number=key[1], url=url))
    return sorted(seen.values(), key=lambda b: (b.year, b.number), reverse=True)


def extract_text(pdf_bytes: bytes) -> str:
    """Whole-document text. Import is local so the dependency stays optional
    to everything that does not read bulletins."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def split_items(text: str, *, year: int, number: int) -> list[BulletinItem]:
    """Break a bulletin into its own numbered decisions.

    Page furniture — the address block SPK repeats on every page, and the bare
    page number — is dropped, because it otherwise lands inside whichever item
    straddles the page break and shows up in the summary the page renders.
    """
    section = ""
    items: list[BulletinItem] = []
    current: list[str] | None = None
    heading = ""
    index = 0
    ordinal = 0

    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("____"):
            continue
        if "spk.gov.tr" in line.lower() or line.startswith(("MERKEZ ", "İSTANBUL TEMSİLCİLİĞİ")):
            continue
        if line.isdigit():
            continue

        section_match = _SECTION.match(line)
        if section_match:
            if current:
                ordinal += 1
                items.append(_finish(current, section, index, heading, year, number, ordinal))
                current = None
            section = section_match.group(1)
            continue

        item_match = _ITEM.match(line)
        if item_match:
            if current:
                ordinal += 1
                items.append(_finish(current, section, index, heading, year, number, ordinal))
            index = int(item_match.group(1))
            heading = item_match.group(2).strip()
            current = [heading]
            continue

        if current is not None:
            current.append(line)

    if current:
        ordinal += 1
        items.append(_finish(current, section, index, heading, year, number, ordinal))
    return [item for item in items if len(item.text) >= _MIN_ITEM_CHARS]


def _finish(
    lines: list[str], section: str, index: int, heading: str, year: int, number: int, ordinal: int
) -> BulletinItem:
    reference = f"{year}/{number} · {section}{index}" if section else f"{year}/{number} · {index}"
    return BulletinItem(
        key=f"{year}/{number}#{ordinal}",
        reference=reference,
        heading=heading,
        text=" ".join(lines),
    )


def manager_brand(unvan: str) -> str | None:
    """The distinctive part of a manager's name: what sits before PORTFÖY.

    "AK PORTFÖY YÖNETİMİ A.Ş." → "AK". Returned normalised, since that is the
    only form it is ever compared in.
    """
    normalised = normalise(unvan)
    match = _MANAGER_BRAND.match(normalised)
    if not match:
        return None
    brand = match.group(1).strip()
    return brand or None


def match_item(
    text: str,
    *,
    fund_titles: dict[str, str],
    manager_brands: dict[str, str],
) -> tuple[set[str], set[str]]:
    """Which funds and which managers this item names.

    ``fund_titles`` maps fund code → normalised title, ``manager_brands`` maps
    founder code → normalised brand. Both are prepared once per run rather than
    per item; there are two thousand funds and this is called per decision.
    """
    haystack = normalise(text)
    funds = {code for code, title in fund_titles.items() if title and title in haystack}
    managers = {code for code, brand in manager_brands.items() if brand and _names_manager(haystack, brand)}
    return funds, managers


def _names_manager(haystack: str, brand: str) -> bool:
    """Whether the text names this manager, and not one whose name ends in it.

    The brands are short — "AK", "BV", "IS", and one that is the single letter
    "V" — so a plain substring test would read "BURAK PORTFÖY" as Ak Portföy.
    Requiring a word boundary before the brand costs nothing and removes the
    whole class: a regulatory decision attached to the wrong manager is far
    worse than one that goes unlinked.
    """
    return re.search(rf"(?:^|[^0-9A-Z]){re.escape(brand)} PORTFOY", haystack) is not None


class SpkClient:
    """Reads the bulletin index and the PDFs it links to."""

    def __init__(self, *, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s

    async def list_bulletins(self, *, year: int) -> list[BulletinRef]:
        url = BULLETIN_INDEX.format(base=SPK_BASE, year=year)
        async with httpx.AsyncClient(timeout=self._timeout_s, headers=_HEADERS, follow_redirects=True) as c:
            response = await c.get(url)
        response.raise_for_status()
        refs = parse_bulletin_index(response.text)
        logger.info("spk_bulletin_index_read", year=year, bulletins=len(refs))
        return refs

    async def fetch_pdf(self, url: str) -> bytes:
        async with httpx.AsyncClient(timeout=self._timeout_s, headers=_HEADERS, follow_redirects=True) as c:
            response = await c.get(url)
        response.raise_for_status()
        return response.content


# --- Turkish financial newswires -------------------------------------------

#: Verified live on 2026-08-31, and chosen on measured fund relevance rather
#: than on being large. Across one poll the three original feeds carried 75
#: items of which ONE mentioned funds; adding these two took the fund-relevant
#: count to five, and one of them named a portfolio company directly. Feeds that
#: contributed nothing were left out — ekonomim.com returned 25 items and zero
#: fund mentions — and two more 404: paraanaliz.com/feed and bigpara.
NEWS_FEEDS: tuple[tuple[str, str], ...] = (
    ("bloomberght", "https://www.bloomberght.com/rss"),
    ("dunya", "https://www.dunya.com/rss"),
    ("aa_ekonomi", "https://www.aa.com.tr/tr/rss/default?cat=ekonomi"),
    ("patronlar", "https://www.patronlardunyasi.com/rss/ekonomi"),
    ("foreks", "https://www.foreks.com/rss"),
)


@dataclass(frozen=True)
class NewsItem:
    source: str
    title: str
    summary: str | None
    link: str
    published: date | None


def parse_rss(xml: str, *, source: str) -> list[NewsItem]:
    """Items from an RSS feed, without a parser dependency.

    Kept to a regex because the shape needed here is three tags deep and the
    feeds are well-formed; the alternative is another dependency for four
    fields.
    """
    out: list[NewsItem] = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S | re.I):
        title = _tag(block, "title")
        link = _tag(block, "link")
        if not title or not link:
            continue
        out.append(
            NewsItem(
                source=source,
                title=title,
                summary=_tag(block, "description"),
                link=link,
                published=_rss_date(_tag(block, "pubDate")),
            )
        )
    return out


def _tag(block: str, name: str) -> str | None:
    match = re.search(rf"<{name}[^>]*>(.*?)</{name}>", block, re.S | re.I)
    if not match:
        return None
    value = match.group(1)
    value = re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", value, flags=re.S)
    value = re.sub(r"<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", value).strip() or None


_RSS_DATE = re.compile(r"(\d{1,2})\s+(\w{3})\s+(\d{4})")
_MONTHS = {
    m: i
    for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)
}


def _rss_date(value: str | None) -> date | None:
    if not value:
        return None
    match = _RSS_DATE.search(value)
    if not match:
        return None
    month = _MONTHS.get(match.group(2)[:3].title())
    if month is None:
        return None
    try:
        return date(int(match.group(3)), month, int(match.group(1)))
    except ValueError:
        return None
