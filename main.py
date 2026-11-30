import importlib.util
import os
from pathlib import Path
import re
import sys
import traceback
import urllib.parse

import requests

GOOD_MAIN_URL = (
    "https://raw.githubusercontent.com/melizzaanievas/Global-Fintech-Policy/"
    "70907d1d149d303fb19366e2302f467deaab5515/main.py"
)
FALLBACK_MAIN_URL = (
    "https://raw.githubusercontent.com/melizzaanievas/Global-Fintech-Policy/"
    "13397710d3d5beb7fec26beca2ba04ba5349764c/main.py"
)

DYNAMIC_NEWS_PATCH = '''
import re
import unicodedata
import urllib.parse
from datetime import time as dt_time
from datetime import timezone

try:
    import google.generativeai as genai
except ImportError:
    genai = None

import json
import os as _os

try:
    import feedparser
except ImportError:
    feedparser = None

try:
    from fpdf import FPDF
except ImportError:
    FPDF = None

try:
    from config import JURISDICTION_ALIASES
except ImportError:
    JURISDICTION_ALIASES = {}

REGULATORY_RSS_FEEDS = {
    "Hong Kong": "https://www.hkma.gov.hk/eng/news-and-media/press-releases/rss/",
    "Hong Kong (SFC / HKMA)": "https://www.hkma.gov.hk/eng/news-and-media/press-releases/rss/",
    "Hong Kong (SFC)": "https://www.hkma.gov.hk/eng/news-and-media/press-releases/rss/",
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


def get_refresh_window_key():
    """Deterministic twice-daily HKT (UTC+8) refresh bucket for cache invalidation."""
    now = datetime.now(HKT)
    current_time = now.time()
    if current_time < dt_time(8, 30):
        bucket_date = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        return (
            f"{bucket_date}-PM",
            "End-of-Day Briefing (17:30 HKT)",
            now.strftime("%d %b %Y %H:%M HKT"),
        )
    if current_time < dt_time(17, 30):
        bucket_date = now.strftime("%Y-%m-%d")
        return (
            f"{bucket_date}-AM",
            "Morning Briefing (08:30 HKT)",
            now.strftime("%d %b %Y %H:%M HKT"),
        )
    bucket_date = now.strftime("%Y-%m-%d")
    return (
        f"{bucket_date}-PM",
        "End-of-Day Briefing (17:30 HKT)",
        now.strftime("%d %b %Y %H:%M HKT"),
    )


def _news_fallback(row):
    """Return the row-provided update safely when external feeds are unavailable."""
    headline = (
        row.get("Latest Update Headline")
        or row.get("Core Action Item / Shift")
        or row.get("regulatory_shift")
        or row.get("framework")
        or "Latest policy shift pending review"
    )
    link = (
        row.get("Latest Update URL")
        or row.get("Source URL")
        or row.get("source_url")
        or "#"
    )
    return str(headline), str(link)


def _entry_datetime(entry):
    """Best-effort published/updated timestamp for an RSS entry."""
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        try:
            return datetime(*parsed[:6], tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return None
    return None


def _parse_feed_entries(rss_url):
    """Fetch and parse an RSS feed, returning entries or an empty list."""
    if feedparser is None or not rss_url:
        return []
    try:
        response = requests.get(
            rss_url,
            timeout=10,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        response.raise_for_status()
        parsed = feedparser.parse(response.content)
        return list(getattr(parsed, "entries", []) or [])
    except Exception:
        return []


def _split_title_publisher(raw_title):
    """Split 'Headline - Publisher' into a clean title and a publisher metadata tag."""
    title = str(raw_title or "").strip()
    publisher = ""
    if " - " in title:
        head, _, tail = title.rpartition(" - ")
        if head.strip() and tail.strip() and len(tail.strip()) <= 60:
            title = head.strip()
            publisher = tail.strip()
    return title, publisher


def _strip_html(raw_html, max_chars=450):
    """Strip HTML tags from an RSS summary/description and normalize whitespace."""
    text = re.sub(r"<[^>]+>", " ", str(raw_html or ""))
    text = " ".join(text.split())
    return text[:max_chars].strip()


def _entries_to_articles(entries, max_articles=5, since=None):
    """Normalize RSS entries to article dicts, optionally filtered to a cutoff."""
    articles = []
    for entry in entries:
        published_dt = _entry_datetime(entry)
        if since is not None:
            if published_dt is None or published_dt < since:
                continue
        title, publisher = _split_title_publisher(entry.get("title"))
        link = str(entry.get("link") or "").strip()
        published = (
            published_dt.strftime("%d %b %Y")
            if published_dt
            else str(entry.get("published") or entry.get("updated") or "").strip()
        )
        summary = _strip_html(entry.get("summary") or entry.get("description"))
        if title and link:
            articles.append(
                {
                    "title": title,
                    "link": link,
                    "published": published,
                    "publisher": publisher,
                    "summary": summary,
                }
            )
        if len(articles) >= max_articles:
            break
    return articles


def _google_news_rss_url(query):
    return (
        "https://news.google.com/rss/search?q="
        f"{urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    )


@st.cache_data(ttl=43200)
def get_weekly_jurisdiction_news(jurisdiction_name, window_key, df_row=None):
    """Return 1-5 articles for a jurisdiction; window_key buckets the cache per HKT refresh."""
    jurisdiction = str(jurisdiction_name or "").strip()
    row = df_row if isinstance(df_row, dict) else {}
    search_terms = JURISDICTION_ALIASES.get(jurisdiction, jurisdiction)
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)

    # a. Official regulator RSS filtered to the last 7 days
    official_rss = REGULATORY_RSS_FEEDS.get(jurisdiction)
    if official_rss:
        articles = _entries_to_articles(_parse_feed_entries(official_rss), since=cutoff)
        if articles:
            return articles

    # b. Google News RSS anchored to the jurisdiction, restricted to the last 7 days
    weekly_query = (
        f'"{jurisdiction}" ({search_terms}) '
        "(fintech OR stablecoin OR licensing OR regulation OR VASP) when:7d"
    )
    articles = _entries_to_articles(
        _parse_feed_entries(_google_news_rss_url(weekly_query)), since=cutoff
    )
    if articles:
        return articles

    # c. Live RSS fallback: latest live coverage without the 7-day window
    live_query = f"({search_terms}) (fintech OR crypto OR regulation OR policy)"
    articles = _entries_to_articles(_parse_feed_entries(_google_news_rss_url(live_query)))
    if articles:
        return articles

    # Final safety net (never the primary source): static row content
    headline, link = _news_fallback(row)
    link = link if str(link).startswith("http") else ""
    return [{"title": headline, "link": link, "published": "", "publisher": "", "summary": ""}]


def _use_case_scenario(jurisdiction, band):
    """Return (scenario, permitted, not_permitted) for the named jurisdiction."""
    n = str(jurisdiction or "").lower()
    if "hong kong" in n or "hkma" in n or "sfc" in n:
        return (
            "A licensed SFC virtual-asset trading platform (or HKMA stablecoin "
            "sandbox participant) issues an institutional, HKD-pegged settlement "
            "token for professional-investor settlement in Hong Kong.",
            "Onboarding institutional and professional investors under SFC AML "
            "and custody rules, and testing reserve attestations and redemption "
            "flows inside the HKMA stablecoin sandbox.",
            "Offering unapproved yield-bearing stablecoin products, or marketing "
            "unlicensed offshore tokens to Hong Kong retail investors.",
        )
    if "singapore" in n or n.startswith("mas"):
        return (
            "A MAS-licensed Major Payment Institution offering digital payment "
            "token services launches a SGD-pegged settlement token pilot with a "
            "Project Guardian bank partner.",
            "Serving accredited and institutional investors under the Payment "
            "Services Act with MAS-compliant custody, and running tokenised "
            "asset pilots under Project Guardian.",
            "Marketing DPT services to the Singapore retail public, or offering "
            "unapproved leveraged crypto products.",
        )
    if "uae" in n or "dubai" in n or "abu dhabi" in n or "vara" in n or "difc" in n:
        return (
            "A VARA-licensed VASP in Dubai launches a dirham-referenced "
            "settlement token for institutional clients, coordinating with the "
            "ADGM and DIFC regimes.",
            "Operating exchange, custody, and broker-dealer activities under a "
            "full VARA licence for qualified and institutional investors.",
            "Marketing virtual-asset services to the Dubai retail market "
            "without a VARA licence, or issuing unapproved fiat-referenced "
            "tokens outside CBUAE payment-token rules.",
        )
    if "fca" in n or "united kingdom" in n or "hm treasury" in n or "england" in n or "channel islands" in n:
        return (
            "An FCA-registered cryptoasset firm pilots a sterling stablecoin "
            "for wholesale settlement under the FCA / Bank of England regime.",
            "Serving professional clients under FCA registration and the "
            "financial-promotions regime, and testing issuance inside the BoE "
            "and FCA Digital Securities Sandbox.",
            "Promoting cryptoassets to UK retail consumers without an "
            "FCA-approved financial promotion, or offering crypto derivatives "
            "to retail clients.",
        )
    if "sec" in n or "cftc" in n or "nydfs" in n or "new york" in n or "wyoming" in n or "texas" in n or "florida" in n or "united states" in n or "federal" in n:
        return (
            "A federally chartered trust bank or state-licensed money "
            "transmitter launches an institutional tokenised-deposit and "
            "custody offering under SEC/CFTC market-structure rules.",
            "Providing qualified custody for digital-asset securities and "
            "operating registered securities offerings or CFTC-regulated "
            "commodity products.",
            "Offering unregistered securities-like yield products to retail "
            "investors, or commingling customer assets outside "
            "qualified-custody rules.",
        )
    if "mica" in n or "european union" in n or "germany" in n or "france" in n or "lithuania" in n or "malta" in n:
        return (
            "A MiCA-authorised CASP passports an e-money-token issuance and "
            "custody service from its home member state across the EU.",
            "Passporting authorised CASP services EU-wide under MiCA, and "
            "issuing e-money tokens with an EMI licence and full reserve "
            "backing.",
            "Issuing asset-referenced tokens without EBA authorisation, or "
            "serving EU clients from an unauthorised offshore entity through "
            "reverse-solicitation abuse.",
        )
    name = str(jurisdiction or "this jurisdiction").strip() or "this jurisdiction"
    if band == "HIGH":
        return (
            f"A licensed fintech or virtual-asset firm in {name} launches an "
            "institutional tokenised settlement product under the local "
            "supervisory regime.",
            "Operating under the relevant licence or registration, onboarding "
            "institutional clients with full AML/KYC controls, and engaging "
            "the supervisor's sandbox or guidance channels.",
            "Offering unlicensed yield or lending products, or marketing "
            "unapproved offshore tokens to local retail investors.",
        )
    if band == "MID":
        return (
            f"A cross-border payments or digital-asset firm enters {name} "
            "through a supervised pilot while the framework is finalised.",
            "Running regulator-supervised pilots, serving institutional "
            "clients within the licensed perimeter, and pre-filing licence "
            "applications as rules crystallise.",
            "Scaling retail-facing products ahead of final rules, or "
            "operating activities that require a licence not yet granted.",
        )
    return (
        f"An institutional infrastructure provider scopes {name} strictly "
        "for a wholesale or sandbox engagement.",
        "Participating in regulator-run sandboxes or wholesale pilots with "
        "explicit supervisory approval.",
        "Any unlicensed retail-facing offering, or activities the regulator "
        "has explicitly restricted or prohibited.",
    )


def _clean_jurisdiction_name(jurisdiction):
    """Strip parenthetical regulator tags, e.g. 'Hong Kong (SFC / HKMA)' -> 'Hong Kong'."""
    return re.sub(r"\\s*\\([^)]*\\)", "", str(jurisdiction or "")).strip() or str(jurisdiction or "").strip()


def _first_sentences(text, max_sentences=2, max_chars=260):
    """Extract the first factual sentence(s) from raw text, stripped and capped."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return ""
    parts = re.split(r"(?<=[.!?])\\s+", clean)
    picked = ""
    for part in parts:
        candidate = (picked + " " + part).strip()
        if len(candidate) > max_chars:
            break
        picked = candidate
        if picked.count(".") + picked.count("!") + picked.count("?") >= max_sentences:
            break
    return picked


def _gemini_weekly_brief(jurisdiction_name, row, articles):
    """Synthesize the weekly brief with Gemini from RSS summaries; None if unavailable."""
    if genai is None:
        return None
    api_key = ""
    try:
        api_key = str(st.secrets.get("GEMINI_API_KEY", "") or "")
    except Exception:
        api_key = ""
    if not api_key:
        api_key = str(_os.environ.get("GEMINI_API_KEY", "") or "")
    if not api_key:
        return None

    clean_name = _clean_jurisdiction_name(jurisdiction_name)
    framework = str((row or {}).get("framework") or "").strip()
    sources = []
    for idx, article in enumerate(articles[:5], 1):
        sources.append(
            f"[{idx}] {article.get('title', '')}"
            f" — {article.get('publisher', 'Unknown source')}"
            f" ({article.get('published', 'undated')})\\n"
            f"Summary: {article.get('summary', '')}"
        )
    sources_block = "\\n".join(sources) or "No live articles retrieved."

    prompt = (
        "You are a senior fintech regulatory counsel writing a weekly executive brief "
        f"for {clean_name}.\\\n\\\n"
        "Rules:\\\n"
        "- Never use vague boilerplate such as 'offers a comparatively clear "
        "market-access route' or 'compliance expectations are high'.\\\n"
        "- Never quote raw article titles.\\\n"
        "- Every section must cite concrete mechanisms, instruments, or supervisory "
        "developments drawn directly from the RSS summaries and the regulatory "
        "context below.\\\n"
        f"- Refer to the jurisdiction only as '{clean_name}' (never parenthetical tags).\\\n"
        "- Each field is 2-3 sentences maximum of concise executive prose.\\\n"
        "- Return STRICT JSON only, no markdown, with keys: core_changes, "
        "strategic_upside, friction_risks, scenario, permitted, not_permitted.\\\n\\\n"
        f"Regulatory context: {framework or 'Not provided.'}\\\n\\\n"
        f"This week's live sources:\\\n{sources_block}\\\n\\\n"
        "Field definitions:\\\n"
        "- core_changes: the specific regulatory action, consultation, or supervisory "
        "development from this week's summaries and what changed operationally.\\\n"
        "- strategic_upside: the concrete commercial, licensing, or institutional "
        "advantage unlocked for market participants.\\\n"
        "- friction_risks: specific compliance obligations, capital/custody hurdles, "
        "timelines, or enforcement warnings.\\\n"
        "- scenario: realistic 1-2 sentence operational setup naming the entity type, "
        "product, and local regulator.\\\n"
        "- permitted: a concrete action explicitly green-lighted under the current or "
        "proposed framework.\\\n"
        "- not_permitted: a concrete activity explicitly blocked or likely to trigger "
        "enforcement."
    )
    try:
        genai.configure(api_key=api_key)
        model = genai.GenerativeModel("gemini-3.5-flash-lite")
        response = model.generate_content(
            prompt,
            generation_config={"response_mime_type": "application/json"},
        )
        text = str(getattr(response, "text", "") or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(json)?\\s*|\\s*```$", "", text).strip()
        data = json.loads(text)
        keys = ("core_changes", "strategic_upside", "friction_risks",
                "scenario", "permitted", "not_permitted")
        if all(str(data.get(k) or "").strip() for k in keys):
            return {k: str(data[k]).strip() for k in keys}
    except Exception:
        return None
    return None


def build_regional_brief(jurisdiction, df_row, articles):
    """Derive the structured executive brief from row data and live RSS summaries."""
    row = df_row if isinstance(df_row, dict) else {}
    clean_name = _clean_jurisdiction_name(jurisdiction)
    framework = str(row.get("framework") or "").strip().rstrip(".") or (
        "The prevailing fintech regulatory framework continues to evolve"
    )
    try:
        score = float(row.get("score"))
    except (TypeError, ValueError):
        score = None
    try:
        band = regional_rating_band(score) if score is not None else None
    except Exception:
        band = None

    gemini_brief = _gemini_weekly_brief(jurisdiction, row, articles)
    if gemini_brief:
        return gemini_brief

    summaries = [a for a in articles if str(a.get("summary") or "").strip()]
    lead_fact = _first_sentences(summaries[0]["summary"]) if summaries else ""
    second_fact = _first_sentences(summaries[1]["summary"], max_sentences=1) if len(summaries) > 1 else ""

    if lead_fact:
        core_changes = f"{lead_fact} {framework}.".replace("..", ".")
    else:
        core_changes = (
            f"{framework}. No new supervisory publications surfaced in the "
            f"seven-day window for {clean_name}, so the standing framework above "
            "remains the operative baseline."
        )
    if second_fact:
        core_changes = f"{core_changes} {second_fact}"

    if band == "HIGH":
        strategic_upside = (
            f"Licensed institutions in {clean_name} can build on this week's "
            "developments to expand supervised digital-asset, tokenisation, and "
            "payment activity under the existing licensing regime, with the "
            "regulator actively publishing guidance that de-risks product launches."
        )
        friction_risks = (
            "The binding constraints are licensing timelines, capital and custody "
            "standards, and supervisory scrutiny; obligations can tighten with "
            "limited transition windows as new guidance or rules take effect."
        )
    elif band == "MID":
        strategic_upside = (
            f"Early movers in {clean_name} can secure licensing or sandbox "
            "positioning before the framework fully matures, converting this "
            "week's supervisory signals into first-mover institutional mandates."
        )
        friction_risks = (
            "Framework ambiguity, phased implementation, and overlapping "
            "supervisory mandates create concrete compliance friction, and "
            "enforcement posture can shift before final rules land."
        )
    else:
        strategic_upside = (
            f"Practical upside in {clean_name} is concentrated in supervised "
            "niches — institutional infrastructure, wholesale pilots, and "
            "regulator-led sandbox programmes — where early engagement can shape "
            "forthcoming rules."
        )
        friction_risks = (
            "Material regulatory or market-access friction applies: restrictions, "
            "enforcement exposure, or outright prohibitions constrain "
            "retail-facing activity and raise non-compliance risk."
        )

    scenario, permitted, not_permitted = _use_case_scenario(jurisdiction, band)

    return {
        "core_changes": core_changes,
        "strategic_upside": strategic_upside,
        "friction_risks": friction_risks,
        "scenario": scenario,
        "permitted": permitted,
        "not_permitted": not_permitted,
    }


@st.cache_data(ttl=43200)
def synthesize_weekly_brief(jurisdiction_name, window_key, news_items, x_items, df_row=None):
    """Cached weekly brief synthesis; window_key buckets the cache per HKT refresh.

    Delegates to Gemini (gemini-3.5-flash-lite) when GEMINI_API_KEY is
    configured, otherwise falls back to the deterministic rule-based brief.
    """
    articles = list(news_items or []) + list(x_items or [])
    return build_regional_brief(jurisdiction_name, df_row, articles)


# Public aliases so sidebar controls can clear the cache via globals()
get_weekly_regional_news = get_weekly_jurisdiction_news
synthesize_weekly_brief_cache = synthesize_weekly_brief


PDF_WATERMARK_TEXT = "COMPILED FROM GLOBAL FINTECH POLICY DASHBOARD"
PDF_FOOTER_PREFIX = (
    "Derived and compiled from Global Fintech Policy Dashboard | "
    "Author: Melizza Anievas | "
)
PDF_LINKEDIN_URL = "https://www.linkedin.com/in/melizza-anievas"


def _latin1_safe(text):
    """Sanitize Unicode text to the fpdf2 core-font charset (cp1252 superset of latin-1)."""
    if text is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(text))
    return normalized.encode("cp1252", "replace").decode("cp1252")


if FPDF is not None:

    class RegionalBriefPDF(FPDF):
        """Multi-page PDF that stamps a watermark and running footer on every page."""

        def header(self):
            self.set_font("helvetica", "B", 24)
            self.set_text_color(238, 242, 246)
            try:
                with self.rotation(35, 35, 155):
                    self.set_xy(35, 155)
                    self.cell(0, 10, _latin1_safe(PDF_WATERMARK_TEXT))
            except Exception:
                self.set_xy(35, 155)
                self.cell(0, 10, _latin1_safe(PDF_WATERMARK_TEXT))
            self.set_text_color(0, 0, 0)
            self.set_xy(self.l_margin, self.t_margin)

        def footer(self):
            self.set_y(-15)
            self.set_x(self.l_margin)
            self.set_font("helvetica", "I", 7)
            self.set_text_color(100, 100, 100)
            self.write(4, _latin1_safe(PDF_FOOTER_PREFIX))
            self.set_text_color(37, 99, 235)
            self.write(4, PDF_LINKEDIN_URL, link=PDF_LINKEDIN_URL)

else:
    RegionalBriefPDF = None


def _pdf_callout(pdf, heading, body, fill_rgb, border_rgb, title_rgb):
    """Render one bordered, filled callout box (heading band + body)."""
    pdf.set_fill_color(*fill_rgb)
    pdf.set_draw_color(*border_rgb)
    pdf.set_font("helvetica", "B", 11)
    pdf.set_text_color(*title_rgb)
    pdf.multi_cell(
        0, 7, _latin1_safe(heading),
        border="LTR", fill=True, new_x="LMARGIN", new_y="NEXT",
    )
    pdf.set_font("helvetica", "", 10)
    pdf.set_text_color(51, 65, 85)
    pdf.multi_cell(
        0, 5, _latin1_safe(body),
        border="LBR", fill=True, new_x="LMARGIN", new_y="NEXT",
    )
    pdf.ln(3)


def build_regional_brief_pdf(jurisdiction, df_row, articles, brief, review_date):
    """Render the weekly regional brief as a watermarked, multi-page PDF."""
    if RegionalBriefPDF is None:
        return None
    try:
        pdf = RegionalBriefPDF(orientation="P", unit="mm", format="A4")
        pdf.core_fonts_encoding = "cp1252"
        pdf.set_margins(15, 15, 15)
        pdf.set_auto_page_break(auto=True, margin=22)
        pdf.add_page()

        pdf.set_text_color(15, 23, 42)
        pdf.set_font("helvetica", "B", 16)
        pdf.multi_cell(
            0, 8, _latin1_safe(f"Weekly Regional Fintech Brief: {jurisdiction}"),
            new_x="LMARGIN", new_y="NEXT",
        )
        pdf.set_font("helvetica", "", 10)
        pdf.set_text_color(71, 85, 105)
        pdf.multi_cell(
            0, 5, _latin1_safe(f"Reviewed {review_date} | 7-day live RSS briefing"),
            new_x="LMARGIN", new_y="NEXT",
        )
        pdf.ln(3)

        pdf.set_font("helvetica", "B", 11)
        pdf.set_text_color(15, 23, 42)
        pdf.multi_cell(0, 6, _latin1_safe("Live RSS Sources"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("helvetica", "", 9)
        for article in articles:
            published = str(article.get("published") or "").strip()
            publisher = str(article.get("publisher") or "").strip()
            meta = " · ".join(tag for tag in (published, publisher) if tag)
            line = f"• {article.get('title')}"
            if meta:
                line += f" ({meta})"
            link = str(article.get("link") or "").strip()
            pdf.set_text_color(37, 99, 235)
            pdf.multi_cell(
                0, 5, _latin1_safe(line),
                link=link if link.startswith("http") else None,
                new_x="LMARGIN", new_y="NEXT",
            )
        pdf.ln(2)

        for heading, body, fill_rgb, border_rgb, title_rgb in (
            ("Core Regulatory Changes", brief["core_changes"],
             (241, 245, 249), (226, 232, 240), (15, 23, 42)),
            ("Strategic Upside", brief["strategic_upside"],
             (240, 253, 244), (187, 247, 208), (22, 101, 52)),
            ("Key Friction & Regulatory Risks", brief["friction_risks"],
             (254, 242, 242), (254, 202, 202), (153, 27, 27)),
        ):
            _pdf_callout(pdf, heading, body, fill_rgb, border_rgb, title_rgb)

        # Applied Boundary Test: scenario band, then two-column permitted/prohibited split
        fill_rgb, border_rgb, title_rgb = (238, 242, 255), (199, 210, 254), (55, 48, 163)
        pdf.set_fill_color(*fill_rgb)
        pdf.set_draw_color(*border_rgb)
        pdf.set_font("helvetica", "B", 11)
        pdf.set_text_color(*title_rgb)
        pdf.multi_cell(
            0, 7, _latin1_safe("Applied Boundary Test: Permitted vs. Prohibited"),
            border="LTR", fill=True, new_x="LMARGIN", new_y="NEXT",
        )
        pdf.set_font("helvetica", "", 10)
        pdf.set_text_color(51, 65, 85)
        pdf.multi_cell(
            0, 5, _latin1_safe(f"Scenario: {brief['scenario']}"),
            border="LR", fill=True, new_x="LMARGIN", new_y="NEXT",
        )

        col_w = (pdf.w - pdf.l_margin - pdf.r_margin) / 2
        y_top = pdf.get_y()

        def _boundary_column(x_pos, heading, body, heading_rgb):
            pdf.set_xy(x_pos, y_top)
            pdf.set_font("helvetica", "B", 10)
            pdf.set_text_color(*heading_rgb)
            pdf.multi_cell(
                col_w, 6, _latin1_safe(heading),
                border="LR", fill=True, new_x="LMARGIN", new_y="NEXT",
            )
            pdf.set_x(x_pos)
            pdf.set_font("helvetica", "", 9)
            pdf.set_text_color(51, 65, 85)
            pdf.multi_cell(
                col_w, 5, _latin1_safe(body),
                border="LBR", fill=True, new_x="LMARGIN", new_y="NEXT",
            )
            return pdf.get_y()

        left_y = _boundary_column(
            pdf.l_margin, "Permitted (Green Light)", brief["permitted"], (22, 101, 52)
        )
        right_y = _boundary_column(
            pdf.l_margin + col_w, "Not Permitted (Red Line)", brief["not_permitted"], (153, 27, 27)
        )
        pdf.set_y(max(left_y, right_y))
        pdf.ln(3)

        return bytes(pdf.output())
    except Exception:
        return None
'''

