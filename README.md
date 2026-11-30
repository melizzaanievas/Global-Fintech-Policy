# Global Fintech Regulatory & Macroeconomic Intelligence Matrix

Interactive Streamlit dashboard for comparing digital-asset policy, fintech readiness, regulatory developments, and macroeconomic implications across global jurisdictions.

**Live dashboard:** [global-fintech-policy.streamlit.app](https://global-fintech-policy-4sm3hqbkqbptrbkp2gtgat.streamlit.app/)

## What the dashboard provides

- **Regional Fintech Intelligence** across APAC, the United States, the United Kingdom, the European Union, LATAM, MENA, and Africa.
- **FinTech Friendliness Index** with a ranked leaderboard, radar comparison, and 10-year trajectory view.
- **FinTech Readiness vs. Friendliness Matrix** for comparing market conditions across jurisdictions.
- **Integrated Analytical Timeline** with a five-year, zoomable view of policy and market events, category filters, and an event log.
- **Geopolitical Policy & Projected Revenue Matrix** covering policy shifts, geopolitical context, projected macro impact, and industry opportunity.
- **Cross-Regional Cooperation Framework** outlining proposed collaboration mechanisms and relevant precedents.
- **Researcher Portal** for submitting policy updates and index scores. Valid submissions are stored as `Pending Review`; only approved records are used as live dashboard intelligence.
- **Jurisdiction-specific updates** sourced from official regulator RSS feeds where available, with a Google News RSS fallback and row-level fallback text when external feeds are unavailable.

The index is an analytical research tool. Scores and projections are model inputs, not legal, compliance, investment, or financial advice.

## Data and fallback behavior

The app reads policy and index records from Airtable when its connection is configured. If Airtable is unavailable or not configured, it displays the versioned research baseline bundled in `external_baseline.py`; submissions remain disabled until a working Airtable connection is available.

The current Streamlit entry point is `main.py`. It bootstraps the dashboard source from a pinned repository revision and applies the dynamic jurisdiction-news patch before starting the app. Running locally therefore requires outbound HTTPS access.

## Local setup

### 1. Clone the repository

```bash
git clone https://github.com/melizzaanievas/Global-Fintech-Policy.git
cd Global-Fintech-Policy
```

### 2. Install dependencies

Use Python 3.11+ and install the pinned runtime dependencies:

```bash
python -m pip install -r requirements.txt
```

### 3. Configure Streamlit secrets

Create `.streamlit/secrets.toml` for Airtable-backed reads and researcher submissions:

```toml
AIRTABLE_TOKEN = "your_personal_access_token"
AIRTABLE_BASE_ID = "your_base_id"
AIRTABLE_TABLE_NAME = "your_table_id_or_name"
AIRTABLE_VIEW_ID = "your_view_id"
AIRTABLE_INDEX_TABLE = "your_index_table_id_or_name"
```

`AIRTABLE_TABLE_NAME`, `AIRTABLE_VIEW_ID`, and `AIRTABLE_INDEX_TABLE` are optional. Without `AIRTABLE_TOKEN` and `AIRTABLE_BASE_ID`, the app uses the bundled baseline and disables submissions. Never commit `.streamlit/secrets.toml` or expose the Airtable token.

### 4. Start Streamlit

```bash
streamlit run main.py
```

## Runtime dependencies

The app uses:

- Streamlit for the dashboard UI
- Pandas and NumPy for normalization and scoring data
- Plotly for interactive charts
- Requests for Airtable and external feed requests
- Feedparser for RSS parsing
- `legacy-cgi` on Python 3.13+ for compatibility with dependencies that still import `cgi`

See [`requirements.txt`](requirements.txt) for exact versions.

## Researcher Portal governance

The Researcher Portal collects jurisdiction metadata, source links, qualitative macro context, projected revenue, and six 1–10 scoring dimensions:

- Volatility impact
- Regulatory clarity
- Sandbox speed
- Licensing friction
- Tax incentives
- Institutional banking access

A jurisdiction, legislative update, and source URL are required. Submissions are written to the policy and index data stores with `Status = Pending Review`; reviewers must approve them before they influence the dashboard.

## Maintainer

Developed and maintained by **Melizza Anievas, LLB**, Global FinTech Policy & Geopolitical Macro Advisor and Co-Founder, Women in Web3 Hong Kong.

- [LinkedIn](https://www.linkedin.com/in/melizza-anievas/)
- [Rule of Innovation on Substack](https://ruleofinnovation.substack.com/)
