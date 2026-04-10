"""
Oxeltis — Funding Lead Finder
Identifies recently funded biotech startups via press releases and funding announcements
"""

import streamlit as st
import requests
import anthropic
import pandas as pd
import time
import re
import json
from io import BytesIO
from datetime import datetime, timedelta
from urllib.parse import urlparse

# ── Import default values from config.py ─────────────────────────────────────
from config import (
    OXELTIS_CONTEXT    as DEFAULT_OXELTIS_CONTEXT,
    SCORING_RULES      as DEFAULT_SCORING_RULES,
    SKIP_DOMAINS       as DEFAULT_SKIP_DOMAINS,
    FUNDING_SOURCES    as DEFAULT_FUNDING_SOURCES,
    THERAPEUTIC_AREAS  as DEFAULT_THERAPEUTIC_AREAS,
)

# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Oxeltis — Funding Lead Finder",
    page_icon="💰",
    layout="wide"
)

# ── Brand colors ──────────────────────────────────────────────────────────────
OXELTIS_PURPLE = "#3D2785"

# ── Custom CSS — purple sidebar, white text ───────────────────────────────────
st.markdown(f"""
<style>
[data-testid="stSidebar"] {{
    background-color: {OXELTIS_PURPLE};
}}
[data-testid="stSidebar"] label,
[data-testid="stSidebar"] p,
[data-testid="stSidebar"] span,
[data-testid="stSidebar"] div,
[data-testid="stSidebar"] h1,
[data-testid="stSidebar"] h2,
[data-testid="stSidebar"] h3,
[data-testid="stSidebar"] .stMarkdown {{
    color: white !important;
}}
[data-testid="stSidebar"] [data-testid="stSlider"] div {{
    color: white !important;
}}
[data-testid="stSidebar"] .stAlert {{
    background-color: rgba(255,255,255,0.12);
    border: 1px solid rgba(255,255,255,0.3);
    color: white !important;
}}
[data-testid="stSidebar"] .stAlert p {{
    color: white !important;
}}
[data-testid="stSidebar"] hr {{
    border-color: rgba(255,255,255,0.3);
}}
[data-testid="stSidebar"] .stButton button {{
    background-color: white;
    color: {OXELTIS_PURPLE};
    font-weight: bold;
    border: none;
}}
[data-testid="stSidebar"] .stButton button:hover {{
    background-color: #f0ecff;
    color: {OXELTIS_PURPLE};
}}
</style>
""", unsafe_allow_html=True)

# ── Session state — load defaults on first run ────────────────────────────────
if "oxeltis_context" not in st.session_state:
    st.session_state.oxeltis_context = DEFAULT_OXELTIS_CONTEXT
if "scoring_rules" not in st.session_state:
    st.session_state.scoring_rules   = DEFAULT_SCORING_RULES
if "skip_domains" not in st.session_state:
    st.session_state.skip_domains    = "\n".join(DEFAULT_SKIP_DOMAINS)
if "funding_sources" not in st.session_state:
    st.session_state.funding_sources = "\n".join(DEFAULT_FUNDING_SOURCES)


# ── Helpers ───────────────────────────────────────────────────────────────────

def build_system_prompt():
    return f"""You are an expert in biotech analysis for qualifying commercial prospects for Oxeltis.

{st.session_state.oxeltis_context}

Analyze the content of a biotech website and return ONLY a valid JSON object,
with no text before or after, no markdown, no backticks.

{st.session_state.scoring_rules}

Expected JSON format:
{{
  "modalite": "small_molecule|biologics|mixed|unknown",
  "stade": "hit_to_lead|lead_opt|preclinical|clinical|unknown",
  "score": <integer 0 to 5>,
  "accroche": "<one outreach sentence in English, personalized, mentioning the company and their program>"
}}"""


def get_skip_domains():
    return [d.strip() for d in st.session_state.skip_domains.splitlines() if d.strip()]


# ── Query builder ─────────────────────────────────────────────────────────────