WEEKLY_BRIEF_CSS_INJECT = '''st.markdown("""
<style>
.brief-insight-card { width:100%; box-sizing:border-box; background:#F1F5F9; border:1px solid #E2E8F0; border-left:4px solid #0284C7; border-radius:10px; padding:16px 20px; margin-bottom:12px; }
.brief-grid-2col { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:12px; }
.brief-opp-card { background:#F0FDF4; border:1px solid #BBF7D0; border-radius:10px; padding:16px; }
.brief-risk-card { background:#FEF2F2; border:1px solid #FECACA; border-radius:10px; padding:16px; }
.brief-usecase-card { width:100%; box-sizing:border-box; background:#EEF2FF; border:1px solid #C7D2FE; border-radius:10px; padding:16px 20px; margin-bottom:14px; }
.brief-card-title { font-weight:700; font-size:0.95rem; margin-bottom:6px; }
.brief-insight-card .brief-card-title { color:#0F172A; }
.brief-opp-card .brief-card-title { color:#166534; }
.brief-risk-card .brief-card-title { color:#991B1B; }
.brief-usecase-card .brief-card-title { color:#3730A3; }
.brief-card-body { color:#334155; font-size:0.9rem; line-height:1.55; }
@media (max-width: 768px) {
    .brief-grid-2col { grid-template-columns:1fr; }
}
</style>
""", unsafe_allow_html=True)
'''
UPDATED_EXECUTIVE_CSS = """.executive-banner { width:100%; box-sizing:border-box; background:#FFFFFF; border:1px solid #E2E8F0; border-radius:12px; padding:16px; margin:0 0 16px 0; box-shadow:0 10px 24px rgba(15,23,42,0.06); }
.executive-kicker { color:#6366F1; font-size:0.68rem; letter-spacing:0.1em; text-transform:uppercase; font-weight:800; margin-bottom:8px; }
.executive-credentials { color:#475569; font-size:0.88rem; line-height:1.45; font-weight:500; }
.executive-credentials .name { display:block; color:#0F172A; font-size:1.1rem; font-weight:800; margin-bottom:4px; }
.executive-credentials .role { color:#475569; }
.executive-org { color:#475569; font-size:0.88rem; font-weight:600; margin-top:6px; }
.executive-links { display:flex; flex-direction:column; align-items:stretch; gap:10px; margin-top:14px; }
.executive-cta { width:100%; min-height:44px; display:flex; align-items:center; justify-content:center; text-align:center; box-sizing:border-box; background:linear-gradient(135deg, #6366F1 0%, #4F46E5 100%); color:#FFFFFF !important; border:1px solid #6366F1; border-radius:10px; padding:10px 14px; font-size:0.84rem; font-weight:700; text-decoration:none !important; letter-spacing:0.01em; }
.executive-cta.substack { background:#FFFFFF; color:#0F172A !important; border-color:#E2E8F0; }
.executive-cta:hover { background:linear-gradient(135deg, #5B5FEF 0%, #4338CA 100%); color:#FFFFFF !important; }
.executive-cta.substack:hover { background:#F8FAFC; color:#0F172A !important; }"""
UPDATED_EXECUTIVE_MOBILE_CSS = """@media (max-width: 600px) {
    .executive-banner { padding:14px; }
    .executive-credentials { font-size:0.84rem; }
    .executive-credentials .name { font-size:1rem; }
    .executive-org { font-size:0.82rem; }
    .executive-cta { width:100%; text-align:center; }
}"""
UPDATED_MAIN_HEADER = '''# ── Header ────────────────────────────────────────────────────────────────────
st.title("Web3 Global Regulatory & Macroeconomic Intelligence Matrix")
'''
SIDEBAR_EXECUTIVE_GUARD = '<div class="executive-kicker">Executive Leadership</div>'
UPDATED_SIDEBAR_EXECUTIVE_BLOCK = """st.sidebar.markdown(\"\"\"
<div class="executive-banner">
  <div class="executive-kicker">Executive Leadership</div>
  <div class="executive-credentials">
    <span class="name">Melizza Anievas, LLB</span>
    <span class="role">Global FinTech Policy &amp; Geopolitical Macro Advisor | Co-Founder, Women in Web3 Hong Kong</span>
  </div>
  <div class="executive-links">
    <a class="executive-cta" href="https://www.linkedin.com/in/melizza-anievas/" target="_blank" rel="noopener noreferrer" aria-label="Book Strategic Consulting">📅 Book Strategic Consulting</a>
    <a class="executive-cta substack" href="https://ruleofinnovation.substack.com/" target="_blank" rel="noopener noreferrer" aria-label="Substack: Rule of Innovation">📩 Substack: Rule of Innovation</a>
  </div>
</div>
\"\"\", unsafe_allow_html=True)"""


