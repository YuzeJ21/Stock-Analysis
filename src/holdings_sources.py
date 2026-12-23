"""Find dated citations and open filing questions across the current local holdings."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_fundamentals import _inventory
from src.holdings_profile import positions_enabled
from src.holdings_review import money
from src.personal_research_list import question_stamp


@dataclass(frozen=True)
class SourceItem:
    ticker: str
    day: str
    category: str
    detail: str
    url: str = ""
    query: dict | None = None


def _filings(issuer, inventory, cutoff):
    evidence = _inventory(issuer, inventory, cutoff)
    if not evidence:
        return
    filings = list(evidence["latest"].values())
    filings.extend(row["anchor"] for row in evidence["review_triggers"]
                   if row["trigger_type"] in {"reported_earnings_filing", "current_report_filing"})
    seen = set()
    for anchor in filings:
        if not anchor or anchor["accession"] in seen:
            continue
        seen.add(anchor["accession"])
        label = (f"Period ended {anchor['period_end']}" if anchor["period_end"]
                 else f"Report date {anchor['report_date']}")
        detail = f"{anchor['form']} · {label} · {anchor['accession']} · Checked {evidence['observed_at'][:10]}"
        yield SourceItem(issuer.ticker, anchor["filed"], "SEC filing", detail, anchor["source_url"])


def thesis_documents(issuer, evidence, row, *, now):
    """Keep all newer forms, anchored to the exact submissions check and saved baseline."""
    if (not row or row.get("status") != "checked" or (row["ticker"], row["sec_cik"]) != (issuer.ticker, issuer.sec_cik)
            or issuer != evidence.issuer or evidence.saved_inventory.unavailable):
        return []
    saved = _inventory(issuer, evidence.saved_inventory.inventory, now)
    current = _inventory(issuer, row.get("_filing_inventory"), now)
    if (not saved or not current or row.get("_saved_baseline") != (saved["packet_digest"], False)
            or row.get("observed_at") != current["observed_at"]
            or _utc_timestamp(current["observed_at"]) < _utc_timestamp(saved["observed_at"])):
        return []
    documents = []
    for filing in row.get("filings", ()):
        anchor = current["latest"].get(filing["kind"])
        if anchor and filing["status"] == "newer_than_saved" and filing["current"] == anchor:
            documents.append(anchor)
    for report in row.get("current_reports", ()):
        if report["status"] == "filed_since_saved" and report["anchor"] in current["earnings_reports"]:
            documents.append(report["anchor"])
    return sorted(documents, key=lambda item: _utc_timestamp(item["accepted_at"]), reverse=True)


def render_thesis_documents(st, issuer, evidence, row, *, now):
    documents = thesis_documents(issuer, evidence, row, now=now)
    if not documents:
        st.caption("The filing change could not be matched to the saved baseline. Check Latest filings and prices.")
        return
    observed = _utc_timestamp(row["observed_at"])
    st.caption(f"Filings since the saved baseline · SEC checked {observed:%Y-%m-%d %H:%M} UTC")
    if now - observed > timedelta(hours=24):
        st.caption("This check is over 24 hours old. Refresh in Monitor to check for later filings.")
    for anchor in documents:
        period = f" · Period ended {anchor['period_end']}" if anchor["period_end"] else ""
        st.link_button(f"Open {issuer.ticker} {anchor['form']} · Filed {anchor['filed']}{period}",
                       anchor["source_url"], key=f"hp-sec-{issuer.sec_cik}-{anchor['accession']}")


def question_items(issuer, follow, *, today):
    """Only offer the exact pair from this issuer's current open decisions."""
    cutoff = min(datetime.now(timezone.utc), datetime.combine(today, time.max, tzinfo=timezone.utc))
    for question in follow.open_questions:
        stamp = question_stamp(issuer, question, cutoff=cutoff)
        if not stamp:
            continue
        detail = f"{question.prior.period_end} → {question.current.period_end} · {question.text}"
        yield SourceItem(issuer.ticker, stamp.date().isoformat(), "Open question", detail, query=question.workbench_query)


def _open_question(st, item, key):
    # Evaluate the click after the current holdings and decisions have been reloaded.
    if st.button(f"Open {item.ticker} filing pair", key=key):
        st.query_params.from_dict(item.query)
        st.rerun()


