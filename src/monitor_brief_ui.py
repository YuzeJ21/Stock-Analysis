"""Private watchlist, research calendar and journal summaries. No provider calls."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

from src.monitor_brief import (
    check_predates_baseline, has_filing_baseline, note_query, price_review, review_events, saved_changes,
)
from src.personal_research_list import FilingUpdates

_STYLE = """
<style>
.sr-brief {--ink:var(--terminal-text,#152b24);--muted:var(--terminal-muted,#496056);
 --line:var(--terminal-line,#d3e0d7);--accent:var(--terminal-accent,#144c3d);
 background:var(--terminal-panel,#fff);color:var(--ink);border:1px solid var(--line);
 border-radius:12px;overflow:hidden;margin:0 0 .3rem;font-variant-numeric:tabular-nums}
.sr-brief header {display:flex;flex-wrap:wrap;align-items:baseline;justify-content:space-between;
 padding:.9rem 1rem;gap:.35rem;border-top:4px solid var(--accent)}
.sr-brief header strong {font-size:1.18rem;line-height:1.25;letter-spacing:-.02em}
.sr-brief small,.sr-brief span {font-size:.82rem;line-height:1.42;color:var(--muted)}
.sr-brief small {display:block;overflow-wrap:anywhere}
.sr-brief .sr-line {display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1.1fr) repeat(3,minmax(0,.7fr)) minmax(0,1.5fr);
 gap:.6rem;align-items:center;padding:.7rem 1rem;border-top:1px solid var(--line)}
.sr-brief .sr-labels {background:var(--terminal-raised,#e8f3ed);padding-block:.4rem}
.sr-brief .sr-line>div {min-width:0;overflow-wrap:anywhere;font-size:.93rem}
.sr-brief .sr-figure {text-align:right}
.sr-brief .sr-status {padding-left:.35rem}
.sr-brief a {color:var(--accent)!important;text-decoration:underline;text-underline-offset:3px}
.sr-brief a:focus-visible {outline:3px solid currentColor;outline-offset:3px}
.sr-brief .sr-mobile-label {display:none}
.sr-brief .sr-hint {padding:.55rem 1rem;border-top:1px solid var(--line)}
@media(max-width:900px){
 .sr-brief .sr-line {grid-template-columns:repeat(6,minmax(0,1fr));gap:.45rem;padding:.8rem}
 .sr-brief .sr-labels {display:none}
 .sr-brief .sr-company,.sr-brief .sr-close {grid-column:span 3}
 .sr-brief .sr-status {grid-column:span 6;padding-left:0}
 .sr-brief .sr-change {grid-column:span 2;text-align:left}
 .sr-brief .sr-mobile-label {display:block}
 .sr-brief .sr-company a {display:inline-flex;align-items:center;min-height:44px}
}
</style>
"""


def _link(query, text):
    return f'<a target="_self" href="?{escape(urlencode(query))}">{escape(text)}</a>'


def _check_state(checked, quote):
    if not checked:
        return "not yet checked"
    sources = {checked["filing_status"], checked["price_status"]}
    if ("unavailable" in sources or checked.get("filing_comparison_incomplete")
            or (checked.get("close_date") and checked["price_status"] == "checked" and not quote.source)):
        return "with source issues"
    if "not_attempted" in sources:
        return "deferred"
    if "stale" in sources:
        return "with older closes"
    return "checked"


def _priority(evidence, follow, update, checked, today):
    if follow.journal_due and follow.journal_due <= today.isoformat():
        return "Review due", note_query(evidence.issuer)
    if follow.journal and follow.journal.review_prompt:
        return "Review thesis", note_query(evidence.issuer)
    if update.periodic or update.current_reports:
        return "New filing", evidence.workbench_query
    if follow.open_questions:
        return "Open question", follow.open_questions[0].workbench_query
    if checked and (checked["price_status"] != "checked" or checked["filing_status"] != "checked"):
        return "Check sources", evidence.workbench_query
    if evidence.status == "no_saved_filing":
        return "Save a baseline", None
    if evidence.status in {"unavailable", "withheld", "ordering_unverified", "historical_pair"}:
        return "Check evidence", evidence.workbench_query
    if evidence.comparison:
        return "Compare filings", evidence.workbench_query
    return "Saved filing", evidence.workbench_query


def watchlist_html(rows, updates, checks, *, today):
    """Render only already scoped observations. Do not join by ticker alone."""
    lines = []
    coverage = Counter()
    filed = due = missing = earlier = 0
    has_prices = False
    for issuer, evidence, follow in rows:
        if issuer != evidence.issuer:
            continue
        key = issuer.ticker, issuer.sec_cik
        checked = checks.get(key)
        quote = price_review(issuer, checked, today)
        coverage[_check_state(checked, quote)] += 1
        has_baseline = has_filing_baseline(issuer, evidence)
        missing += int(not has_baseline)
        update = FilingUpdates()
        older_check = False
        if has_baseline and checked and checked["filing_status"] == "checked":
            older_check = check_predates_baseline(issuer, evidence, checked.get("filing_success_at"))
            if older_check:
                earlier += 1
            else:
                update = updates.get(key, update)
        has_prices |= bool(quote.source)
        filed += int(bool(update.periodic or update.current_reports))
        due += int(bool(follow.journal_due and follow.journal_due <= today.isoformat()))
        label, query = _priority(evidence, follow, update, checked, today)
        action = _link(query, issuer.ticker) if query else escape(issuer.ticker)
        title = issuer.title if issuer.title != issuer.ticker else f"CIK {issuer.sec_cik}"
        status = escape(label)
        if older_check:
            status += "<small>SEC check predates saved evidence</small>"
        if follow.journal_due:
            status += f'<small>Review · {escape(follow.journal_due)}</small>'
        elif evidence.current:
            status += f'<small>{escape(evidence.current.form)} · {escape(evidence.current.filed)}</small>'
        if evidence.valuation:
            saved = evidence.valuation
            status += '<small>' + _link(saved.query, f"{saved.label} · {saved.saved_on}") + '</small>'
        amount = escape(quote.amount)
        if quote.source:
            amount = f'<a href="{escape(quote.source)}" rel="noopener noreferrer" target="_blank">{amount}</a>'
        annotations = escape(" · ".join(quote.periods))
        moves = "".join(
            f'<div class="sr-figure sr-change" title="{annotations}"><small class="sr-mobile-label">{n}*</small>'
            f'{escape(value)}</div>' for n, value in zip(("1 session", "5 sessions", "21 sessions"), quote.changes)
        )
        lines.append(f'<div class="sr-line"><div class="sr-company"><b>{action}</b><small>{escape(title)}</small></div>'
                     f'<div class="sr-figure sr-close">{amount}<small>{escape(quote.date_label)}</small></div>'
                     f'{moves}<div class="sr-status">{status}</div></div>')
    counts = [f"{len(lines)} tracked"]
    for state in ("checked", "not yet checked", "deferred", "with source issues", "with older closes"):
        if coverage[state]:
            counts.append(f"{coverage[state]} {state}")
    if filed:
        counts.append(f"{filed} with new filings")
    if due:
        counts.append(f"{due} review{'s' if due != 1 else ''} due")
    hints = []
    if missing:
        hints.append(f"{missing} without a verified filing baseline. Save a Workbench snapshot with SEC filings "
                     "to compare future changes.")
    if earlier:
        hints.append(f"{earlier} with a newer saved observation. Refresh in Latest filings and prices to compare.")
    if coverage["not yet checked"] or coverage["deferred"] or coverage["with source issues"]:
        hints.append("Open Latest filings and prices to check your list. No automatic requests.")
    if has_prices:
        hints.append("* Yahoo USD price changes require consecutive US trading closes. Adjustment basis unverified. "
                     "A dash means the comparison is missing, historical or crosses a split.")
    hint = f'<small class="sr-hint">{" ".join(hints)}</small>' if hints else ""
    return (_STYLE + '<section class="sr-brief" aria-label="My watchlist">'
            f'<header><strong>My watchlist</strong><span>{" · ".join(counts)}</span></header>'
            '<div class="sr-line sr-labels"><span>Company</span><span class="sr-figure">Close · USD</span>'
            '<span class="sr-figure">1 session*</span><span class="sr-figure">5 sessions*</span>'
            '<span class="sr-figure">21 sessions*</span><span class="sr-status">Research</span></div>'
            + "".join(lines) + hint + '</section>')


def _render_events(st, events):
    for event in events:
        # Owner text and arbitrary reference strings never enter Markdown or an href.
        st.text(f"{event.day} · {event.ticker} · {event.category} · {event.detail}", width="stretch")
        if event.url:
            st.link_button(f"Open {event.ticker} {event.detail} · {event.day}", event.url)
        else:
            st.text(f"Source · {event.source}", width="stretch")
            if event.category == "Saved research":
                with st.container(horizontal=True):
                    st.button(f"Reopen {event.ticker} observation from {event.day}",
                              key="brief-snapshot:" + event.query["research_snapshot"],
                              on_click=st.query_params.from_dict, args=(event.query,))
                    if event.previous_query:
                        st.button(f"Previous {event.ticker} assumptions",
                                  key="brief-previous:" + event.query["research_snapshot"],
                                  on_click=st.query_params.from_dict, args=(event.previous_query,))


def _render_journal(st, issuer, follow):
    journal = follow.journal
    if not journal or not journal.current_thesis:
        if follow.note_status == "unavailable":
            st.warning("The saved journal could not be verified.")
        return
    st.markdown("**Thesis monitor**")
    st.text(journal.current_thesis.summary, width="stretch")
    if journal.latest_thesis_review:
        decision = journal.latest_thesis_review
        st.text(f"{journal.thesis_disposition} · {decision.recorded_at[:10]} · {decision.summary}", width="stretch")
    if journal.confidence_history:
        st.caption(f"Last recorded confidence · {journal.confidence_history[-1][1]:.0%}")
    st.caption(f"Last entry {journal.latest_reviewed_at[:10]} · {len(journal.supporting_evidence)} supporting · "
               f"{len(journal.conflicting_evidence)} conflicting · {len(journal.invalidation_conditions)} invalidation conditions")
    for label, entries in (("Supports", journal.supporting_evidence), ("Challenges", journal.conflicting_evidence),
                           ("Revisit if", journal.invalidation_conditions)):
        if entries:
            row = entries[-1]
            st.text(f"{label} · {row.summary} · {row.source_ref or 'Journal'}", width="stretch")
    if follow.journal_due:
        st.caption(f"Next review · {follow.journal_due}")
    st.button(f"Open {issuer.ticker} journal", key="brief-notes:" + issuer.sec_cik,
              on_click=st.query_params.from_dict, args=(note_query(issuer),))


def render_brief(st, rows, updates, checks, *, profile_key, project_root):
    today = datetime.now(timezone.utc).date()
    st.html(watchlist_html(rows, updates, checks, today=today))
    from src.holdings_review_ui import render_holdings
    render_holdings(st, rows, updates, checks, profile_key=profile_key, project_root=project_root)
    with st.expander("Research brief and upcoming events", key="monitor-brief:" + profile_key,
                     on_change="rerun") as panel:
        if not panel.open:
            return
        period = st.radio("Summary period", ("Daily", "Weekly", "Monthly"), horizontal=True,
                          key="monitor-period:" + profile_key)
        days = {"Daily": 1, "Weekly": 7, "Monthly": 30}[period]
        selected = st.selectbox("Company", [None] + [issuer for issuer, _, _ in rows],
                                format_func=lambda i: f"{i.ticker} · {i.title} · {i.sec_cik}" if i else "All tracked",
                                key="brief-company:" + profile_key)
        scope = [row for row in rows if selected is None or row[0] == selected]
        recent, next_up = review_events(scope, updates, today=today, days=days)
        changes = []
        for issuer, _, _ in scope:
            try:
                changes.extend(saved_changes(issuer, profile_key, project_root=project_root, today=today, days=days))
            except (OSError, TypeError, ValueError):
                st.warning(f"{issuer.ticker} · Saved changes could not be verified.")
        recent = sorted((*recent, *changes), key=lambda event: (-event.day.toordinal(), event.ticker))
        st.caption(f"{today - timedelta(days=days - 1)} through {today} UTC · Latest saved filing and checked updates, "
                   "dated notes and outcomes. Coverage depends on what you saved and checked.")
        st.markdown("**What changed**")
        if not recent:
            st.caption("No dated events found in this window.")
        if len(recent) > 12:
            page = st.number_input("Page of changes", min_value=1, max_value=(len(recent)+11)//12,
                                   key=f"brief-page:{profile_key}:{days}:{selected.sec_cik if selected else 'all'}")
            st.caption(f"{len(recent)} changes · 12 per page")
            recent = recent[12*(page-1):12*page]
        _render_events(st, recent)
        st.markdown("**Upcoming events and reviews**")
        if not next_up:
            st.caption("No supported upcoming events or scheduled reviews in these notes.")
        if len(next_up) > 12:
            page = st.number_input("Page of upcoming events", min_value=1, max_value=(len(next_up)+11)//12,
                                   key=f"event-page:{profile_key}:{selected.sec_cik if selected else 'all'}")
            st.caption(f"{len(next_up)} events · 12 per page")
            next_up = next_up[12*(page-1):12*page]
        _render_events(st, next_up)
        st.markdown("**Open research and sources**")
        for issuer, evidence, follow in scope:
            st.text(f"{issuer.ticker} · {issuer.title}", width="stretch")
            checked = checks.get((issuer.ticker, issuer.sec_cik))
            if checked:
                quote = price_review(issuer, checked, today)
                if quote.periods:
                    st.caption("Close change = ending close ÷ starting close − 1. " + " · ".join(quote.periods))
                for kind, label in (("filing", "SEC"), ("price", "Yahoo")):
                    last = checked.get(kind + "_success_at") or "No successful check"
                    message = checked.get(kind + "_message") or checked[kind + "_status"].replace("_", " ")
                    st.text(f"{label} · {message} · Last success {last}", width="stretch")
            if evidence.comparison and evidence.baseline and evidence.current:
                from src.sec_research_review_ui import LABELS
                st.caption(f"Saved comparison · {evidence.baseline.form} filed {evidence.baseline.filed}"
                           f" → {evidence.current.form} filed {evidence.current.filed}")
                for figure in evidence.comparison.figures:
                    if figure.status in {"changed", "increased", "decreased", "differs_at_baseline_precision"}:
                        st.text(f"{LABELS[figure.field]} · {figure.previous} → {figure.current}", width="stretch")
            if evidence.workbench_query:
                st.button(f"Open {issuer.ticker} evidence", key="brief-evidence:" + issuer.sec_cik,
                          on_click=st.query_params.from_dict, args=(evidence.workbench_query,))
            _render_journal(st, issuer, follow)
