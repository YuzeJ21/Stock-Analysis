"""Presentation for Discover's SEC lookup and filing case link."""

from src.dashboard_visual_system import context_bar_html


DISCOVER_SEARCH_INTRO_HTML = (
    "<header class='discover-hero-title' data-sr-region='page-title'><h1>Find a company</h1></header>"
    "<section class='discover-hero-intro' data-sr-region='primary-answer' aria-label='Company search'>"
    "<p>Start with one company and follow the evidence from its reported results to a research follow-up.</p>"
    "</section>"
)

DISCOVER_FILING_CASE_HTML = (
    '<aside class="discover-filing-case" aria-labelledby="discover-filing-case-title">'
    '<h2 id="discover-filing-case-title">Trace an SEC filing</h2>'
    '<p>Follow AMD’s reported results and cash flow back to the dated filing.</p>'
    '<a href="https://yuzej21.github.io/Stock-Analysis/amd.html" '
    'target="_blank" rel="noopener noreferrer">Read the AMD filing case</a>'
    '</aside>'
)


def discover_workspace_details_html(profile_label: str, freshness: str) -> str:
    """Keep profile context and its evidence destination available under the search."""

    context = context_bar_html((
        ("Data profile", profile_label),
        ("Saved readiness", freshness),
        ("Mode", "Personal research"),
    )).value
    return (
        '<details class="research-task-details discover-workspace-details"><summary>Workspace details</summary>'
        + context + '<a href="?mode=research&amp;page=data-health" target="_self">Open Data Health</a></details>'
    )


DISCOVER_STYLE = """<style>
.st-key-personal-discover {
  --discover-panel:var(--terminal-panel,#fff); --discover-raised:var(--terminal-raised,#e8f3ed);
  --discover-line:var(--terminal-line,#d3e0d7); --discover-text:var(--terminal-text,#152b24);
  --discover-muted:var(--terminal-muted,#496056); --discover-accent:var(--terminal-accent,#144c3d);
}
.st-key-personal-discover .st-key-discover-lookup {
  padding:clamp(1.2rem,4vw,2.4rem); min-width:0; background:var(--discover-panel);
  border:1px solid var(--discover-line); border-top:.3rem solid var(--discover-accent); border-radius:1rem;
}
.st-key-discover-lookup .stElementContainer:has([data-testid="stEmpty"]) { display:none; }
.stApp .st-key-personal-discover .st-key-discover-lookup .st-key-research-company-search {
  padding:.15rem 0 !important; background:transparent !important;
  border:0 !important; border-radius:0 !important; box-shadow:none !important;
}
.stApp .st-key-personal-discover .discover-hero-title h1 {
  margin:0 0 .5rem !important; padding:0 !important; color:var(--discover-text) !important;
  font-size:clamp(2rem,5vw,3.35rem) !important; font-weight:750; line-height:1.08;
  letter-spacing:-.05em;
}
.st-key-personal-discover .discover-hero-intro p {
  color:var(--discover-muted) !important; margin:0 0 .9rem !important; max-width:60ch;
  font-size:.96rem; line-height:1.55;
}
.st-key-personal-discover .discover-filing-case {
  display:grid; align-content:start; gap:.65rem; min-width:0; min-height:11rem;
  padding:1.15rem; background:#163f34; color:#f2f9f5; border-radius:.8rem;
}
.st-key-personal-discover .discover-filing-case h2 {
  margin:0 !important; padding:0 !important; font-size:1.1rem !important;
  font-weight:700; color:#f2f9f5 !important;
}
.stApp .st-key-personal-discover .discover-filing-case h2 span {
  color:#f2f9f5 !important;
}
.st-key-personal-discover .discover-filing-case p {
  margin:0; color:#e0eee6 !important; font-size:.9rem; line-height:1.45;
}
.st-key-personal-discover .discover-filing-case a {
  display:inline-flex; align-items:center; justify-self:start; min-height:44px;
  color:#f2f9f5 !important; font-weight:700; text-underline-offset:.2em;
}
.st-key-personal-discover :is(.research-discover-result,.online-company-results) {
  margin-top:0 !important; background:var(--discover-panel) !important;
  border:1px solid var(--discover-line) !important; border-radius:8px !important; box-shadow:none !important;
}
.st-key-personal-discover .selector-result-row {
  min-width:0; background:var(--discover-panel) !important; border-color:var(--discover-line) !important; overflow-wrap:anywhere;
}
.st-key-personal-discover .selector-result-row:hover { background:var(--discover-raised) !important; }
.st-key-personal-discover :is(.research-discover-scope-counts strong,.selector-result-ticker,.selector-result-identity,.research-discover-answer-value) {
  color:var(--discover-text) !important;
}
.st-key-personal-discover :is(.selector-result-state,.selector-result-summary,.research-discover-answer-label,
  .research-discover-saved-context,.selector-result-footer,.research-discover-summary,.online-company-source-meta) {
  color:var(--discover-muted) !important;
}
.st-key-personal-discover .research-discover-details { background:transparent !important; border-color:var(--discover-line) !important; }
.st-key-personal-discover :is(.selector-action-link,.research-discover-details summary,.research-discover-scope-detail summary,.online-company-source-meta a) {
  color:var(--discover-accent) !important;
}
.st-key-personal-discover .selector-action-link {
  min-height:44px; background:transparent !important; border-color:var(--discover-line) !important;
}
.st-key-personal-discover .selector-action-link:hover { background:var(--discover-raised) !important; border-color:var(--discover-accent) !important; }
.st-key-discover-evidence-tools { margin-top:.35rem; }
.st-key-discover-evidence-tools [data-testid="stExpander"] summary { min-height:44px; }
.st-key-personal-discover .discover-workspace-details { font-size:.86rem; }
.st-key-personal-discover .discover-workspace-details > summary {
  cursor:pointer; min-height:44px; align-content:center; color:var(--discover-muted); font-weight:650;
}
.st-key-discover-evidence-tools .stElementContainer:has(.sr-advanced-detail-marker) { position:absolute; width:1px !important; }
@media (min-width:821px) {
  .st-key-discover-evidence-tools:not(:has(details[open])) {
    display:grid !important; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.7rem;
  }
}
.st-key-personal-discover :is(a,button,input,summary):focus-visible {
  outline:3px solid var(--discover-accent) !important; outline-offset:2px;
}
.st-key-personal-discover .discover-filing-case a:focus-visible { outline-color:#c3e6d2 !important; }
@media (max-width:820px) {
  .st-key-discover-lookup [data-testid="stHorizontalBlock"] { flex-direction:column; gap:.65rem; }
  .st-key-discover-lookup [data-testid="stColumn"] { flex:1 1 auto !important; min-width:0; width:100% !important; }
}
@media (forced-colors:active) {
  .st-key-personal-discover :is(a,button,input,summary):focus-visible { outline-color:Highlight !important; }
  .st-key-personal-discover .discover-filing-case a:focus-visible { outline-color:Highlight !important; }
}
</style>"""
