"""Live weekly RSS, executive brief synthesis, and watermarked PDF export."""

from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.parse
from datetime import datetime, timedelta, timezone
from datetime import time as dt_time

import requests
import streamlit as st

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
            f"{bucket_date}-PM",
            "End-of-Day Briefing (17:30 HKT)",
            now.strftime("%d %b %Y %H:%M HKT"),
        )
    if current < dt_time(17, 30):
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


def _entry_datetime(entry):
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    try:
        return datetime(*parsed[:6], tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _google_news_rss_url(query):
    return (
        "https://news.google.com/rss/search?q="
        f"{urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    )


def _fetch_rss_entries(rss_url, max_age_days=None, limit=5):
    """Fetch RSS entries as {title, publisher, link, published, summary} dicts."""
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

    cutoff = None
    if max_age_days is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)

    articles = []
    for entry in entries:
        published_dt = _entry_datetime(entry)
        if cutoff is not None and (published_dt is None or published_dt < cutoff):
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
                    "publisher": publisher,
                    "link": link,
                    "published": published,
                    "summary": summary,
                }
            )
        if len(articles) >= limit:
            break
    return articles


@st.cache_data(ttl=43200)
def get_weekly_jurisdiction_news(jurisdiction_name, window_key):
    """3-tier live weekly RSS. Never falls back to static Airtable text."""
    jurisdiction = str(jurisdiction_name or "").strip()
    search_terms = JURISDICTION_ALIASES.get(jurisdiction, jurisdiction)

    official_rss = REGULATORY_RSS_FEEDS.get(jurisdiction)
    if official_rss:
        items = _fetch_rss_entries(official_rss, max_age_days=7, limit=5)
        if items:
            return items, "Official Regulator RSS (Last 7 Days)"

    weekly_query = (
        f'"{jurisdiction}" ({search_terms}) '
        "(fintech OR stablecoin OR crypto OR licensing OR regulation OR VASP) when:7d"
    )
    items = _fetch_rss_entries(
        _google_news_rss_url(weekly_query), max_age_days=7, limit=5
    )
    if items:
        return items, "Weekly Regional News (Last 7 Days)"

    live_query = (
        f"({search_terms}) (fintech OR crypto OR digital asset OR regulation OR policy)"
    )
    items = _fetch_rss_entries(
        _google_news_rss_url(live_query), max_age_days=None, limit=5
    )
    return items, "Latest Live Regional Feed"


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
            "A licensed SFC virtual-asset trading platform or HKMA stablecoin "
            "sandbox participant issues an institutional HKD-pegged settlement token.",
            "Onboarding professional investors under SFC AML/custody rules and testing "
            "reserve attestations in the HKMA sandbox.",
            "Offering unapproved yield-bearing stablecoins or marketing unlicensed "
            "offshore tokens to Hong Kong retail investors.",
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


def _gemini_weekly_brief(jurisdiction_name, row, articles):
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
    sources = []
    for idx, article in enumerate(articles[:5], 1):
        sources.append(
            "[{0}] {1} — {2} ({3})\nSummary: {4}".format(
                idx,
                article.get("title", ""),
                article.get("publisher") or "Unknown source",
                article.get("published") or "undated",
                article.get("summary", ""),
            )
        )
    sources_block = "\n".join(sources) or "No live articles retrieved."
    prompt = (
        "You are a senior fintech regulatory counsel writing a weekly executive brief "
        "for {name}.\n\n"
        "Rules:\n"
        "- Never use vague boilerplate such as 'offers a comparatively clear "
        "market-access route' or 'compliance expectations are high'.\n"
        "- Never quote raw article titles.\n"
        "- Every section must cite concrete mechanisms, instruments, or supervisory "
        "developments drawn from the RSS summaries and regulatory context.\n"
        "- Refer to the jurisdiction only as '{name}'.\n"
        "- Each field is 2-3 sentences maximum.\n"
        "- Return STRICT JSON only with keys: core_shift, strategic_upside, "
        "friction_risks, scenario, permitted, not_permitted.\n\n"
        "Regulatory context: {framework}\n\n"
        "This week's live sources:\n{sources}\n\n"
        "Field definitions:\n"
        "- core_shift: specific regulatory action or supervisory development.\n"
        "- strategic_upside: concrete commercial, licensing, or institutional advantage.\n"
        "- friction_risks: specific obligations, capital/custody hurdles, or enforcement.\n"
        "- scenario: 1-2 sentence operational setup naming entity, product, regulator.\n"
        "- permitted: concrete activity explicitly green-lighted.\n"
        "- not_permitted: concrete activity blocked or triggering enforcement."
    ).format(name=clean_name, framework=framework or "Not provided.", sources=sources_block)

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
        keys = (
            "core_shift",
            "strategic_upside",
            "friction_risks",
            "scenario",
            "permitted",
            "not_permitted",
        )
        if all(str(data.get(k) or "").strip() for k in keys):
            return {k: str(data[k]).strip() for k in keys}
    except Exception:
        return None
    return None