def patch_app_source(source):
    """Inject dynamic jurisdiction news lookup into the known-good dashboard source."""
    def replace_if_present(current_source, old, new):
        if old in current_source:
            return current_source.replace(old, new, 1)
        return current_source

    def insert_before_pattern(current_source, pattern, prefix):
        updated_source, replacements = re.subn(
            pattern,
            lambda match: f"{prefix}\n{match.group(0)}",
            current_source,
            count=1,
            flags=re.MULTILINE,
        )
        return updated_source, replacements

    if "import feedparser" not in source:
        source = source.replace(
            "from urllib.parse import quote",
            "from urllib.parse import quote\nimport urllib.parse\n\ntry:\n    import feedparser\nexcept ImportError:\n    feedparser = None",
            1,
        )

    marker = "# One current, jurisdiction-matched update per featured jurisdiction."
    if marker in source and "def get_weekly_jurisdiction_news" not in source:
        source = source.replace(marker, DYNAMIC_NEWS_PATCH + "\n" + marker, 1)

    brief_css_anchor = 'st.subheader("🌍 Regional Fintech Intelligence")'
    if brief_css_anchor in source and "brief-insight-card" not in source:
        source = source.replace(
            brief_css_anchor,
            WEEKLY_BRIEF_CSS_INJECT + "\n" + brief_css_anchor,
            1,
        )

    legacy_executive_css = """.executive-banner { width:100%; box-sizing:border-box; background:#0B1B35; border:1px solid #D4AF37; border-left:6px solid #D4AF37; border-radius:4px; padding:20px 22px 22px 22px; margin:0 0 8px 0; box-shadow:0 8px 20px rgba(7,20,42,0.18); }
.executive-banner .executive-title { color:#F8FAFC !important; font-size:clamp(1.65rem,3vw,2.55rem); line-height:1.12; font-weight:850; letter-spacing:-0.02em; margin:0 0 18px 0; }
.executive-kicker { color:#E7C75F; font-size:0.7rem; letter-spacing:0.13em; text-transform:uppercase; font-weight:800; margin-bottom:8px; }
.executive-credentials { color:#F8FAFC; font-size:1.08rem; line-height:1.45; font-weight:800; }
.executive-credentials .name { color:#FFFFFF; }
.executive-credentials .role { color:#E7C75F; }
.executive-org { color:#CBD5E1; font-size:0.9rem; font-weight:600; margin-top:5px; }
.executive-links { display:flex; justify-content:center; align-items:stretch; gap:12px; margin-top:16px; }
.executive-cta { flex:1 1 0; min-height:44px; display:flex; align-items:center; justify-content:center; text-align:center; box-sizing:border-box; background:#D4AF37; color:#07142A !important; border:1px solid #F3D675; border-radius:3px; padding:9px 14px; font-size:0.82rem; font-weight:800; text-decoration:none !important; letter-spacing:0.01em; }
.executive-cta.substack { background:#F8FAFC; color:#0B1B35 !important; border-color:#CBD5E1; }
.executive-cta:hover { background:#F3D675; color:#07142A !important; }
.executive-cta.substack:hover { background:#FFFFFF; }"""
    source = replace_if_present(source, legacy_executive_css, UPDATED_EXECUTIVE_CSS)

    legacy_mobile_css = """@media (max-width: 600px) {
    .executive-banner { padding:17px 17px 19px 17px; }
    .executive-banner .executive-title { font-size:1.58rem; margin-bottom:16px; }
    .executive-credentials { font-size:0.98rem; }
    .executive-org { font-size:0.84rem; }
    .executive-links { flex-direction:column; gap:10px; }
    .executive-cta { width:100%; text-align:center; }
}"""
    source = replace_if_present(source, legacy_mobile_css, UPDATED_EXECUTIVE_MOBILE_CSS)

    legacy_header = '''# ── Header ────────────────────────────────────────────────────────────────────
_, col_title = st.columns([1, 6])
with col_title:
    st.markdown("""
<div class="executive-banner">
  <h1 class="executive-title">Web3 Global Regulatory &amp; Macroeconomic Intelligence Matrix</h1>
  <div class="executive-kicker">Executive Research Leadership</div>
  <div class="executive-credentials">
    PRINCIPAL RESEARCHER:
    <span class="name">Melizza Anievas, LLB</span>
    <span class="role">| Global FinTech Regulation &amp; Geopolitical Macro Strategy Advisor</span>
  </div>
  <div class="executive-org">Co-Founder, Women in Web3 Hong Kong</div>
  <div class="executive-links">
    <a class="executive-cta" href="https://www.linkedin.com/in/melizza-anievas/" target="_blank" rel="noopener noreferrer">💼 Book Strategic Consulting</a>
    <a class="executive-cta substack" href="https://ruleofinnovation.substack.com/" target="_blank" rel="noopener noreferrer">✍️ Read &amp; Subscribe: Rule of Innovation Substack</a>
  </div>
</div>
""", unsafe_allow_html=True)
'''
    source = replace_if_present(source, legacy_header, UPDATED_MAIN_HEADER)

    if SIDEBAR_EXECUTIVE_GUARD not in source:
        source, sidebar_insertions = insert_before_pattern(
            source,
            r"""^\s*with\s+st\.sidebar\.expander\(\s*['"]🔎 Filter Intelligence['"]\s*,\s*expanded\s*=\s*True\s*\)\s*:$""",
            f'{UPDATED_SIDEBAR_EXECUTIVE_BLOCK}\nst.sidebar.header("🎛️ Dashboard Controls")',
        )
        if sidebar_insertions == 0:
            raise RuntimeError("Could not locate the sidebar filter block to prepend the executive header")

    if "Force Refresh News" not in source:
        source, refresh_insertions = insert_before_pattern(
            source,
            r"""^\s*with\s+st\.sidebar\.expander\(\s*['"]🔎 Filter Intelligence['"]\s*,\s*expanded\s*=\s*True\s*\)\s*:$""",
            """st.sidebar.caption(
    "News briefings refresh automatically at 08:30 and 17:30 Hong Kong Time."
)
if st.sidebar.button(
    "🔄 Force Refresh News",
    help="Clear the cached RSS news and weekly brief synthesis, then reload now.",
):
    for _cached_fn_name in (
        "get_weekly_jurisdiction_news",
        "get_weekly_regional_news",
        "synthesize_weekly_brief",
        "synthesize_weekly_brief_cache",
    ):
        _cached_fn = globals().get(_cached_fn_name)
        if hasattr(_cached_fn, "clear"):
            _cached_fn.clear()
    st.rerun()""",
        )
        if refresh_insertions == 0:
            raise RuntimeError("Could not locate the sidebar filter block to prepend the refresh control")

    legacy_render = '''            regional_news_title, regional_news_url = jurisdiction_update(jur["name"])
            update_link = (
                f"[{regional_news_title}]({regional_news_url})"
                if regional_news_url
                else regional_news_title
            )
            st.markdown(
                f"- **Latest regional fintech update — reviewed {regional_review_date}:** "
                f"{update_link}"
            )'''
    dynamic_render = '''            refresh_window_key, refresh_window_label, refresh_timestamp = get_refresh_window_key()
            weekly_items = get_weekly_jurisdiction_news(jur["name"], refresh_window_key, jur)
            regional_brief = synthesize_weekly_brief(
                jur["name"], refresh_window_key, weekly_items, [], jur
            )
            publisher_pills = []
            seen_publishers = set()
            for weekly_article in weekly_items:
                publisher_name = str(weekly_article.get("publisher") or "").strip()
                article_link = str(weekly_article.get("link") or "").strip()
                if not publisher_name or publisher_name in seen_publishers:
                    continue
                seen_publishers.add(publisher_name)
                if article_link.startswith("http"):
                    publisher_pills.append(f"[{publisher_name} ↗]({article_link})")
                else:
                    publisher_pills.append(publisher_name)
                if len(publisher_pills) >= 3:
                    break
            pills_suffix = " · " + " ".join(publisher_pills) if publisher_pills else ""
            st.markdown(
                f"**Latest regional fintech update — reviewed {regional_review_date}** "
                f"· {refresh_window_label}{pills_suffix}"
            )
            with st.expander(
                f"📰 Live Weekly Sources ({len(weekly_items)} verified links)",
                expanded=False,
            ):
                for weekly_article in weekly_items:
                    article_link = str(weekly_article.get("link") or "").strip()
                    meta_tags = [
                        tag
                        for tag in (
                            str(weekly_article.get("published") or "").strip(),
                            str(weekly_article.get("publisher") or "").strip(),
                        )
                        if tag
                    ]
                    meta_suffix = f" · {' · '.join(meta_tags)}" if meta_tags else ""
                    if article_link.startswith("http"):
                        st.markdown(
                            f"- [{weekly_article['title']}]({article_link}){meta_suffix}"
                        )
                    else:
                        st.markdown(f"- {weekly_article['title']}{meta_suffix}")
            st.markdown(
                f"<div class='brief-insight-card'>"
                f"<div class='brief-card-title'>📋 Core Regulatory Changes</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['core_changes'])}</div>"
                f"</div>"
                f"<div class='brief-grid-2col'>"
                f"<div class='brief-opp-card'>"
                f"<div class='brief-card-title'>🚀 Strategic Upside</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['strategic_upside'])}</div>"
                f"</div>"
                f"<div class='brief-risk-card'>"
                f"<div class='brief-card-title'>⚠️ Key Friction &amp; Regulatory Risks</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['friction_risks'])}</div>"
                f"</div>"
                f"</div>"
                f"<div class='brief-usecase-card'>"
                f"<div class='brief-card-title'>⚖️ Applied Boundary Test: Permitted vs. Prohibited</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['scenario'])}</div>"
                f"<div class='brief-grid-2col' style='margin-top:10px;margin-bottom:0'>"
                f"<div class='brief-opp-card'>"
                f"<div class='brief-card-title'>✅ Permitted (Green Light)</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['permitted'])}</div>"
                f"</div>"
                f"<div class='brief-risk-card'>"
                f"<div class='brief-card-title'>🚫 Not Permitted (Red Line)</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['not_permitted'])}</div>"
                f"</div>"
                f"</div>"
                f"</div>",
                unsafe_allow_html=True,
            )
            weekly_pdf_bytes = build_regional_brief_pdf(
                jur["name"], jur, weekly_items, regional_brief, regional_review_date
            )
            if weekly_pdf_bytes:
                pdf_slug = re.sub(r"[^A-Za-z0-9]+", "_", jur["name"]).strip("_") or "region"
                st.download_button(
                    label="📄 Download Weekly Region Brief (PDF)",
                    data=weekly_pdf_bytes,
                    file_name=f"{pdf_slug}_weekly_brief.pdf",
                    mime="application/pdf",
                    key=f"weekly_brief_pdf_{region_key}_{pdf_slug}",
                )'''
    if legacy_render in source:
        source = source.replace(legacy_render, dynamic_render, 1)
    elif "get_weekly_jurisdiction_news(jur[\"name\"], jur)" not in source:
        raise RuntimeError("Could not locate the regional update render block to replace")

    return source


