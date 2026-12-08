"""Live weekly RSS, executive brief synthesis, and watermarked PDF export."""

from __future__ import annotations

import calendar
import json
import os
import re
import time
import unicodedata
import urllib.parse
from datetime import datetime, timedelta, timezone
from datetime import time as dt_time

import requests
import streamlit as st

try:
    from dateutil import parser as date_parser
except ImportError:
    date_parser = None

try:
    import feedparser
except ImportError:
    feedparser = None

try:
    from fpdf import FPDF
except ImportError:
    FPDF = None

try:
    from google import genai as genai_sdk
except ImportError:
    genai_sdk = None

try:
    from config import JURISDICTION_ALIASES, OFFICIAL_RSS_FEEDS

    REGULATORY_RSS_FEEDS = dict(OFFICIAL_RSS_FEEDS)
except ImportError:
    JURISDICTION_ALIASES = {}
    REGULATORY_RSS_FEEDS = {
        "Hong Kong": "https://www.hkma.gov.hk/eng/news-and-media/press-releases/rss/",
        "Hong Kong (SFC / HKMA)": "https://www.hkma.gov.hk/eng/news-and-media/press-releases/rss/",
        "Singapore": "https://www.mas.gov.sg/rss/feeds/press-releases.xml",
        "Singapore (MAS)": "https://www.mas.gov.sg/rss/feeds/press-releases.xml",
        "United Kingdom": "https://www.fca.org.uk/news/rss.xml",
        "UK FCA": "https://www.fca.org.uk/news/rss.xml",
        "FCA": "https://www.fca.org.uk/news/rss.xml",
        "United States": "https://www.sec.gov/rss/pressreleases.xml",
        "US SEC": "https://www.sec.gov/rss/pressreleases.xml",
        "SEC": "https://www.sec.gov/rss/pressreleases.xml",
        "European Union": "https://www.esma.europa.eu/rss.xml",
        "EU MiCA": "https://www.esma.europa.eu/rss.xml",
        "MiCA Regulation (EU-wide)": "https://www.esma.europa.eu/rss.xml",
        "Japan": "https://www.fsa.go.jp/en/news/rss.xml",
        "Japan (FSA)": "https://www.fsa.go.jp/en/news/rss.xml",
        "South Korea": "https://www.fsc.go.kr/eng/rss.xml",
        "South Korea (FSC)": "https://www.fsc.go.kr/eng/rss.xml",
        "UAE": "https://www.vara.ae/en/rss.xml",
        "UAE (VARA / DIFC)": "https://www.vara.ae/en/rss.xml",
        "Bahrain": "https://www.cbb.gov.bh/rss.xml",
        "Nigeria": "https://sec.gov.ng/feed/",
        "Kenya": "https://www.centralbank.go.ke/feed/",
        "South Africa": "https://www.fsca.co.za/Pages/Feed.aspx",
        "Rwanda": "https://www.bnr.rw/feed/",
        "Brazil": "https://www.bcb.gov.br/api/feeds/noticias",
        "Mexico": "https://www.banxico.org.mx/rss.xml",
        "Colombia": "https://www.superfinanciera.gov.co/feed",
        "Australia": "https://asic.gov.au/about-asic/news-centre/rss/",
        "ASIC": "https://asic.gov.au/about-asic/news-centre/rss/",
    }