def build_search_queries(therapeutic_areas, funding_stages, geography, year_range):
    """Build a list of web search queries for Firecrawl."""
    queries = []
    years_str = " OR ".join(str(y) for y in year_range)
    geo_tag   = f'"{geography}"' if geography != "Global" else ""

    for area in therapeutic_areas:
        for stage in funding_stages:
            q = f'biotech "{stage}" funding {area} "drug discovery" ({years_str})'
            if geo_tag:
                q += f" {geo_tag}"
            queries.append(q)

    # Complementary queries targeting Oxeltis chemistry fit
    for area in therapeutic_areas[:3]:
        q = f'biotech "{area}" funding ({years_str}) "small molecule" OR "medicinal chemistry" OR "hit-to-lead"'
        queries.append(q)

    # Cap at 10 queries to control cost
    return queries[:10]


# ── Firecrawl ─────────────────────────────────────────────────────────────────

def search_funding_news(query, api_key, limit=8):
    """Search for biotech funding announcements using Firecrawl."""
    try:
        r = requests.post(
            "https://api.firecrawl.dev/v1/search",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"query": query, "limit": limit},
            timeout=20
        )
        if r.status_code == 200:
            return r.json().get("data", [])
    except Exception:
        pass
    return []


def firecrawl_search_url(company_name, api_key):
    """Find a company's official website via Firecrawl search."""
    skip = get_skip_domains()
    try:
        r = requests.post(
            "https://api.firecrawl.dev/v1/search",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"query": f"{company_name} official website biotech drug discovery", "limit": 5},
            timeout=15
        )
        if r.status_code == 200:
            for result in r.json().get("data", []):
                url = result.get("url", "")
                if not any(d in url for d in skip):
                    parsed = urlparse(url)
                    return f"{parsed.scheme}://{parsed.netloc}/"
    except Exception:
        pass
    return None


def firecrawl_scrape(url, api_key):
    """Scrape a URL and return markdown content."""
    try:
        r = requests.post(
            "https://api.firecrawl.dev/v1/scrape",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"url": url, "formats": ["markdown"], "onlyMainContent": True},
            timeout=20
        )
        if r.status_code == 200:
            content = r.json().get("data", {}).get("markdown", "")
            if content and len(content) > 100:
                return content[:2500]
    except Exception:
        pass
    return None


# ── Claude ────────────────────────────────────────────────────────────────────

def extract_company_from_page(page_title, page_description, page_url, client, model):
    """Ask Claude to extract company info from a funding announcement snippet."""
    prompt = f"""Extract biotech company funding information from this web page snippet.

URL: {page_url}
Title: {page_title}
Description: {page_description}

Return ONLY a valid JSON object, no markdown, no backticks:
{{
  "company_name": "<exact company name, or null if this is not a company funding announcement>",
  "website_url": "<company official website URL if explicitly mentioned, or null>",
  "funding_amount": "<e.g. $15M, €10M, or null>",
  "funding_stage": "<Seed|Series A|Series B|Series C|Grant|IPO|Unknown>",
  "therapeutic_area": "<e.g. oncology, antiviral, CNS, rare disease, or null>",
  "is_biotech_funding": <true if this page describes a biotech/pharma company receiving investment, false otherwise>
}}"""

    try:
        response = client.messages.create(
            model=model,
            max_tokens=250,
            messages=[{"role": "user", "content": prompt}]
        )
        raw = re.sub(r"```(?:json)?", "", response.content[0].text.strip()).strip()
        return json.loads(raw)
    except Exception:
        return None