def render_thesis_questions(st, issuer, follow, *, today):
    items = list(question_items(issuer, follow, today=today))
    if len(items) != len(follow.open_questions) or follow.question_scope_status in {"incomplete", "unavailable"}:
        st.caption("Some filing questions could not be verified. Check the saved filing evidence in Monitor.")
    if not items:
        return
    scope = sha256(repr(items).encode()).hexdigest()[:20]
    start = 0
    if len(items) > 3:
        start = st.selectbox(f"{issuer.ticker} open questions", list(range(0, len(items), 3)),
                             format_func=lambda i: f"{i + 1}–{min(i + 3, len(items))} of {len(items)}",
                             key="hp-question-page-" + scope)
    for index, item in enumerate(items[start:start + 3], start):
        st.caption(f"Open filing question · {item.day}")
        st.text(item.detail, width="stretch")
        _open_question(st, item, f"hp-thesis-pair-{scope}-{index}")


def source_items(issuers, rows, summaries, inventories, *, today, prior_checks=()):
    """Use verified Monitor inputs and already validated private disclosures. No outbound lookup."""
    cutoff = min(datetime.now(timezone.utc), datetime.combine(today, time.max, tzinfo=timezone.utc))
    follows = {(i.ticker, i.sec_cik): follow for i, _, follow in rows}
    items = []
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        if key not in prior_checks:
            items.extend(_filings(issuer, inventories.get(key), cutoff))
        summary = summaries.get(key)
        if summary:
            for day, note, url in summary["facts"]:
                items.append(SourceItem(issuer.ticker, day.isoformat(), "Disclosure note", note, url))
            for quarter in summary["history"]:
                text = "Diluted EPS " + money(quarter["eps"])
                if quarter["effect"] is not None:
                    text += f" · {quarter['reason']} · Effect {money(quarter['effect'], signed=True)}"
                items.append(SourceItem(issuer.ticker, quarter["end"].isoformat(), "Quarter end",
                                        text, quarter["source"]))
        follow = follows.get(key)
        if follow:
            items.extend(question_items(issuer, follow, today=today))
    return sorted(items, key=lambda item: item.day, reverse=True)


def search_sources(items, term, ticker=None, category=None):
    words = term.casefold().split()
    matches = []
    for item in items:
        if (ticker and item.ticker != ticker) or (category and item.category != category):
            continue
        text = " ".join((item.ticker, item.category, item.day, item.detail)).casefold()
        if all(word in text for word in words):
            matches.append(item)
    return matches


def render_source_search(st, issuers, rows, summaries, inventories, *, today, profile_key, prior_checks=()):
    if not positions_enabled(profile_key) or not issuers:
        return
    with st.expander("Search holdings evidence", key="hp-search-sources", on_change="rerun") as panel:
        if not panel.open:
            return
        st.caption("Search saved SEC filing details, transcribed notes, quarterly EPS and open filing questions. "
                   "This local search excludes document bodies and transcripts. Dates describe the filing, note, "
                   "quarter end or question. Transcriptions remain independent of Workbench verification.")
        items = source_items(issuers, rows, summaries, inventories, today=today, prior_checks=prior_checks)
        missing = [i.ticker for i in issuers if not any(entry.ticker == i.ticker for entry in items)]
        if missing:
            st.caption("No searchable records for " + ", ".join(missing) + ".")
        if not items:
            return
        scope = sha256(repr([(i.ticker, i.sec_cik) for i in issuers]).encode()).hexdigest()[:16]
        term = st.text_input("Find a term, form or date", max_chars=120, key="hp-find-" + scope)
        a, b = st.columns(2)
        ticker = a.selectbox("Holding", [None, *(i.ticker for i in issuers)], key="hp-match-" + scope,
                             format_func=lambda value: value or "All holdings")
        category = b.selectbox("Record type", [None, *sorted({i.category for i in items})],
                               key="hp-kind-" + scope, format_func=lambda value: value or "All types")
        matches = search_sources(items, term, ticker, category)
        st.caption(f"{len(matches)} of {len(items)} records · Newest first")
        if not matches:
            st.caption("No match in the saved records. Try fewer terms or clear the filters.")
            return
        key = sha256(repr((scope, term, ticker, category, matches)).encode()).hexdigest()[:20]
        start = 0
        if len(matches) > 8:
            start = st.selectbox("Show results", list(range(0, len(matches), 8)), key="hp-source-page-" + key,
                                 format_func=lambda p: f"{p + 1}–{min(p + 8, len(matches))}")
        for index, item in enumerate(matches[start:start + 8], start):
            with st.container(border=True):
                st.caption(f"{item.ticker} · {item.category} · {item.day}")
                st.text(item.detail, width="stretch")
                if item.query:
                    _open_question(st, item, f"hp-open-question-{key}-{index}")
                elif item.url:
                    st.link_button(f"Open {item.ticker} source · {item.day}", item.url,
                                   key=f"hp-open-source-{key}-{index}")