HKT = timezone(timedelta(hours=8))
PDF_WATERMARK_TEXT = "COMPILED FROM GLOBAL FINTECH POLICY DASHBOARD"
PDF_FOOTER_PREFIX = (
    "Derived and compiled from Global Fintech Policy Dashboard | "
    "Author: Melizza Anievas | "
)
PDF_LINKEDIN_URL = "https://www.linkedin.com/in/melizza-anievas"
NEWS_CACHE_VERSION = "v7"
GOOGLE_TOPIC_TERMS = (
    '"virtual asset" OR "digital asset" OR stablecoin OR tokenization '
    "OR tokenisation OR fintech"
)
TRACKED_TOPIC_KEYWORDS = [
    "fintech",
    "tokenization",
    "tokenisation",
    "tokenised",
    "tokenized",
    "virtual asset",
    "digital asset",
    "stablecoin",
    "vasp",
    "vatp",
    "web3",
    "cbdc",
    "on-chain",
    "crypto",
    "custody",
]
NEGATIVE_TITLE_EXCLUSIONS = [
    "carried interest",
    "credit card",
    "bonus claim",
    "yuan tender",
    "creative minds",
    "twint",
    "six and twint",
]
_LEGISLATIVE_KEYWORDS = (
    "legco",
    "gazetted",
    "amendment bill",
    "virtual asset services",
)
_NOISE_KEYWORDS = ("six", "twint")
_HUMANIZE_REPLACEMENTS = (
    (re.compile(r"\\\$"), ""),
    (re.compile(r"\bleverages\b", re.I), "uses"),
    (re.compile(r"\bleveraging\b", re.I), "using"),
    (re.compile(r"\bleveraged\b", re.I), "used"),
    (re.compile(r"\bleverage\b", re.I), "use"),
    (re.compile(r"\brigorously\b", re.I), "strictly"),
    (re.compile(r"\brigorous\b", re.I), "strict"),
    (re.compile(r"\brobustly\b", re.I), "firmly"),
    (re.compile(r"\brobust\b", re.I), "established"),
    (re.compile(r"\bdelve[sd]?\b", re.I), ""),
    (re.compile(r"\bunlock(?:s|ed|ing)?\b", re.I), ""),
    (re.compile(r"\belevate[sd]?\b", re.I), ""),
    (re.compile(r"\belevating\b", re.I), ""),
    (re.compile(r"\bempower(?:s|ed|ing)?\b", re.I), ""),
    (re.compile(r"\bseamless(?:ly)?\b", re.I), ""),
    (re.compile(r"\bharness(?:es|ed|ing)?\b", re.I), "use"),
    (re.compile(r"\btransformative\b", re.I), ""),
    (re.compile(r"\bcutting-edge\b", re.I), ""),
    (re.compile(r"\blandscape\b", re.I), "market"),
    (re.compile(r"\becosystem\b", re.I), "market"),
    (re.compile(r"\bnavigate[sd]?\b", re.I), ""),
    (re.compile(r"\bnavigating\b", re.I), ""),
    (re.compile(r"\bcrucial\b", re.I), ""),
    (re.compile(r"\bpivotal\b", re.I), ""),
)


def get_refresh_window_key(now=None):
    """Twice-daily HKT (UTC+8) cache bucket, label, and timestamp."""
    now = now or datetime.now(HKT)
    if now.tzinfo is None:
        now = now.replace(tzinfo=HKT)
    else:
        now = now.astimezone(HKT)
    current = now.time()
    if current < dt_time(8, 30):
        bucket_date = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        return (
            f"{NEWS_CACHE_VERSION}-{bucket_date}-PM",
            "End-of-Day Briefing (17:30 HKT)",
            now.strftime("%d %b %Y %H:%M HKT"),
        )
    if current < dt_time(17, 30):
        bucket_date = now.strftime("%Y-%m-%d")
        return (
            f"{NEWS_CACHE_VERSION}-{bucket_date}-AM",
            "Morning Briefing (08:30 HKT)",
            now.strftime("%d %b %Y %H:%M HKT"),
        )
    bucket_date = now.strftime("%Y-%m-%d")
    return (
        f"{NEWS_CACHE_VERSION}-{bucket_date}-PM",
        "End-of-Day Briefing (17:30 HKT)",
        now.strftime("%d %b %Y %H:%M HKT"),
    )


def _strip_html(raw_html, max_chars=450):
    text = re.sub(r"<[^>]+>", " ", str(raw_html or ""))
    text = " ".join(text.split())
    return text[:max_chars].strip()


def _split_title_publisher(raw_title):
    title = str(raw_title or "").strip()
    publisher = ""
    if " - " in title:
        head, _, tail = title.rpartition(" - ")
        if head.strip() and tail.strip() and len(tail.strip()) <= 60:
            title = head.strip()
            publisher = tail.strip()
    return title, publisher


def _clean_publisher(publisher):
    pub = _clean_rss_text(publisher)
    if pub.lower().startswith("http"):
        netloc = urllib.parse.urlparse(pub).netloc.replace("www.", "")
        return netloc or pub
    return pub


_KEYWORD_STOPWORDS = {
    "or", "and", "the", "of", "a", "an", "for", "to", "in", "on", "at", "by",
    "with", "from", "as", "is", "are", "be", "this", "that", "new", "news",
}


def _jurisdiction_keywords(jurisdiction):
    """Entity and regulator tokens used to keep RSS items on-jurisdiction."""
    search_terms = JURISDICTION_ALIASES.get(jurisdiction, jurisdiction)
    blob = f"{jurisdiction} {search_terms}"
    keywords = []
    seen = set()
    for piece in re.split(r"\s+OR\s+|[|/(),]+", str(blob), flags=re.IGNORECASE):
        token = piece.strip().strip('"').strip("'")
        if not token:
            continue
        lowered = token.lower()
        if lowered in _KEYWORD_STOPWORDS:
            continue
        if len(token) < 2:
            continue
        if len(token) == 2 and not token.isupper():
            continue
        if lowered in seen:
            continue
        seen.add(lowered)
        keywords.append(token)
    for extra in _LEGISLATIVE_KEYWORDS:
        if extra not in seen:
            seen.add(extra)
            keywords.append(extra)
    return keywords