def analyze_company(company_name, site_content, client, model,
                    funding_stage="", funding_amount="", therapeutic_area=""):
    """Score a company with Claude based on its website content + funding context."""
    system_prompt = build_system_prompt()
    user_msg = f"Company: {company_name}"
    if funding_stage:
        user_msg += f"\nFunding stage (from announcement): {funding_stage}"
    if funding_amount:
        user_msg += f"\nFunding amount: {funding_amount}"
    if therapeutic_area:
        user_msg += f"\nTherapeutic area (from announcement): {therapeutic_area}"
    user_msg += f"\n\nWebsite content:\n{site_content}"

    for attempt in range(3):
        try:
            response = client.messages.create(
                model=model,
                max_tokens=300,
                system=system_prompt,
                messages=[{"role": "user", "content": user_msg}]
            )
            raw    = re.sub(r"```(?:json)?", "", response.content[0].text.strip()).strip()
            result = json.loads(raw)
            assert "score" in result and "accroche" in result
            result["score"] = max(0, min(5, int(result["score"])))
            return result
        except Exception:
            if attempt < 2:
                time.sleep(2)

    return {"modalite": "unknown", "stade": "unknown", "score": 0,
            "accroche": "Analysis error — manual review required"}


# ── Excel export ──────────────────────────────────────────────────────────────

def to_excel(df):
    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Funding Leads')
        ws = writer.sheets['Funding Leads']
        from openpyxl.styles import PatternFill, Font
        green  = PatternFill("solid", fgColor="C6EFCE")
        yellow = PatternFill("solid", fgColor="FFEB9C")
        pink   = PatternFill("solid", fgColor="FFC7CE")
        gray   = PatternFill("solid", fgColor="EFEFEF")
        for cell in ws[1]:
            cell.font = Font(bold=True)
        score_col = next((i for i, c in enumerate(ws[1], 1) if c.value == "Score"), None)
        if score_col:
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                score = row[score_col - 1].value or 0
                fill  = green if score >= 4 else (yellow if score >= 2 else (pink if score == 1 else gray))
                for cell in row:
                    cell.fill = fill
        col_widths = {"A": 30, "B": 12, "C": 14, "D": 60, "E": 15, "F": 8, "G": 15, "H": 70, "I": 12}
        for col, width in col_widths.items():
            ws.column_dimensions[col].width = width
        ws.auto_filter.ref = ws.dimensions
    return output.getvalue()


def stars(score):
    return "☆☆☆☆☆" if score == 0 else "★" * score + "☆" * (5 - score)


# ══════════════════════════════════════════════════════════════════════════════
# UI
# ══════════════════════════════════════════════════════════════════════════════

# ── Header ────────────────────────────────────────────────────────────────────
col_logo, col_title = st.columns([1, 5])
with col_logo:
    try:
        st.image("logo.png", width=160)
    except Exception:
        pass
with col_title:
    st.title("Funding Lead Finder")
    st.caption("Identifies recently funded biotech startups via press releases and funding announcements")

st.divider()

# ── Tabs ──────────────────────────────────────────────────────────────────────
tab_search, tab_config = st.tabs(["🔍 Search", "⚙️ Qualification Criteria"])


# ── TAB 2: Criteria ───────────────────────────────────────────────────────────
with tab_config:
    st.subheader("⚙️ Qualification Criteria — editable for this session")
    st.info("Changes apply to the next search only. Settings reset when you reload the page.")

    st.markdown("### 1. Oxeltis services description")
    st.caption("This text is sent to Claude so it knows what Oxeltis does and does not do.")
    new_context = st.text_area("Oxeltis context", value=st.session_state.oxeltis_context,
                                height=280, label_visibility="collapsed")

    st.markdown("### 2. Scoring rules (0 to 5)")
    st.caption("Defines what makes a hot prospect (5), warm (3), or out of scope (1). Adjust based on field feedback.")
    new_scoring = st.text_area("Scoring rules", value=st.session_state.scoring_rules,
                                height=340, label_visibility="collapsed")

    col_left, col_right = st.columns(2)
    with col_left:
        st.markdown("### 3. Funding news sources")
        st.caption("Sites where Firecrawl will search for funding announcements. One domain per line.")
        new_funding_sources = st.text_area("Funding sources", value=st.session_state.funding_sources,
                                            height=220, label_visibility="collapsed")
    with col_right:
        st.markdown("### 4. Domains to ignore")
        st.caption("One domain per line. These sites will never be retained as a company's official website.")
        new_skip = st.text_area("Domains to ignore", value=st.session_state.skip_domains,
                                 height=220, label_visibility="collapsed")

    col_btn1, col_btn2, _ = st.columns([2, 2, 4])
    with col_btn1:
        if st.button("💾 Apply changes", type="primary", use_container_width=True):
            st.session_state.oxeltis_context  = new_context
            st.session_state.scoring_rules    = new_scoring
            st.session_state.funding_sources  = new_funding_sources
            st.session_state.skip_domains     = new_skip
            st.success("✅ Criteria updated! The next search will use these settings.")
    with col_btn2:
        if st.button("↺ Reset to defaults", use_container_width=True):
            st.session_state.oxeltis_context  = DEFAULT_OXELTIS_CONTEXT
            st.session_state.scoring_rules    = DEFAULT_SCORING_RULES
            st.session_state.funding_sources  = "\n".join(DEFAULT_FUNDING_SOURCES)
            st.session_state.skip_domains     = "\n".join(DEFAULT_SKIP_DOMAINS)
            st.rerun()


