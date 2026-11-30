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
from datetime import timezone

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


def _entries_to_articles(entries, max_articles=5, since=None):
    """Normalize RSS entries to article dicts, optionally filtered to a cutoff."""
    articles = []
    for entry in entries:
        published_dt = _entry_datetime(entry)
        if since is not None:
            if published_dt is None or published_dt < since:
                continue
        title = str(entry.get("title") or "").strip()
        link = str(entry.get("link") or "").strip()
        published = (
            published_dt.strftime("%d %b %Y")
            if published_dt
            else str(entry.get("published") or entry.get("updated") or "").strip()
        )
        if title and link:
            articles.append({"title": title, "link": link, "published": published})
        if len(articles) >= max_articles:
            break
    return articles


def _google_news_rss_url(query):
    return (
        "https://news.google.com/rss/search?q="
        f"{urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
    )


@st.cache_data(ttl=3600)
def get_weekly_jurisdiction_news(jurisdiction_name, df_row=None):
    """Return 1-5 articles for a jurisdiction, prioritising the last 7 days of live RSS."""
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

    # b. Google News RSS with jurisdiction aliases, restricted to the last 7 days
    weekly_query = f"({search_terms}) (fintech OR crypto OR digital asset OR regulation) when:7d"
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
    return [{"title": headline, "link": link, "published": ""}]


def build_regional_brief(jurisdiction, df_row, articles):
    """Derive the structured 4-part brief from row data and live RSS takeaways."""
    row = df_row if isinstance(df_row, dict) else {}
    name = str(jurisdiction or "this jurisdiction").strip() or "this jurisdiction"
    framework = str(row.get("framework") or "").strip() or (
        "the prevailing fintech regulatory framework continues to evolve"
    )
    try:
        score = float(row.get("score"))
    except (TypeError, ValueError):
        score = None
    try:
        band = regional_rating_band(score) if score is not None else None
    except Exception:
        band = None

    headlines = [str(a.get("title") or "").strip() for a in articles if a.get("title")]
    top_headline = headlines[0] if headlines else "no live headlines were retrieved this week"
    supporting = "; ".join(headlines[1:3])

    key_insight = (
        f"Core regulatory shift: {framework} "
        f"This week's live RSS takeaway: {top_headline}."
    )
    if supporting:
        key_insight += f" Related coverage: {supporting}."

    if band == "HIGH":
        main_opportunity = (
            f"{name} offers a comparatively clear market-access and licensing route "
            f"({score:g}/10), giving licensed institutions a first-mover path into "
            "regulated digital-asset, tokenisation, and payment services while "
            "supervisors actively refine the framework."
        )
        main_limitations = (
            "Compliance expectations are high: licensing timelines, capital and custody "
            "standards, and supervisory scrutiny can be demanding, and rule changes "
            "tracked in the live headlines above may tighten obligations with limited "
            "transition windows."
        )
        hypothetical_use_case = (
            f"A mid-sized exchange or fintech obtains the relevant {name} licence, "
            "onboards institutional clients under the supervised regime, and pilots a "
            "tokenised product through the regulator's sandbox or guidance channel, using "
            "this week's RSS updates to track evolving conditions."
        )
    elif band == "MID":
        main_opportunity = (
            f"{name} presents a workable but developing market-access route ({score:g}/10): "
            "firms that engage supervisors early on licensing or sandbox pathways can "
            "secure positioning before the framework fully matures, as signalled by the "
            "live policy coverage above."
        )
        main_limitations = (
            "Framework ambiguity, phased implementation, and overlapping supervisory "
            "mandates create compliance friction; enforcement posture can shift quickly, "
            "and some activities may remain restricted or require case-by-case approval."
        )
        hypothetical_use_case = (
            f"A cross-border payments firm enters {name} via a supervised pilot or "
            "limited licence, restricts higher-risk products until rules are finalised, "
            "and monitors the weekly RSS feed to time its full licence application."
        )
    else:
        main_opportunity = (
            f"Opportunity in {name} is concentrated in narrow, supervised niches: "
            "institutional infrastructure, wholesale pilots, or regulator-led sandbox "
            "programmes, where early engagement can shape forthcoming rules."
        )
        main_limitations = (
            "Material regulatory or market-access friction applies: restrictions, "
            "enforcement risk, or outright prohibitions may limit retail-facing activity, "
            "and non-compliance exposure is significant."
        )
        hypothetical_use_case = (
            f"An institutional infrastructure provider scopes {name} strictly for a "
            "wholesale or sandbox pilot, ring-fences retail exposure elsewhere, and uses "
            "the weekly RSS brief to detect any easing of restrictions."
        )

    return {
        "key_insight": key_insight,
        "main_opportunity": main_opportunity,
        "main_limitations": main_limitations,
        "hypothetical_use_case": hypothetical_use_case,
    }