def _is_noise_article(article):
    title_l = str(article.get("title") or "").lower()
    if any(term in title_l for term in NEGATIVE_TITLE_EXCLUSIONS):
        return True
    haystack = " ".join(
        [
            str(article.get("title") or ""),
            str(article.get("summary") or ""),
            str(article.get("publisher") or ""),
        ]
    ).lower()
    return any(re.search(rf"\b{re.escape(term)}\b", haystack) for term in _NOISE_KEYWORDS)


def _article_haystack(article):
    return (
        f"{article.get('title') or ''} {article.get('summary') or ''}"
    ).lower()


def _matches_tracked_topic(article):
    haystack = _article_haystack(article)
    return any(keyword in haystack for keyword in TRACKED_TOPIC_KEYWORDS)


def _matches_jurisdiction_alias(article, keywords):
    haystack = _article_haystack(article)
    match_terms = list(keywords or []) + list(_LEGISLATIVE_KEYWORDS)
    if not match_terms:
        return True
    return any(str(keyword).lower() in haystack for keyword in match_terms)


def _matches_jurisdiction(article, keywords, official_feed=False):
    if _is_noise_article(article):
        return False
    if official_feed:
        return True
    if not _matches_tracked_topic(article):
        return False
    return _matches_jurisdiction_alias(article, keywords)


def _clean_rss_text(text):
    cleaned = str(text or "").replace("\\$", "")
    cleaned = cleaned.replace("·", "|").replace("—", "-").replace("–", "-")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned


def _format_source_meta(published_display, publisher):
    date_part = _clean_rss_text(published_display)
    publisher_part = _clean_rss_text(publisher)
    if date_part and publisher_part:
        return f"{date_part} | {publisher_part}"
    return date_part or publisher_part