# ── TAB 1: Search ─────────────────────────────────────────────────────────────
with tab_search:

    with st.sidebar:
        try:
            st.image("logo.png", use_container_width=True)
        except Exception:
            st.markdown("### Oxeltis")

        st.markdown("---")
        st.markdown("### API Keys")
        anthropic_key = st.text_input("Anthropic API Key", type="password", placeholder="sk-ant-api03-...")
        firecrawl_key = st.text_input("Firecrawl API Key", type="password", placeholder="fc-...")

        st.markdown("### Claude Model")
        model_choice = st.selectbox(
            "Model",
            options=["claude-haiku-4-5-20251001", "claude-sonnet-4-6"],
            format_func=lambda m: "⚡ Haiku — fast & cheap (~$0.003/company)" if "haiku" in m else "🧠 Sonnet — better quality (~$0.03/company)",
            label_visibility="collapsed"
        )

        st.markdown("---")
        st.markdown("### Search Parameters")

        st.caption("Therapeutic areas")
        selected_areas = st.multiselect(
            "Therapeutic areas",
            options=DEFAULT_THERAPEUTIC_AREAS,
            default=["antiviral", "oncology", "antibacterial"],
            label_visibility="collapsed"
        )
        custom_area = st.text_input(
            "Custom area (comma-separated)",
            placeholder="e.g. PROTAC, CNS, nucleoside",
            label_visibility="collapsed"
        )
        if custom_area:
            selected_areas = selected_areas + [a.strip() for a in custom_area.split(",") if a.strip()]

        st.caption("Funding stages")
        selected_stages = st.multiselect(
            "Funding stages",
            options=["Seed", "Series A", "Series B", "Series C", "Grant"],
            default=["Seed", "Series A"],
            label_visibility="collapsed"
        )

        st.caption("Geography")
        geography = st.selectbox(
            "Geography",
            options=["Global", "United States", "Europe", "France",
                     "United Kingdom", "Germany", "Switzerland", "Netherlands"],
            label_visibility="collapsed"
        )

        months_back      = st.slider("Time window (months)", 3, 24, 18)
        results_per_query = st.slider("Results per query", 3, 15, 8)
        min_score        = st.slider("Minimum score to display", 0, 5, 3)

        st.markdown("---")
        n_queries     = min(len(selected_areas) * len(selected_stages) + min(len(selected_areas), 3), 10)
        est_companies = max(1, results_per_query * n_queries // 3)
        st.info(f"💡 ~{n_queries} queries → ~{est_companies} companies → ~${est_companies * 0.006:.2f} API cost (Haiku)")

        run_button = st.button("🚀 Run search", type="primary", use_container_width=True)

    # ── Main search logic ──────────────────────────────────────────────────────
    if run_button:
        if not anthropic_key or not firecrawl_key:
            st.error("⚠️ Please enter both API keys in the sidebar.")
            st.stop()
        if not selected_areas:
            st.error("⚠️ Select at least one therapeutic area.")
            st.stop()
        if not selected_stages:
            st.error("⚠️ Select at least one funding stage.")
            st.stop()

        client = anthropic.Anthropic(api_key=anthropic_key)

        # Compute year range from time window
        current_year = datetime.now().year
        start_year   = (datetime.now() - timedelta(days=months_back * 30)).year
        year_range   = list(set(range(start_year, current_year + 1)))

        # ── Step 1: Build queries ──────────────────────────────────────────
        queries = build_search_queries(selected_areas, selected_stages, geography, year_range)

        with st.status(f"📋 Step 1/4 — {len(queries)} search queries ready", expanded=True) as status:
            for q in queries:
                st.write(f"→ `{q}`")
            status.update(label=f"✅ {len(queries)} queries built", state="complete")

        # ── Step 2: Firecrawl search ───────────────────────────────────────
        all_pages = []
        with st.status(f"🌐 Step 2/4 — Searching funding news...", expanded=True) as status:
            for q in queries:
                st.write(f"Searching: `{q[:70]}...`")
                pages = search_funding_news(q, firecrawl_key, limit=results_per_query)
                all_pages.extend(pages)
                st.write(f"  → {len(pages)} results")
                time.sleep(1.0)  # respect Firecrawl rate limit
            # Deduplicate by URL
            seen_urls = set()
            unique_pages = []
            for p in all_pages:
                u = p.get("url", "")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    unique_pages.append(p)
            all_pages = unique_pages
            st.write(f"📄 **{len(all_pages)} unique pages collected**")
            status.update(label=f"✅ {len(all_pages)} pages collected", state="complete")

        # ── Step 3: Extract companies via Claude ───────────────────────────
        companies_dict = {}  # company_name → {website, funding_stage, funding_amount, therapeutic_area}

        with st.status(f"🤖 Step 3/4 — Extracting company info from {len(all_pages)} pages...", expanded=True) as status:
            pb = st.progress(0)
            for i, page in enumerate(all_pages):
                pb.progress((i + 1) / max(len(all_pages), 1))

                page_url  = page.get("url", "")
                page_title = page.get("title", "")
                page_desc  = page.get("description", "") or page.get("markdown", "")[:300]

                if not page_title and not page_desc:
                    continue

                extracted = extract_company_from_page(page_title, page_desc, page_url, client, model_choice)
                time.sleep(0.3)

                if not extracted:
                    continue
                if not extracted.get("is_biotech_funding"):
                    continue
                name = (extracted.get("company_name") or "").strip()
                if not name or len(name) < 2 or len(name) > 100:
                    continue

                if name not in companies_dict:
                    companies_dict[name] = {
                        "website":          extracted.get("website_url"),
                        "funding_stage":    extracted.get("funding_stage", "Unknown"),
                        "funding_amount":   extracted.get("funding_amount", ""),
                        "therapeutic_area": extracted.get("therapeutic_area", ""),
                    }
                    stage  = extracted.get("funding_stage", "?")
                    amount = extracted.get("funding_amount", "")
                    st.write(f"✅ **{name}** — {stage} {amount}")

            pb.progress(1.0)
            n = len(companies_dict)
            status.update(label=f"✅ {n} unique companies extracted", state="complete")

        if not companies_dict:
            st.warning("No companies found. Try broader therapeutic areas, different stages, or extend the time window.")
            st.stop()

        # ── Step 4: Scrape company websites + Score ────────────────────────
        results = []
        st.info(f"🔄 Analyzing {n} companies via Firecrawl + Claude...")
        progress_bar = st.progress(0)
        status_text  = st.empty()
        companies_list = list(companies_dict.items())

        for i, (company, info) in enumerate(companies_list):
            progress_bar.progress((i + 1) / len(companies_list))
            status_text.text(f"[{i+1}/{len(companies_list)}] {company}...")

            # Find official website (from extraction or via search)
            url = info.get("website")
            if url:
                # Normalize if it's a full page URL, not the homepage
                parsed = urlparse(url)
                url = f"{parsed.scheme}://{parsed.netloc}/"
            if not url:
                url = firecrawl_search_url(company, firecrawl_key)
                time.sleep(0.5)

            if not url:
                results.append({
                    "Company":       company,
                    "Funding Stage": info.get("funding_stage", ""),
                    "Amount":        info.get("funding_amount", ""),
                    "Website":       "",
                    "Modality":      "unknown",
                    "Score":         0,
                    "Stage":         "unknown",
                    "Outreach":      "URL not found — manual prospecting required",
                    "★":             "☆☆☆☆☆",
                })
                continue

            content = firecrawl_scrape(url, firecrawl_key)
            time.sleep(0.5)

            if not content:
                results.append({
                    "Company":       company,
                    "Funding Stage": info.get("funding_stage", ""),
                    "Amount":        info.get("funding_amount", ""),
                    "Website":       url,
                    "Modality":      "unknown",
                    "Score":         0,
                    "Stage":         "unknown",
                    "Outreach":      "Website inaccessible — manual review required",
                    "★":             "☆☆☆☆☆",
                })
                continue

            r = analyze_company(
                company, content, client, model_choice,
                funding_stage    = info.get("funding_stage", ""),
                funding_amount   = info.get("funding_amount", ""),
                therapeutic_area = info.get("therapeutic_area", ""),
            )
            time.sleep(0.3)

            results.append({
                "Company":       company,
                "Funding Stage": info.get("funding_stage", ""),
                "Amount":        info.get("funding_amount", ""),
                "Website":       url,
                "Modality":      r["modalite"],
                "Score":         r["score"],
                "Stage":         r["stade"],
                "Outreach":      r["accroche"],
                "★":             stars(r["score"]),
            })

        progress_bar.progress(1.0)
        status_text.text("✅ Analysis complete!")

        # ── Results ────────────────────────────────────────────────────────
        df     = pd.DataFrame(results)
        df_all = df.sort_values("Score", ascending=False)
        df_flt = df_all[df_all["Score"] >= min_score]

        st.divider()
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Companies analyzed", len(results))
        c2.metric(f"Score ≥ {min_score} ★", len(df_flt))
        c3.metric("Score 5 ★", len(df_all[df_all["Score"] == 5]))
        c4.metric("Score 4 ★", len(df_all[df_all["Score"] == 4]))

        st.subheader(f"🎯 Qualified leads (Score ≥ {min_score})")

        if df_flt.empty:
            st.warning("No leads at this minimum score. Lower the filter in the sidebar.")
        else:
            def highlight_score(row):
                s = row["Score"]
                color = "#C6EFCE" if s >= 4 else ("#FFEB9C" if s >= 2 else ("#FFC7CE" if s == 1 else "#EFEFEF"))
                return [f"background-color: {color}"] * len(row)

            st.dataframe(df_flt.style.apply(highlight_score, axis=1), use_container_width=True, height=400)

            st.download_button(
                label="📥 Download Excel (qualified leads)",
                data=to_excel(df_flt),
                file_name=f"oxeltis_funding_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary"
            )

            top = df_flt[df_flt["Score"] >= 4]
            if not top.empty:
                st.subheader(f"🏆 Top Prospects ({len(top)} companies ≥ 4★)")
                for _, row in top.iterrows():
                    stage_label = f"{row['Funding Stage']} {row['Amount']}".strip()
                    with st.expander(f"{row['★']} **{row['Company']}** — {stage_label} | {row['Modality']} / {row['Stage']}"):
                        if row["Website"]:
                            st.write(f"**Website:** {row['Website']}")
                        st.write(f"**Funding:** {row['Funding Stage']} {row['Amount']}")
                        st.write(f"**Modality:** {row['Modality']} | **Program stage:** {row['Stage']}")
                        st.write(f"**Outreach:** {row['Outreach']}")

        with st.expander("View all analyzed companies"):
            st.dataframe(df_all, use_container_width=True)
            st.download_button(
                label="📥 Download Excel (all companies)",
                data=to_excel(df_all),
                file_name=f"oxeltis_funding_all_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