PDF_WATERMARK_TEXT = "COMPILED FROM GLOBAL FINTECH POLICY DASHBOARD"
PDF_FOOTER_PREFIX = (
    "Derived and compiled from Global Fintech Policy Dashboard | "
    "Author: Melizza Anievas | "
)
PDF_LINKEDIN_URL = "https://www.linkedin.com/in/melizza-anievas"


def _latin1_safe(text):
    """Sanitize Unicode text so fpdf2 core fonts never hit an encoding crash."""
    if text is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(text))
    return normalized.encode("latin-1", "replace").decode("latin-1")


if FPDF is not None:

    class RegionalBriefPDF(FPDF):
        """Multi-page PDF that stamps a watermark and running footer on every page."""

        def header(self):
            self.set_font("helvetica", "B", 9)
            self.set_text_color(210, 210, 210)
            try:
                with self.rotation(45, self.w / 2, self.h / 2):
                    self.set_xy(self.w / 2 - 70, self.h / 2)
                    self.cell(140, 8, _latin1_safe(PDF_WATERMARK_TEXT), align="C")
            except Exception:
                self.set_xy(self.w - 100, 6)
                self.cell(94, 6, _latin1_safe(PDF_WATERMARK_TEXT), align="R")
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


def build_regional_brief_pdf(jurisdiction, df_row, articles, brief, review_date):
    """Render the weekly regional brief as a watermarked, multi-page PDF."""
    if RegionalBriefPDF is None:
        return None
    try:
        pdf = RegionalBriefPDF(orientation="P", unit="mm", format="A4")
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
            line = f"- {article.get('title')}"
            if published:
                line += f" ({published})"
            pdf.set_text_color(15, 23, 42)
            pdf.multi_cell(0, 5, _latin1_safe(line), new_x="LMARGIN", new_y="NEXT")
            link = str(article.get("link") or "").strip()
            if link.startswith("http"):
                pdf.set_text_color(37, 99, 235)
                pdf.multi_cell(
                    0, 5, _latin1_safe(link), link=link, new_x="LMARGIN", new_y="NEXT"
                )
        pdf.ln(2)

        for heading, body in (
            ("Key Insight", brief["key_insight"]),
            ("Main Opportunity", brief["main_opportunity"]),
            ("Main Limitations / Threats / Warnings", brief["main_limitations"]),
            ("Hypothetical Use Case", brief["hypothetical_use_case"]),
        ):
            pdf.set_font("helvetica", "B", 11)
            pdf.set_text_color(15, 23, 42)
            pdf.multi_cell(0, 6, _latin1_safe(heading), new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("helvetica", "", 10)
            pdf.set_text_color(51, 65, 85)
            pdf.multi_cell(0, 5, _latin1_safe(body), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2)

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
    dynamic_render = '''            weekly_items = get_weekly_jurisdiction_news(jur["name"], jur)
            regional_brief = build_regional_brief(jur["name"], jur, weekly_items)
            st.markdown(
                f"**Latest regional fintech update — reviewed {regional_review_date}** "
                f"· {len(weekly_items)} live source(s), last 7 days"
            )
            with st.expander(
                f"📰 Live Weekly Sources ({len(weekly_items)} verified links)",
                expanded=False,
            ):
                for weekly_article in weekly_items:
                    article_link = str(weekly_article.get("link") or "").strip()
                    article_date = str(weekly_article.get("published") or "").strip()
                    date_suffix = f" · {article_date}" if article_date else ""
                    if article_link.startswith("http"):
                        st.markdown(
                            f"- [{weekly_article['title']}]({article_link}){date_suffix}"
                        )
                    else:
                        st.markdown(f"- {weekly_article['title']}{date_suffix}")
            st.markdown(
                f"<div class='brief-insight-card'>"
                f"<div class='brief-card-title'>💡 Key Insight</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['key_insight'])}</div>"
                f"</div>"
                f"<div class='brief-grid-2col'>"
                f"<div class='brief-opp-card'>"
                f"<div class='brief-card-title'>🚀 Main Opportunity</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['main_opportunity'])}</div>"
                f"</div>"
                f"<div class='brief-risk-card'>"
                f"<div class='brief-card-title'>⚠️ Main Limitations / Threats / Warnings</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['main_limitations'])}</div>"
                f"</div>"
                f"</div>"
                f"<div class='brief-usecase-card'>"
                f"<div class='brief-card-title'>🧪 Hypothetical Use Case</div>"
                f"<div class='brief-card-body'>{escape(regional_brief['hypothetical_use_case'])}</div>"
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