def _humanize_text(text):
    """Strip AI punctuation/buzzwords and escaped dollar signs."""
    out = str(text or "")
    out = out.replace("\\$", "")
    out = out.replace("—", ", ")
    out = out.replace("–", "-")
    out = out.replace("−", "-")
    out = out.replace("·", " | ")
    for pattern, replacement in _HUMANIZE_REPLACEMENTS:
        out = pattern.sub(replacement, out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+,", ",", out)
    out = re.sub(r"\s+\.", ".", out)
    out = re.sub(r"\s+;", ";", out)
    return out.strip()


def _humanize_brief(brief):
    return {key: _humanize_text(value) for key, value in (brief or {}).items()}


def _normalize_brief(brief):
    data = dict(brief or {})
    aliases = {
        "what_changed": ("what_changed", "core_shift"),
        "who_benefits": ("who_benefits", "strategic_upside"),
        "compliance_hurdles": ("compliance_hurdles", "friction_risks"),
        "scenario": ("scenario",),
        "allowed": ("allowed", "permitted"),
        "not_allowed": ("not_allowed", "not_permitted"),
    }
    normalized = {}
    for key, options in aliases.items():
        value = ""
        for option in options:
            value = str(data.get(option) or "").strip()
            if value:
                break
        normalized[key] = value
    return normalized


def _entry_timestamp(entry):
    """UTC unix timestamp. Prefer feedparser structs via calendar.timegm."""
    pub_struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if pub_struct:
        try:
            ts = calendar.timegm(pub_struct)
            if ts:
                return float(ts)
        except (TypeError, ValueError, OverflowError, OSError):
            pass
        try:
            parts = tuple(int(x) for x in list(pub_struct)[:6])
            if len(parts) == 6:
                padded = parts + (0, 0, -1)
                ts = calendar.timegm(padded)
                if ts:
                    return float(ts)
        except (TypeError, ValueError, OverflowError, OSError):
            pass

    raw = str(entry.get("published") or entry.get("updated") or "").strip()
    if raw and date_parser is not None:
        try:
            parsed = date_parser.parse(raw, fuzzy=True)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return float(parsed.timestamp())
        except (TypeError, ValueError, OverflowError, OSError):
            return None
    return None


def _format_published_display(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%d %b %Y")


def _google_news_rss_url(query):
    return (
        "https://news.google.com/rss/search?q="
        f"{urllib.parse.quote_plus(query)}&hl=en-US&gl=US&ceid=US:en&scoring=n"
    )


def _simple_google_query(jurisdiction, when_7d=False):
    name = _clean_jurisdiction_name(jurisdiction) or str(jurisdiction or "").strip()
    query = f'{name} ({GOOGLE_TOPIC_TERMS})'
    if when_7d:
        query = f"{query} when:7d"
    return query


def _focused_entity_query(jurisdiction, search_terms):
    clean = _clean_jurisdiction_name(jurisdiction) or str(jurisdiction or "").strip()
    tokens = [f'"{clean}"'] if clean else []
    seen = {clean.lower()} if clean else set()
    blob = f"{jurisdiction} {search_terms}"
    for piece in re.split(r"\s+OR\s+|[|/(),]+", str(blob), flags=re.IGNORECASE):
        token = piece.strip().strip('"').strip("'")
        if not token:
            continue
        lowered = token.lower()
        if lowered in seen or lowered in _KEYWORD_STOPWORDS:
            continue
        if len(token) > 24 and " " in token:
            continue
        seen.add(lowered)
        tokens.append(token)
        if len(tokens) >= 6:
            break
    if "hong kong" in str(jurisdiction).lower() and "LegCo" not in tokens:
        tokens.append("LegCo")
    return " OR ".join(tokens) or f'"{jurisdiction}"'


def historical_status_banner(latest_date):
    return (
        "No new regulatory updates in the past 7 days. Below is a summary of the "
        f"last recorded developments ({latest_date}) and what they mean for "
        "current operations."
    )


def _fetch_rss_entries(
    rss_url,
    max_age_days=None,
    limit=5,
    keywords=None,
    official_feed=False,
    allow_unfiltered_fallback=False,
):
    """Fetch RSS entries as dicts, UTC-filtered, newest first."""
    if feedparser is None or not rss_url:
        return []
    try:
        response = requests.get(
            rss_url, timeout=10, headers={"User-Agent": "Mozilla/5.0"}
        )
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
        entries = list(getattr(parsed, "entries", []) or [])
    except Exception:
        return []

    now_ts = time.time()
    articles = []
    for entry in entries:
        ts = _entry_timestamp(entry)
        if max_age_days is not None:
            if ts is None:
                continue
            age_days = (now_ts - ts) / 86400.0
            if age_days > max_age_days:
                continue
        title, publisher = _split_title_publisher(entry.get("title"))
        title = _clean_rss_text(title)
        publisher = _clean_publisher(publisher)
        link = str(entry.get("link") or "").strip()
        published_display = _format_published_display(ts) if ts else ""
        if not published_display and ts:
            published_display = _format_published_display(ts)
        if not published_display:
            raw_date = str(entry.get("published") or entry.get("updated") or "").strip()
            if raw_date and date_parser is not None:
                try:
                    parsed = date_parser.parse(raw_date, fuzzy=True)
                    published_display = parsed.strftime("%d %b %Y")
                except (TypeError, ValueError, OverflowError, OSError):
                    published_display = raw_date[:20]
            elif raw_date:
                published_display = raw_date[:20]
        summary = _clean_rss_text(
            _strip_html(entry.get("summary") or entry.get("description"))
        )
        if not (title and link):
            continue
        article = {
            "title": title,
            "publisher": publisher,
            "link": link,
            "published": published_display,
            "published_display": published_display,
            "source_meta": _format_source_meta(published_display, publisher),
            "summary": summary,
            "ts": float(ts or 0.0),
        }
        articles.append(article)

    articles.sort(key=lambda item: item.get("ts") or 0.0, reverse=True)
    matched = [
        article
        for article in articles
        if _matches_jurisdiction(
            article, keywords, official_feed=official_feed
        )
    ]
    selected = matched
    if not selected and allow_unfiltered_fallback:
        selected = [
            article for article in articles if not _is_noise_article(article)
        ] or articles
    return selected[:limit]


@st.cache_data(ttl=43200)
def get_weekly_jurisdiction_news(jurisdiction_name, window_key):
    """3-tier live weekly RSS. Never falls back to static Airtable text."""
    jurisdiction = str(jurisdiction_name or "").strip()
    keywords = _jurisdiction_keywords(jurisdiction)

    official_rss = REGULATORY_RSS_FEEDS.get(jurisdiction)
    if official_rss:
        items = _fetch_rss_entries(
            official_rss,
            max_age_days=7,
            limit=5,
            keywords=keywords,
            official_feed=True,
        )
        if items:
            return items, "Official Regulator RSS (Last 7 Days)", True

    weekly_query = _simple_google_query(jurisdiction, when_7d=True)
    items = _fetch_rss_entries(
        _google_news_rss_url(weekly_query),
        max_age_days=7,
        limit=5,
        keywords=keywords,
    )
    if items:
        return items, "Weekly Regional News (Last 7 Days)", True

    live_query = _simple_google_query(jurisdiction, when_7d=False)
    items = _fetch_rss_entries(
        _google_news_rss_url(live_query),
        max_age_days=None,
        limit=5,
        keywords=keywords,
        allow_unfiltered_fallback=True,
    )
    if items:
        latest_date = (
            items[0].get("published_display")
            or items[0].get("published")
            or items[0].get("source_meta")
            or ""
        )
        if not latest_date:
            latest_date = datetime.now(timezone.utc).strftime("%d %b %Y")
        return (
            items,
            f"No updates in last 7 days | Last recorded update: {latest_date}",
            False,
        )
    return [], "No live RSS updates available", False


def _clean_jurisdiction_name(jurisdiction):
    cleaned = re.sub(r"\s*\([^)]*\)", "", str(jurisdiction or "")).strip()
    return cleaned or str(jurisdiction or "").strip()


def _first_sentences(text, max_sentences=2, max_chars=260):
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", clean)
    picked = ""
    for part in parts:
        candidate = (picked + " " + part).strip()
        if len(candidate) > max_chars:
            break
        picked = candidate
        if picked.count(".") + picked.count("!") + picked.count("?") >= max_sentences:
            break
    return picked


def _use_case_scenario(jurisdiction):
    n = str(jurisdiction or "").lower()
    if "hong kong" in n or "hkma" in n or "sfc" in n:
        return (
            "An SFC-licensed VATP or a firm preparing VA dealing, advisory, "
            "management, or custody permissions under the Virtual Asset Services "
            "Legislation (Amendment) Bill 2026 issues an institutional HKD-referenced "
            "settlement token.",
            "Serving professional investors under an SFC VATP licence or the forthcoming "
            "VA dealing, advisory, management, and custody licences. Optional HKMA or "
            "SFC sandbox testing may be used for product trials but is not a mandatory "
            "pre-clearance gate for production.",
            "Dealing in, advising on, managing, or providing custody of virtual assets "
            "for the Hong Kong public without the required SFC licence, or marketing "
            "unlicensed offshore tokens to retail investors.",
        )
    if "singapore" in n or "mas" in n:
        return (
            "A MAS-licensed Major Payment Institution launches a SGD-pegged settlement "
            "token pilot with a Project Guardian bank partner.",
            "Serving accredited and institutional investors under the Payment Services "
            "Act with MAS-compliant custody.",
            "Marketing DPT services to the Singapore retail public or offering "
            "unapproved leveraged crypto products.",
        )
    if "uae" in n or "vara" in n or "difc" in n:
        return (
            "A VARA-licensed VASP in Dubai launches a dirham-referenced settlement "
            "token for institutional clients.",
            "Operating exchange, custody, and broker-dealer activities under a full "
            "VARA licence for qualified investors.",
            "Marketing virtual-asset services to Dubai retail without a VARA licence.",
        )
    if "fca" in n or "united kingdom" in n or "england" in n:
        return (
            "An FCA-registered cryptoasset firm pilots a sterling stablecoin for "
            "wholesale settlement under the FCA and Bank of England regime.",
            "Serving professional clients under FCA registration and the financial-"
            "promotions regime.",
            "Promoting cryptoassets to UK retail without an FCA-approved financial "
            "promotion, or offering crypto derivatives to retail clients.",
        )
    if "sec" in n or "cftc" in n or "united states" in n or "federal" in n or "nydfs" in n:
        return (
            "A federally chartered trust bank launches an institutional tokenised-"
            "deposit and custody offering under SEC/CFTC market-structure rules.",
            "Providing qualified custody for digital-asset securities and operating "
            "registered offerings.",
            "Offering unregistered securities-like yield products to retail investors.",
        )
    if "mica" in n or "european union" in n or "germany" in n or "france" in n:
        return (
            "A MiCA-authorised CASP passports an e-money-token issuance and custody "
            "service from its home member state across the EU.",
            "Passporting authorised CASP services EU-wide under MiCA with full reserve "
            "backing.",
            "Issuing asset-referenced tokens without EBA authorisation, or reverse-"
            "soliciting EU clients from an unauthorised offshore entity.",
        )
    name = _clean_jurisdiction_name(jurisdiction) or "this jurisdiction"
    return (
        f"A licensed fintech or virtual-asset firm in {name} launches an institutional "
        "tokenised settlement product under the local supervisory regime.",
        "Operating under the relevant licence, onboarding institutional clients with "
        "full AML/KYC controls, and using the supervisor sandbox.",
        "Offering unlicensed yield products or marketing unapproved offshore tokens "
        "to local retail investors.",
    )


def _gemini_weekly_brief(jurisdiction_name, row, articles, is_weekly_fresh=True):
    if genai_sdk is None:
        return None
    api_key = ""
    try:
        api_key = str(st.secrets.get("GEMINI_API_KEY", "") or "")
    except Exception:
        api_key = ""
    if not api_key:
        api_key = str(os.environ.get("GEMINI_API_KEY", "") or "")
    if not api_key:
        return None

    clean_name = _clean_jurisdiction_name(jurisdiction_name)
    framework = str((row or {}).get("framework") or "").strip()
    latest_date = "undated"
    if articles:
        latest_date = (
            articles[0].get("published_display")
            or articles[0].get("published")
            or "undated"
        )
    sources = []
    for idx, article in enumerate(articles[:5], 1):
        sources.append(
            "[{0}] {1} - {2} ({3})\nSummary: {4}".format(
                idx,
                article.get("title", ""),
                article.get("publisher") or "Unknown source",
                article.get("published_display")
                or article.get("published")
                or "undated",
                article.get("summary", ""),
            )
        )
    sources_block = "\n".join(sources) or "No live articles retrieved."
    if is_weekly_fresh:
        timeline_rules = (
            "The sources are from the last 7 days. Summarize this week's "
            "supervisory developments."
        )
        source_heading = "This week's live sources:"
    else:
        timeline_rules = (
            f"There were no qualifying updates in the past 7 days. The sources "
            f"below are the last recorded developments dated {latest_date}. "
            "Explicitly summarize what those last recorded updates were and "
            "what they mean today for licensing, compliance obligations, and "
            "Allowed versus Not Allowed operational boundaries. Do not imply "
            "the items are from this week."
        )
        source_heading = f"Last recorded live sources (dated {latest_date}):"
    prompt = (
        "You are a senior fintech regulatory counsel writing a weekly executive brief "
        "for {name}.\n\n"
        "Rules:\n"
        "- Write plain, concrete executive prose. 2-3 sentences per section.\n"
        "- Cite exact bill names, licence categories, exemptions, or regulatory "
        "bodies from the ingested RSS items. Zero abstract filler.\n"
        "- Never use vague boilerplate such as 'offers a comparatively clear "
        "market-access route' or 'compliance expectations are high'.\n"
        "- Never quote raw article titles.\n"
        "- Legal Accuracy Rule: Never claim that regulatory sandboxes (including "
        "HKMA/SFC GenA.I. Sandbox++) are mandatory pre-clearance gates that prohibit "
        "production deployment. Distinguish optional supervisory testing environments "
        "from statutory licensing regimes such as SFC VATP and VA dealing, advisory, "
        "management, and custody licensing under the Virtual Asset Services Legislation "
        "(Amendment) Bill 2026.\n"
        "- Humanizer Editorial Rule: Ban em dashes, en dashes, AI buzzwords "
        "(leverage as a verb, rigorous, robust, delve, unlock, elevate, empower, "
        "seamless, harness, transformative, cutting-edge, landscape, ecosystem, "
        "navigate, crucial, pivotal), false negatives such as 'It is not X, it is Y', "
        "and staccato fragments.\n"
        "- Refer to the jurisdiction only as '{name}'.\n"
        "- Return STRICT JSON only with keys: what_changed, who_benefits, "
        "compliance_hurdles, scenario, allowed, not_allowed.\n"
        "- {timeline}\n\n"
        "Regulatory context: {framework}\n\n"
        "{source_heading}\n{sources}\n\n"
        "Field definitions:\n"
        "- what_changed: specific bill, circular, or supervisory development.\n"
        "- who_benefits: who can act and how, citing the licence or exemption.\n"
        "- compliance_hurdles: specific obligations, capital/custody hurdles, or enforcement.\n"
        "- scenario: 1-2 sentence operational setup naming entity, product, regulator.\n"
        "- allowed: concrete activity that is licensed or expressly permitted.\n"
        "- not_allowed: concrete activity that is unlicensed or triggers enforcement."
    ).format(
        name=clean_name,
        timeline=timeline_rules,
        framework=framework or "Not provided.",
        source_heading=source_heading,
        sources=sources_block,
    )

    try:
        from google.genai import types as genai_types

        client = genai_sdk.Client(api_key=api_key)
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json"
            ),
        )
        text = str(getattr(response, "text", "") or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
        data = json.loads(text)
        normalized = _normalize_brief(data)
        keys = (
            "what_changed",
            "who_benefits",
            "compliance_hurdles",
            "scenario",
            "allowed",
            "not_allowed",
        )
        if all(str(normalized.get(k) or "").strip() for k in keys):
            return _humanize_brief(normalized)
    except Exception:
        return None
    return None


def _fallback_brief(jurisdiction, df_row, articles, is_weekly_fresh=True):
    row = df_row if isinstance(df_row, dict) else {}
    clean_name = _clean_jurisdiction_name(jurisdiction)
    framework = str(row.get("framework") or "").strip().rstrip(".")
    summaries = [a for a in articles if str(a.get("summary") or "").strip()]
    lead = _first_sentences(summaries[0]["summary"]) if summaries else ""
    second = (
        _first_sentences(summaries[1]["summary"], max_sentences=1)
        if len(summaries) > 1
        else ""
    )
    latest_date = "undated"
    if articles:
        latest_date = (
            articles[0].get("published_display")
            or articles[0].get("published")
            or "undated"
        )
    if lead:
        if is_weekly_fresh:
            what_changed = lead
            if framework:
                what_changed = f"{lead} {framework}."
            if second:
                what_changed = f"{what_changed} {second}"
        else:
            what_changed = (
                f"No new regulatory publications landed in the past 7 days. "
                f"The last recorded development ({latest_date}) was: {lead} "
                "Those facts still govern licensing, custody, and onboarding until "
                "a later supervisor notice supersedes them."
            )
            if second:
                what_changed = f"{what_changed} {second}"
    elif framework:
        what_changed = (
            f"{framework}. No new supervisory publications surfaced in the seven-day "
            f"window for {clean_name}."
        )
    else:
        what_changed = (
            f"No live RSS summaries were retrieved for {clean_name} in this briefing "
            "window; monitor the official supervisor feed for the next cycle."
        )

    if lead and is_weekly_fresh:
        who_benefits = (
            f"Licensed firms in {clean_name} can time licence applications or "
            "institutional product launches against the named instrument in this "
            "week's coverage. Optional supervisor sandboxes remain testing venues, "
            "not mandatory pre-clearance gates."
        )
        compliance_hurdles = (
            "Capital, custody, AML, and filing timelines in the live coverage still "
            "bind. Delayed filings or incomplete reserve evidence can freeze onboarding."
        )
    elif lead:
        who_benefits = (
            f"Until a later {clean_name} notice lands, firms should treat the last "
            f"recorded {latest_date} development as the current licensing perimeter "
            "for licence applications and institutional product launches. Optional "
            "sandbox testing does not replace a statutory licence."
        )
        compliance_hurdles = (
            f"The {latest_date} coverage still sets capital, custody, AML, and "
            "timeline conditions. Delayed filings or incomplete reserve evidence can "
            "freeze onboarding even though no 7-day update issued."
        )
    else:
        who_benefits = (
            f"Until a fresh supervisory publication lands, licensed firms in {clean_name} "
            "should treat the standing framework as the only authorised perimeter."
        )
        compliance_hurdles = (
            "Absence of a fresh 7-day notice does not relax existing licensing, capital, "
            "or custody obligations; unlicensed retail distribution remains high-risk."
        )

    scenario, allowed, not_allowed = _use_case_scenario(jurisdiction)
    return _humanize_brief({
        "what_changed": what_changed,
        "who_benefits": who_benefits,
        "compliance_hurdles": compliance_hurdles,
        "scenario": scenario,
        "allowed": allowed,
        "not_allowed": not_allowed,
    })


@st.cache_data(ttl=43200)
def synthesize_weekly_brief(
    jurisdiction_name, window_key, news_items, df_row=None, is_weekly_fresh=True
):
    """Gemini synthesis with fact-extractive fallback. window_key buckets the cache."""
    articles = list(news_items or [])
    row = df_row if isinstance(df_row, dict) else {}
    gemini_brief = _gemini_weekly_brief(
        jurisdiction_name, row, articles, is_weekly_fresh=is_weekly_fresh
    )
    if gemini_brief:
        return _humanize_brief(_normalize_brief(gemini_brief))
    return _humanize_brief(
        _normalize_brief(
            _fallback_brief(
                jurisdiction_name, row, articles, is_weekly_fresh=is_weekly_fresh
            )
        )
    )


def _latin1_safe(text):
    if text is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(text))
    return normalized.encode("cp1252", "replace").decode("cp1252")


