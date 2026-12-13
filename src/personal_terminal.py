"""Shared presentation for the local Personal Research console."""

from html import escape

from src.observation_recency import ObservationRecency


PERSONAL_TERMINAL_STYLE = """<style>
.stApp:has(.research-workflow-navigation) {
  --terminal-bg:#f4f7f3; --terminal-panel:#fff; --terminal-raised:#e8f3ed;
  --terminal-line:#d3e0d7; --terminal-text:#152b24; --terminal-muted:#496056;
  --terminal-accent:#144c3d; --terminal-attention:#775112; --terminal-attention-bg:#f9f1dd;
  --terminal-mono:ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --sr-canvas:var(--terminal-bg); --sr-surface:var(--terminal-panel);
  --sr-surface-muted:var(--terminal-raised); --sr-border:var(--terminal-line);
  --sr-ink:var(--terminal-text); --sr-text:var(--terminal-text); --sr-muted:var(--terminal-muted);
  --sr-forest:var(--terminal-accent); --sr-amber:var(--terminal-attention);
  --sr-focus:var(--terminal-accent);
  --research-bg:var(--terminal-bg); --research-panel:var(--terminal-panel);
  --research-ink:var(--terminal-text); --research-text:var(--terminal-text);
  --research-muted:var(--terminal-muted); --research-border:var(--terminal-line);
  --research-accent:var(--terminal-accent); --research-accent-strong:var(--terminal-accent);
  --research-accent-soft:var(--terminal-raised);
  background:var(--terminal-bg) !important; color:var(--terminal-text) !important;
  font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
}
.stApp:has(.research-workflow-navigation) [data-testid="stAppViewContainer"] {
  background:var(--terminal-bg) !important; color:var(--terminal-text) !important;
}
.stApp:has(.research-workflow-navigation) [data-testid="stMain"] [data-testid="stMainBlockContainer"] {
  max-width:79rem !important; padding:0 clamp(1rem,4vw,2.75rem) 3rem !important;
}
.stApp:has(.research-workflow-navigation) .stElementContainer:has(> [data-testid="stMarkdown"] [data-testid="stMarkdownContainer"] > style:only-child),
.stApp:has(.research-workflow-navigation) .stElementContainer:has(> [data-testid="stHtml"] > style:only-child) {
  display:none;
}
.stApp:has(.research-workflow-navigation) .stElementContainer:has([data-testid="stMarkdownContainer"] > :is(.public-workflow-skip-target,p:has(a[href="#public-page-answer"]))) {
  position:absolute; width:1px !important; max-width:1px !important;
}
.stApp .research-workflow-navigation {
  min-height:4.25rem; background:var(--terminal-panel) !important;
  border:0 !important; border-bottom:1px solid var(--terminal-line) !important;
  border-radius:0 !important; padding:.55rem .8rem !important; margin:0 0 .7rem !important;
}
.stApp .research-workspace-brand strong {
  display:flex; align-items:center; gap:.6rem;
  color:var(--terminal-text) !important; font-size:1rem; font-weight:750; letter-spacing:-.02em;
}
.stApp .research-workspace-brand strong::before {
  content:"SR" / ""; display:grid; place-items:center; flex:none;
  inline-size:2rem; block-size:2rem; background:var(--terminal-accent); color:#fff;
  border-radius:.55rem; font-size:.65rem; font-weight:800;
}
.personal-research-masthead {
  position:relative; isolation:isolate; min-height:5.25rem; display:flex;
  align-items:center; justify-content:space-between; gap:.8rem;
}
.personal-research-masthead::before {
  position:absolute; z-index:-1; content:""; inset-block:0; inset-inline-start:50%;
  width:100vw; transform:translateX(-50%); background:var(--terminal-panel);
  border-bottom:1px solid var(--terminal-line);
}
.stApp .personal-research-masthead .research-workspace-brand {
  min-width:0; max-width:none; text-decoration:none !important;
}
.stApp .personal-research-masthead .research-workspace-brand strong {
  max-width:none; gap:.8rem; font-size:clamp(1rem,2.4vw,1.23rem); line-height:1.16;
}
.stApp .personal-research-masthead .research-workspace-brand strong::before {
  inline-size:2.4rem; block-size:2.4rem; border-radius:.65rem; font-size:.75rem;
}
.personal-research-scope {
  flex:none; border-radius:999px; padding:.26rem .64rem; background:var(--terminal-raised);
  color:var(--terminal-accent); font-size:.8rem; font-weight:700; line-height:1.35;
}
.st-key-personal-research-layout {margin-top:clamp(1.1rem,3vw,2.5rem);}
.st-key-personal-research-layout > [data-testid="stHorizontalBlock"],
.st-key-personal-research-layout > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
  display:grid !important; grid-template-columns:minmax(10.75rem,.23fr) minmax(0,1fr);
  align-items:start; gap:clamp(1.4rem,4vw,3rem) !important;
}
.st-key-personal-research-layout > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
.st-key-personal-research-layout > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {
  min-width:0 !important; width:auto !important; flex:none !important;
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] {
  position:static !important; display:block !important; min-height:0; width:auto !important;
  max-height:none !important; margin:0 !important; padding:0 !important;
  overflow:visible !important; border:0 !important; background:transparent !important;
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] .personal-workflow-title {
  margin:0 0 .65rem .55rem !important; color:var(--terminal-accent) !important;
  font-size:.76rem; font-weight:750; letter-spacing:.1em; text-transform:uppercase;
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] .research-workflow-routes {
  display:grid !important; grid-template-columns:minmax(0,1fr); gap:.3rem !important;
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] :is(.research-workflow-link,.research-workflow-disabled) {
  min-height:2.9rem; width:auto; justify-content:flex-start; text-align:left;
  padding:.4rem .55rem; font-size:.91rem; font-weight:650;
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] .research-workspace-mode {
  margin-top:.6rem; border-top:1px solid var(--terminal-line);
}
.stApp .research-workflow-navigation[data-workspace-layout="rail"] .research-workspace-mode-links {
  position:static; width:auto;
}
.stApp .research-workflow-navigation .research-workflow-link {
  color:var(--terminal-text) !important; border:1px solid transparent !important; border-radius:.55rem !important;
}
.stApp .research-workflow-navigation .research-workflow-link:hover,
.stApp .research-workflow-navigation .research-workflow-link[aria-current="page"] {
  background:var(--terminal-raised) !important; color:var(--terminal-accent) !important;
  border-color:var(--terminal-line) !important;
}
.stApp .research-workflow-navigation .research-workflow-disabled { color:var(--terminal-muted) !important; opacity:1; }
.stApp .research-workspace-mode summary { color:var(--terminal-muted) !important; }
.stApp .research-workspace-mode-links {
  background:var(--terminal-panel) !important; border-color:var(--terminal-line) !important;
}
.stApp .research-workspace-mode-links a,
.stApp .research-workflow-evidence-current > strong { color:var(--terminal-accent) !important; }
.stApp .research-workflow-evidence-current { border-color:var(--terminal-line); background:var(--terminal-raised); }

.stApp:has(.research-workflow-navigation) :is(.research-task-header,.research-workspace-header) {
  padding:.75rem 0 .6rem !important; margin:0 0 .6rem !important;
  background:transparent !important; border:0 !important;
}
.stApp:has(.research-workflow-navigation) :is(.research-task-header,.research-workspace-header) h1 {
  color:var(--terminal-text) !important; font-size:clamp(1.8rem,3.4vw,2.8rem) !important;
  font-weight:740 !important; letter-spacing:-.045em !important; margin:0 0 .22rem !important;
}
.stApp:has(.research-workflow-navigation) :is(.research-task-header,.research-workspace-header) :is(p,summary,dt) {
  color:var(--terminal-muted) !important;
}
.stApp:has(.research-workflow-navigation) :is(.research-task-section-title,.st-key-research-company-search h2,.terminal-panel h2) {
  color:var(--terminal-text) !important; font-size:1.14rem !important; font-weight:720;
  letter-spacing:-.015em; margin:0 0 .45rem !important; padding:0 !important;
}
.stApp:has(.research-workflow-navigation) :is(.st-key-terminal-saved-research,.st-key-research-company-search,.terminal-panel) {
  min-width:0; padding:.85rem 1rem; background:var(--terminal-panel) !important;
  border:1px solid var(--terminal-line) !important; border-radius:.7rem !important; box-shadow:none !important;
}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search [data-testid="stTextInput"] input {
  background:var(--terminal-panel) !important; color:var(--terminal-text) !important;
}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search [data-testid="stTextInputRootElement"] {
  border:1px solid #789687 !important; border-radius:.48rem !important;
}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search input::placeholder {
  color:var(--terminal-muted) !important;
}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search [data-testid="stFormSubmitButton"] button {
  background:var(--terminal-accent) !important; color:#fff !important;
  border:1px solid var(--terminal-accent) !important; border-radius:.55rem !important;
}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search [data-testid="stFormSubmitButton"] button p {color:#fff !important;}
.stApp:has(.research-workflow-navigation) .st-key-research-company-search [data-testid="stFormSubmitButton"] button:hover {background:#103e33 !important;}
.stApp:has(.research-workflow-navigation) .company-scope-note {color:var(--terminal-muted) !important;}
.stApp:has(.research-workflow-navigation) .saved-sec-card {
  color:var(--terminal-text) !important; background:var(--terminal-bg) !important;
  border-color:var(--terminal-line) !important; border-radius:.55rem !important;
}
.stApp:has(.research-workflow-navigation) .saved-sec-empty {background:transparent !important; border:0; padding:.25rem 0;}
.stApp:has(.research-workflow-navigation) :is(.saved-sec-card,.saved-sec-empty) p {color:var(--terminal-muted) !important;}
.stApp:has(.research-workflow-navigation) :is(.saved-sec-card,.research-desk-secondary-actions,.terminal-panel,.research-task-details) a {
  color:var(--terminal-accent) !important;
}
.stApp:has(.research-workflow-navigation) :is(.research-desk-brief,.observation-recency-summary,.sr-answer-panel,.research-discover-scope) {
  color:var(--terminal-text) !important; background:var(--terminal-panel) !important; border-color:var(--terminal-line) !important;
}
.stApp:has(.research-workflow-navigation) [data-testid="stTabs"] [role="tab"] {
  color:var(--terminal-muted) !important; border:1px solid transparent;
  border-radius:.45rem .45rem 0 0; min-height:44px;
}
.stApp:has(.research-workflow-navigation) [data-testid="stTabs"] [role="tab"]:hover,
.stApp:has(.research-workflow-navigation) [data-testid="stTabs"] [role="tab"][aria-selected="true"] {
  color:var(--terminal-accent) !important; background:var(--terminal-raised) !important;
}
.stApp:has(.research-workflow-navigation) [data-testid="stTabs"] [role="tab"] :is(span,p) {color:inherit !important;}
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details {
  background:var(--terminal-panel) !important; border-color:var(--terminal-line) !important;
  border-radius:.55rem !important; box-shadow:none !important;
}
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details > summary {
  min-height:44px; color:var(--terminal-text) !important; background:var(--terminal-panel) !important;
}
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details > summary::after {
  content:""; flex:0 0 auto; width:.42rem; height:.42rem; margin-inline:.45rem .18rem;
  border-inline-end:1px solid currentColor; border-block-end:1px solid currentColor;
  transform:rotate(45deg);
}
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details[open] > summary::after {
  transform:rotate(225deg);
}
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details > summary:hover,
.stApp:has(.research-workflow-navigation) [data-testid="stExpander"] details[open] > summary {
  background:var(--terminal-raised) !important;
}

.terminal-panel-header {
  display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:.3rem .65rem;
  border-bottom:1px solid var(--terminal-line); padding-bottom:.42rem; margin-bottom:.55rem;
}
.stApp:has(.research-workflow-navigation) .terminal-panel-header h2 {margin:0 !important;}
.terminal-summary {display:grid; margin:0;}
.terminal-summary > div {
  display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); align-items:baseline; column-gap:.55rem;
  min-width:0; padding:.48rem 0; border-bottom:1px solid var(--terminal-line);
}
.terminal-summary dt {color:var(--terminal-muted); font-size:.81rem; line-height:1.3;}
.terminal-summary dd {
  margin:0; color:var(--terminal-text); font-size:.83rem; line-height:1.32; font-weight:650;
  font-variant-numeric:tabular-nums; overflow-wrap:anywhere; text-align:right;
}
.terminal-summary dd time {font-family:var(--terminal-mono);}
.terminal-summary small {grid-column:2; color:var(--terminal-muted); font-size:.73rem; text-align:right;}
.terminal-summary [data-attention="true"] dd {color:var(--terminal-attention);}
.terminal-summary [data-attention="true"] small {
  justify-self:end; padding:.06rem .35rem; color:var(--terminal-attention);
  background:var(--terminal-attention-bg); border-radius:.3rem;
}
.terminal-panel a.terminal-panel-link, .research-desk-secondary-actions a {
  display:inline-flex; align-items:center; min-height:44px; font-size:.83rem; text-underline-offset:3px;
}
.stApp:has(.research-workflow-navigation) :is(a,button,summary,input,select,textarea,[role="combobox"]):focus-visible {
  outline:3px solid var(--terminal-accent) !important; outline-offset:2px;
}
@media(forced-colors:active) {
  .stApp:has(.research-workflow-navigation) :is(a,button,summary,input,select,textarea,[role="combobox"]):focus-visible {
    outline-color:Highlight !important;
  }
  .stApp .research-workflow-navigation .research-workflow-link[aria-current="page"] {border-color:Highlight !important;}
}
@media(max-width:680px) {
  .stApp:has(.research-workflow-navigation) [data-testid="stMain"] [data-testid="stMainBlockContainer"] {padding:0 .7rem 2rem !important;}
  .stApp .research-workflow-navigation {min-height:0; padding:.3rem .35rem !important;}
  .stApp .research-workspace-brand strong {font-size:.88rem;}
  .stApp .research-workspace-brand strong::before {inline-size:1.7rem; block-size:1.7rem;}
}
@media(max-width:760px) {
  .personal-research-masthead {min-height:4rem;}
  .st-key-personal-research-layout > [data-testid="stHorizontalBlock"],
  .st-key-personal-research-layout > [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {
    grid-template-columns:minmax(0,1fr); gap:.9rem !important;
  }
  .stApp .research-workflow-navigation[data-workspace-layout="rail"] .research-workflow-routes {
    grid-template-columns:repeat(2,minmax(0,1fr));
  }
  .stApp .research-workflow-navigation[data-workspace-layout="rail"] .personal-workflow-title {display:none;}
}
@media(max-width:420px) {
  .personal-research-scope {font-size:.7rem; padding-inline:.45rem;}
  .stApp .personal-research-masthead .research-workspace-brand strong {gap:.48rem; font-size:.9rem;}
  .stApp .personal-research-masthead .research-workspace-brand strong::before {inline-size:1.9rem; block-size:1.9rem;}
}
</style>"""


def desk_evidence_dates_html(prices: ObservationRecency | None) -> str:
    """Show the observation cutoff from the selected profile's local price file."""
    price_date = f'<time>{escape(prices.through_date)}</time>' if prices and prices.through_date else "Unavailable"
    historical = prices is not None and prices.state == "stale_review_only"
    price_status = '<small>Historical only</small>' if historical else ""
    return (
        '<section class="terminal-panel" aria-label="Local evidence dates">'
        '<div class="terminal-panel-header"><h2>Local evidence dates</h2></div>'
        '<dl class="terminal-summary">'
        f'<div data-attention="{str(historical).lower()}">'
        f'<dt>Latest date in the local price file</dt><dd>{price_date}</dd>{price_status}</div></dl>'
        '<a class="terminal-panel-link" href="?mode=research&amp;page=data-health" target="_self">'
        'Inspect data coverage</a></section>'
    )