def ensure_cgi_compat():
    """Preload a local `cgi` compatibility module when stdlib `cgi` is unavailable."""
    try:
        import cgi  # noqa: F401
        return
    except ImportError:
        pass

    shim_path = Path(__file__).with_name("cgi.py")
    if not shim_path.exists():
        return

    spec = importlib.util.spec_from_file_location("cgi", shim_path)
    if spec is None or spec.loader is None:
        return

    module = importlib.util.module_from_spec(spec)
    sys.modules["cgi"] = module
    spec.loader.exec_module(module)


def load_known_good_main():
    """Load the known-good dashboard source and apply the dynamic RSS refactor."""
    ensure_cgi_compat()
    urls = [GOOD_MAIN_URL, FALLBACK_MAIN_URL]
    last_error = None

    for url in urls:
        try:
            response = requests.get(
                url,
                timeout=30,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            response.raise_for_status()
            source = response.text
            if not source.strip():
                raise ValueError("Downloaded source is empty")
            source = patch_app_source(source)
            namespace = {"__name__": "__main__", "__file__": __file__}
            exec(compile(source, str(__file__), "exec"), namespace, namespace)
            return
        except Exception as exc:
            last_error = exc

    raise RuntimeError(
        "Failed to load the known-good main.py from git history. "
        f"Tried: {urls}. Last error: {last_error}"
    )


if __name__ == "__main__":
    try:
        load_known_good_main()
    except Exception:
        traceback.print_exc()
        print(
            "\nStreamlit app startup failed because the known-good app source could not "
            "be fetched or patched. Restore the repository source manually and redeploy."
        )
        raise