if FPDF is not None:

    class RegionalBriefPDF(FPDF):
        def header(self):
            self.set_font("Helvetica", "B", 7.5)
            self.set_text_color(148, 163, 184)
            self.set_xy(15, 8)
            self.cell(180, 5, _latin1_safe(PDF_WATERMARK_TEXT), align="R")
            self.set_text_color(0, 0, 0)
            self.set_xy(self.l_margin, self.t_margin)

        def footer(self):
            self.set_y(-14)
            self.set_x(self.l_margin)
            self.set_font("helvetica", "I", 7)
            self.set_text_color(100, 100, 100)
            self.write(4, _latin1_safe(PDF_FOOTER_PREFIX))
            self.set_text_color(37, 99, 235)
            self.write(4, PDF_LINKEDIN_URL, link=PDF_LINKEDIN_URL)

else:
    RegionalBriefPDF = None


def _pdf_outlined_block(pdf, x, width, heading, body, heading_rgb=(15, 23, 42)):
    start_y = pdf.get_y()
    pdf.set_xy(x, start_y)
    pdf.set_font("helvetica", "B", 11)
    pdf.set_text_color(*heading_rgb)
    pdf.multi_cell(
        width, 5.5, _latin1_safe(heading),
        new_x="LMARGIN", new_y="NEXT",
    )
    pdf.set_x(x)
    pdf.set_font("helvetica", "", 10)
    pdf.set_text_color(51, 65, 85)
    pdf.multi_cell(
        width, 5.5, _latin1_safe(body),
        new_x="LMARGIN", new_y="NEXT",
    )
    end_y = pdf.get_y()
    pdf.set_draw_color(148, 163, 184)
    pdf.rect(x, start_y, width, max(end_y - start_y, 8), style="D")
    pdf.set_y(end_y + 4)
    return end_y


