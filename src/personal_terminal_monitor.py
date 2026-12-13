"""Layout and presentation for the personal Monitor work queues."""

EMPTY_FILING_REVIEWS_HTML = """
<section class="terminal-monitor-empty-filing">
  <h3 class="terminal-monitor-empty-filing-title">SEC filing reviews</h3>
  <p>No saved SEC filing reviews in this profile.</p>
</section>
"""

MONITOR_TERMINAL_STYLE = """<style>
.stApp:has(.terminal-monitor-status) {
    --monitor-canvas: var(--terminal-bg, #f4f7f3);
    --monitor-panel: var(--terminal-panel, #fff);
    --monitor-border: var(--terminal-line, #d3e0d7);
    --monitor-ink: var(--terminal-text, #152b24);
    --monitor-muted: var(--terminal-muted, #496056);
    --monitor-accent: var(--terminal-accent, #144c3d);
    --monitor-attention: var(--terminal-attention, #775112);
}
.st-key-personal-monitor-grid [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-monitor-follow-up-panel) {
    display: grid !important;
    grid-template-columns: minmax(0, 5fr) minmax(0, 6fr);
    gap: 12px !important;
    align-items: start;
}
.st-key-personal-monitor-grid [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-monitor-follow-up-panel) > [data-testid="stColumn"] {
    width: auto !important;
    min-width: 0 !important;
}
.st-key-personal-monitor-grid [data-testid="stVerticalBlock"] {gap: .6rem !important;}
.st-key-monitor-follow-up-panel, .st-key-monitor-saved-work-panel {
    min-width: 0;
    background: var(--monitor-panel);
    border: 1px solid var(--monitor-border);
    border-radius: 4px;
    padding: .85rem !important;
    color: var(--monitor-ink);
}
.st-key-monitor-saved-work-panel .research-task-section-title,
.st-key-monitor-follow-up-panel .research-task-section-title {
    color: var(--monitor-ink) !important;
    font-size: 1.12rem !important;
    margin: 0 !important;
}
.terminal-monitor-status {
    display: grid;
    gap: .3rem;
    padding: .68rem .8rem;
    background: var(--monitor-canvas);
    border: 1px solid var(--monitor-border);
    border-left: 3px solid var(--monitor-border);
    border-radius: 5px;
}
.terminal-monitor-status[data-monitor-process-state="follow-up"] {border-left-color: var(--monitor-attention);}
.terminal-monitor-status strong, .signal-grid.evidence-monitor-grid .signal-kicker {
    color: var(--monitor-muted) !important;
    font: 650 .73rem/1.4 ui-monospace, SFMono-Regular, Consolas, monospace !important;
    letter-spacing: .055em;
    text-transform: uppercase;
}
.terminal-monitor-status[data-monitor-process-state="follow-up"] strong {color: var(--monitor-attention) !important;}
.terminal-monitor-status p {
    margin: 0 !important;
    color: var(--monitor-ink) !important;
    font-size: 1.04rem !important;
    font-weight: 650;
    line-height: 1.32;
}
.terminal-monitor-boundary {
    margin: .4rem 0 0 !important;
    color: var(--monitor-muted) !important;
    font-size: .76rem !important;
}
.st-key-monitor-follow-up-panel .research-monitor-freshness {
    margin: 0 !important;
    color: var(--monitor-ink) !important;
    font-size: .83rem !important;
}
.st-key-monitor-follow-up-panel .research-monitor-freshness a {
    color: var(--monitor-accent) !important;
    font-weight: 650;
    white-space: normal;
}
.signal-grid.evidence-monitor-grid {gap: .4rem; margin: 0 !important;}
.signal-grid.evidence-monitor-grid .signal-card {
    min-width: 0;
    padding: .58rem .64rem;
    background: var(--monitor-canvas) !important;
    border: 1px solid var(--monitor-border) !important;
    border-radius: 5px;
    box-shadow: none;
    overflow-wrap: anywhere;
}
.signal-grid.evidence-monitor-grid .signal-card:last-child {grid-column: 1 / -1;}
.signal-grid.evidence-monitor-grid .signal-title {
    color: var(--monitor-ink) !important;
    font-size: .9rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
}
.signal-grid.evidence-monitor-grid .signal-body {color: var(--monitor-muted) !important;}
.signal-grid.evidence-monitor-grid .signal-footer {gap: .25rem .4rem; margin-top: .35rem;}
.signal-grid.evidence-monitor-grid .tiny-badge {
    padding: .06rem .38rem;
    background: var(--monitor-panel) !important;
    border: 1px solid var(--monitor-border) !important;
    border-radius: 4px;
    color: var(--monitor-muted) !important;
    font: 500 .71rem/1.4 ui-monospace, SFMono-Regular, Consolas, monospace;
}
.st-key-monitor-saved-work-panel :is(.st-key-monitor-file-reviews, .st-key-monitor-saved-snapshots, .st-key-monitor-saved-notes) {
    min-width: 0;
    padding: .65rem .7rem !important;
    background: var(--monitor-canvas);
    border: 1px solid var(--monitor-border);
    border-radius: 5px;
    overflow-wrap: anywhere;
}
.st-key-monitor-saved-work-panel h3 {
    margin: 0 !important;
    padding: 0 !important;
    color: var(--monitor-ink) !important;
    font-size: .92rem !important;
    font-weight: 680;
    line-height: 1.25;
}
.st-key-monitor-saved-work-panel [data-testid="stCaptionContainer"] p,
.terminal-monitor-empty-filing p {
    margin: 0 !important;
    color: var(--monitor-muted) !important;
    font-size: .78rem !important;
    line-height: 1.4;
}
.terminal-monitor-empty-filing {display: grid; gap: .22rem;}
.st-key-monitor-file-reviews:has(h3:not(.terminal-monitor-empty-filing-title), [data-testid="stAlert"]) .terminal-monitor-empty-filing {
    display: none;
}
.stApp:has(.terminal-monitor-status) :is(.research-discipline-table-wrap, .research-discipline-identity-table-wrap) {
    border: 1px solid var(--monitor-border);
    border-radius: 6px;
    margin: 0;
}
.stApp:has(.terminal-monitor-status) :is(.research-discipline-table, .research-discipline-identity-table) {
    background: var(--monitor-canvas);
    color: var(--monitor-ink);
    font-variant-numeric: tabular-nums;
}
.stApp:has(.terminal-monitor-status) :is(.research-discipline-table, .research-discipline-identity-table) thead th {
    background: var(--monitor-panel) !important;
    color: var(--monitor-muted) !important;
    border-bottom-color: var(--monitor-border);
}
.stApp:has(.terminal-monitor-status) :is(.research-discipline-table, .research-discipline-identity-table) tbody :is(th, td) {
    background: var(--monitor-canvas) !important;
    color: var(--monitor-ink) !important;
    border-bottom-color: var(--monitor-border);
}
.stApp:has(.terminal-monitor-status) [data-testid="stExpander"] details {
    border-color: var(--monitor-border);
    border-radius: 6px;
}
.stApp:has(.terminal-monitor-status) [data-testid="stExpander"] summary {min-height: 44px;}
@media (max-width: 1099px) {
    .st-key-personal-monitor-grid [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-monitor-follow-up-panel) {
        grid-template-columns: minmax(0, 1fr);
    }
}
@media (max-width: 520px) {
    .st-key-monitor-follow-up-panel, .st-key-monitor-saved-work-panel {padding: .62rem;}
}
</style>"""