def _fallback_brief(jurisdiction, df_row, articles):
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
    if lead:
        core_shift = lead
        if framework:
            core_shift = f"{lead} {framework}."
        if second:
            core_shift = f"{core_shift} {second}"
    elif framework:
        core_shift = (
            f"{framework}. No new supervisory publications surfaced in the seven-day "
            f"window for {clean_name}."
        )
    else:
        core_shift = (
            f"No live RSS summaries were retrieved for {clean_name} in this briefing "
            "window; monitor the official supervisor feed for the next cycle."
        )

    if lead:
        strategic_upside = (
            f"Market participants in {clean_name} can use this week's supervisory "
            "publication to time licence applications, sandbox filings, or institutional "
            "product launches against the stated instrument."
        )
        friction_risks = (
            "Binding constraints are the capital, custody, AML, and timeline conditions "
            "stated in the live coverage; delayed filings or incomplete reserve evidence "
            "can freeze onboarding."
        )
    else:
        strategic_upside = (
            f"Until a fresh supervisory publication lands, licensed firms in {clean_name} "
            "should treat the standing framework as the only authorised perimeter."
        )
        friction_risks = (
            "Absence of a fresh 7-day notice does not relax existing licensing, capital, "
            "or custody obligations; unlicensed retail distribution remains high-risk."
        )

    scenario, permitted, not_permitted = _use_case_scenario(jurisdiction)
    return {
        "core_shift": core_shift,
        "strategic_upside": strategic_upside,
        "friction_risks": friction_risks,
        "scenario": scenario,
        "permitted": permitted,
        "not_permitted": not_permitted,
    }


@st.cache_data(ttl=43200)
def synthesize_weekly_brief(jurisdiction_name, window_key, news_items, df_row=None):
    """Gemini synthesis with fact-extractive fallback. window_key buckets the cache."""
    articles = list(news_items or [])
    row = df_row if isinstance(df_row, dict) else {}
    gemini_brief = _gemini_weekly_brief(jurisdiction_name, row, articles)
    if gemini_brief:
        return gemini_brief
    return _fallback_brief(jurisdiction_name, row, articles)


def _latin1_safe(text):
    if text is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(text))
    return normalized.encode("cp1252", "replace").decode("cp1252")


if FPDF is not None:

    class RegionalBriefPDF(FPDF):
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


def build_regional_brief_pdf(jurisdiction, df_row, articles, brief, review_date, tier_label=""):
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
        subtitle = f"Reviewed {review_date}"
        if tier_label:
            subtitle += f" | {tier_label}"
        pdf.multi_cell(0, 5, _latin1_safe(subtitle), new_x="LMARGIN", new_y="NEXT")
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
            ("Core Regulatory Shift", brief["core_shift"],
             (241, 245, 249), (226, 232, 240), (15, 23, 42)),
            ("Strategic Upside", brief["strategic_upside"],
             (240, 253, 244), (187, 247, 208), (22, 101, 52)),
            ("Key Friction & Regulatory Risks", brief["friction_risks"],
             (254, 242, 242), (254, 202, 202), (153, 27, 27)),
        ):
            _pdf_callout(pdf, heading, body, fill_rgb, border_rgb, title_rgb)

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
            0, 5, _latin1_safe("Scenario: " + brief["scenario"]),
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
        return bytes(pdf.output())
    except Exception:
        return None