def build_regional_brief_pdf(
    jurisdiction,
    df_row,
    articles,
    brief,
    review_date,
    tier_label="",
    is_weekly_fresh=True,
):
    if RegionalBriefPDF is None:
        return None
    try:
        pdf = RegionalBriefPDF(orientation="P", unit="mm", format="A4")
        pdf.core_fonts_encoding = "cp1252"
        pdf.set_margins(15, 18, 15)
        pdf.set_auto_page_break(auto=True, margin=22)
        pdf.add_page()
        pdf.set_xy(pdf.l_margin, pdf.t_margin)

        pdf.set_text_color(15, 23, 42)
        pdf.set_font("helvetica", "B", 16)
        pdf.multi_cell(
            180, 8, _latin1_safe(f"Weekly Regional Fintech Brief: {jurisdiction}"),
            new_x="LMARGIN", new_y="NEXT",
        )
        pdf.set_font("helvetica", "", 10)
        pdf.set_text_color(71, 85, 105)
        subtitle = f"Reviewed {review_date}"
        if tier_label:
            subtitle += f" | {tier_label}"
        pdf.multi_cell(180, 5, _latin1_safe(subtitle), new_x="LMARGIN", new_y="NEXT")
        if not is_weekly_fresh:
            latest_date = "undated"
            if articles:
                latest_date = (
                    articles[0].get("published_display")
                    or articles[0].get("published")
                    or "undated"
                )
            pdf.ln(2)
            start_y = pdf.get_y()
            pdf.set_text_color(154, 52, 18)
            pdf.set_font("helvetica", "", 9)
            pdf.multi_cell(
                180, 5.5, _latin1_safe(historical_status_banner(latest_date)),
                new_x="LMARGIN", new_y="NEXT",
            )
            end_y = pdf.get_y()
            pdf.set_draw_color(253, 186, 116)
            pdf.rect(15, start_y, 180, max(end_y - start_y, 8), style="D")
            pdf.set_y(end_y + 4)
        pdf.ln(3)

        pdf.set_font("helvetica", "B", 11)
        pdf.set_text_color(15, 23, 42)
        pdf.multi_cell(180, 6, _latin1_safe("Live RSS Sources"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("helvetica", "", 9)
        for article in articles:
            meta = str(article.get("source_meta") or "").strip()
            if not meta:
                meta = _format_source_meta(
                    article.get("published_display") or article.get("published"),
                    article.get("publisher"),
                )
            line = f"- {article.get('title')}"
            if meta:
                line += f" ({meta})"
            link = str(article.get("link") or "").strip()
            pdf.set_text_color(37, 99, 235)
            pdf.multi_cell(
                180, 5, _latin1_safe(line),
                link=link if link.startswith("http") else None,
                new_x="LMARGIN", new_y="NEXT",
            )
        pdf.ln(2)

        brief = _normalize_brief(brief)
        _pdf_outlined_block(pdf, 15, 180, "What Changed", brief["what_changed"], (15, 23, 42))
        _pdf_outlined_block(pdf, 15, 180, "Who Benefits & How", brief["who_benefits"], (22, 101, 52))
        _pdf_outlined_block(
            pdf, 15, 180, "Compliance Hurdles & Risks", brief["compliance_hurdles"], (153, 27, 27)
        )
        _pdf_outlined_block(
            pdf,
            15,
            180,
            "In Practice: Allowed vs. Not Allowed",
            "Scenario: " + brief["scenario"],
            (55, 48, 163),
        )

        cols_top_y = pdf.get_y()
        pdf.set_xy(15, cols_top_y)
        pdf.set_font("helvetica", "B", 10)
        pdf.set_text_color(22, 101, 52)
        pdf.multi_cell(86, 5.5, _latin1_safe("Allowed"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_xy(15, pdf.get_y())
        pdf.set_font("helvetica", "", 9)
        pdf.set_text_color(51, 65, 85)
        pdf.multi_cell(86, 5.5, _latin1_safe(brief["allowed"]), new_x="LMARGIN", new_y="NEXT")
        left_bottom = pdf.get_y()

        pdf.set_xy(109, cols_top_y)
        pdf.set_font("helvetica", "B", 10)
        pdf.set_text_color(153, 27, 27)
        pdf.multi_cell(86, 5.5, _latin1_safe("Not Allowed"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_xy(109, pdf.get_y())
        pdf.set_font("helvetica", "", 9)
        pdf.set_text_color(51, 65, 85)
        pdf.multi_cell(86, 5.5, _latin1_safe(brief["not_allowed"]), new_x="LMARGIN", new_y="NEXT")
        right_bottom = pdf.get_y()

        bottom = max(left_bottom, right_bottom)
        pdf.set_draw_color(148, 163, 184)
        pdf.rect(15, cols_top_y, 86, max(bottom - cols_top_y, 8), style="D")
        pdf.rect(109, cols_top_y, 86, max(bottom - cols_top_y, 8), style="D")
        pdf.set_y(bottom + 5)
        return bytes(pdf.output())
    except Exception:
        return None
