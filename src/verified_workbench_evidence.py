"""Compare retained issuer evidence and export a qualified current filing brief."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
import re

from src.commercial_source_rights import load_source_rights_registry, review_commercial_field_scope
from src.company_sec_online_preview import (
    OPERATING_COMPONENT_CONCEPTS,
    REVENUE_CONCEPTS,
    _finite_direct_number,
    _iso_date,
    _utc_timestamp,
)
from src.online_company_identity import _mode_reason
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import (
    MAX_SNAPSHOTS_PER_SCOPE,
    list_research_context_scopes,
    list_research_contexts,
    load_research_context,
)
from src.sec_quarterly_history import RIGHTS
from src.workspace_authorization import protected_workspace_mode


_FIELDS = {
    'revenue': ('Revenue', REVENUE_CONCEPTS),
    'operating_income': ('Operating income', OPERATING_COMPONENT_CONCEPTS['operating_income']),
    'cash_from_operations': ('Operating cash flow', OPERATING_COMPONENT_CONCEPTS['cash_from_operations']),
    'capital_expenditures': ('Capital expenditures', OPERATING_COMPONENT_CONCEPTS['capital_expenditures']),
}
_PERIOD_DAYS = {'annual': (300, 430), 'quarterly': (70, 105)}
_FISCAL_PERIOD_LABELS = {'annual': 'Fiscal year', 'quarterly': 'Direct quarter'}


@dataclass(frozen=True)
class SavedIssuerSelection:
    ticker: str
    sec_cik: str
    snapshot_id: str


@dataclass(frozen=True)
class FilingFact:
    value: int | float
    definition: tuple[str, str]


@dataclass(frozen=True)
class FilingPeriod:
    kind: str
    start: str
    end: str
    currency: str
    form: str
    accession: str
    filed: str
    source_url: str
    observed_at: str
    facts: dict[str, FilingFact]

    @property
    def duration(self):
        return self.kind, self.start, self.end


def _private_evidence_available():
    return not protected_workspace_mode() and _mode_reason('research') is None


def accession_counts(inventory):
    """Count filing records in a validated inventory, including missing documents."""
    counts = Counter(item['accession'] for period in inventory['periods'].values() for item in period)
    for key in ('earnings_reports', 'metadata_gaps'):
        counts.update(item['accession'] for item in inventory.get(key, ()))
    return counts


def _facts_receipt(context, source_url, as_of):
    receipts = context.get('source_receipts')
    if not isinstance(receipts, list):
        return None
    matches = []
    for receipt in receipts:
        if (not isinstance(receipt, Mapping) or receipt.get('source') != 'companyfacts_identity'
                or receipt.get('status') != 'source_matched' or receipt.get('source_url') != source_url
                or not re.fullmatch('[a-f0-9]{64}', str(receipt.get('payload_sha256') or ''))):
            continue
        observed = _utc_timestamp(receipt.get('observed_at'))
        if observed is not None and timedelta(0) <= as_of - observed <= timedelta(hours=24):
            matches.append(observed)
    return matches[0] if len(matches) == 1 else None


def _direct_facts(row, source_url, observed):
    fields = row.get('fields')
    if not isinstance(fields, Mapping):
        return {}
    result = {}
    for name, (_, concepts) in _FIELDS.items():
        fact = fields.get(name)
        if not isinstance(fact, Mapping):
            continue
        definition = fact.get('taxonomy'), fact.get('concept')
        if (not all(isinstance(key, str) for key in definition) or definition not in concepts
                or fact.get('field') != name or fact.get('unit') != row['currency']
                or not _finite_direct_number(fact.get('value')) or fact.get('rights_status') != RIGHTS
                or fact.get('source_ref') != source_url
                or _utc_timestamp(fact.get('observed_at') or fact.get('observed_at_utc')) != observed
                or any(fact.get(key) != row.get(key) for key in ('period_start', 'period_end', 'accession', 'filed', 'form'))):
            continue
        result[name] = FilingFact(fact['value'], definition)
    return result


def _filing_source(row, state, filings, *, current_only):
    anchor = state.get('anchor')
    if not isinstance(anchor, Mapping) or anchor not in filings:
        return None
    matches = [filing for filing in filings if all(
        filing[field] == row.get(field) for field in ('accession', 'filed', 'form'))]
    if len(matches) != 1:
        return None
    filing = matches[0]
    if filing == anchor and filing['period_end'] == row['period_end']:
        return filing
    if (not current_only and state.get('reason') == 'comparative_fact_in_later_known_filing'
            and filing['period_end'] > row['period_end'] and filing['filed'] >= anchor['filed']):
        return filing
    return None


def _verified_periods(context, *, as_of, current_only):
    if (not isinstance(context, Mapping) or context.get('schema_version') != 'online-company-research-v1'
            or context.get('status') != 'inspection_only' or context.get('commercial_eligible') is not False
            or context.get('saved_readiness_promoted') is not False):
        return ()
    observation = _utc_timestamp(context.get('observed_at'))
    if observation is None or observation > as_of:
        return ()
    cutoff = as_of if current_only else observation
    ticker, cik = context.get('ticker'), context.get('sec_cik')
    inventory = validated_filing_inventory(context.get('filing_inventory'), ticker=ticker, expected_cik=cik, as_of=cutoff)
    if not inventory:
        return ()
    source_url = f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json'
    observed = _facts_receipt(context, source_url, cutoff)
    coverage = context.get('filing_coverage')
    trend = context.get('business_trend')
    if observed is None or not all(isinstance(item, Mapping) for item in (coverage, trend)):
        return ()
    rows = trend.get('periods')
    states, current = coverage.get('periods'), coverage.get('current')
    if not isinstance(rows, list) or not all(isinstance(item, Mapping) for item in (states, current)):
        return ()
    matches, ambiguous = {}, set()
    for row in rows:
        if not isinstance(row, Mapping) or row.get('status') != 'available' or row.get('filing_status') != 'corroborated':
            continue
        kind = row.get('kind')
        if not isinstance(kind, str) or kind not in _PERIOD_DAYS:
            continue
        start, end = _iso_date(row.get('period_start')), _iso_date(row.get('period_end'))
        low, high = _PERIOD_DAYS[kind]
        kind_states = states.get(kind)
        currency = row.get('currency')
        if (start is None or end is None or not low <= (end - start).days <= high
                or not isinstance(currency, str) or not re.fullmatch('[A-Z]{3}', currency)
                or not isinstance(kind_states, Mapping)):
            continue
        state = kind_states.get(row['period_end'])
        if not isinstance(state, Mapping) or state.get('status') != 'corroborated':
            continue
        filing = _filing_source(row, state, inventory['periods'][kind], current_only=current_only)
        if not filing:
            continue
        if current_only:
            latest = current.get(kind)
            if (row.get('current') is not True or not isinstance(latest, Mapping)
                    or latest.get('status') != 'corroborated' or latest.get('anchor') != filing
                    or inventory['latest'][kind] != filing):
                continue
        facts = _direct_facts(row, source_url, observed)
        if not facts:
            continue
        result = FilingPeriod(kind, start.isoformat(), end.isoformat(), currency, filing['form'],
                              filing['accession'], filing['filed'], filing['source_url'], observed.isoformat(), facts)
        if result.duration in matches:
            ambiguous.add(result.duration)
        else:
            matches[result.duration] = result
    return tuple(sorted((period for key, period in matches.items() if key not in ambiguous),
                        key=lambda period: (period.end, period.kind), reverse=True))


def _field_comparison_gap(left, right, first, second):
    if left.currency != right.currency:
        return 'Reporting currencies differ'
    if first is None or second is None:
        return 'Matching direct filing fact unavailable'
    if first.definition != second.definition:
        return 'Filing concepts or taxonomies differ'
    return ''


def compare_saved_company_evidence(profile_key, left, right, *, project_root=None):
    """Load explicit scoped snapshot IDs and hold dates, units or definitions that disagree."""
    if not _private_evidence_available() or left.sec_cik == right.sec_cik:
        raise ValueError('Choose distinct issuers in the personal workspace.')
    now = datetime.now(timezone.utc)
    comparisons, available = [], []
    for selection in (left, right):
        snapshot = load_research_context(selection.snapshot_id, profile_key=profile_key,
            ticker=selection.ticker, sec_cik=selection.sec_cik, project_root=project_root)
        available.append(_verified_periods(snapshot['context'], as_of=now, current_only=False))
    right_periods = {period.duration: period for period in available[1]}
    for a in available[0]:
        b = right_periods.get(a.duration)
        if b is None:
            continue
        rows = []
        for name, (label, _) in _FIELDS.items():
            first, second = a.facts.get(name), b.facts.get(name)
            reason = _field_comparison_gap(a, b, first, second)
            rows.append((label, first.value if not reason else None, second.value if not reason else None, reason))
        comparisons.append((a, b, rows))
    return available, comparisons


def current_filing_report(context, *, as_of=None):
    """Build a personal-use document from eligible current filing citations and derived evidence."""
    if not _private_evidence_available():
        return None
    periods = _verified_periods(context, as_of=as_of or datetime.now(timezone.utc), current_only=True)
    if not periods:
        return None
    try:
        registry = load_source_rights_registry()
        source = registry['sec_companyfacts']
        citations = review_commercial_field_scope(registry, 'sec_companyfacts', ('filing_dates',))
        margin = review_commercial_field_scope(registry, 'sec_companyfacts', ('revenue', 'operating_income'))
    except (OSError, ValueError, KeyError):
        return None
    if source.redistribution != 'derived_data_only' or not citations.commercial_evidence_ready:
        return None

    ticker = context['ticker']
    sections = []
    for period in periods:
        revenue, operating_income = period.facts.get('revenue'), period.facts.get('operating_income')
        if (margin.commercial_evidence_ready and revenue and operating_income and revenue.value > 0
                and revenue.definition[0] == operating_income.definition[0]):
            number = operating_income.value / revenue.value
        else:
            number = None
        answer = (f'<p><strong>Operating margin:</strong> {number:.1%} (operating income ÷ revenue)</p>'
                  if _finite_direct_number(number) else
                  '<p>Operating margin held. Matching permitted inputs are unavailable.</p>')
        sections.append(f'<section><h2>{period.kind.title()} · {period.start} to {period.end}</h2>'
            f'<p>{period.currency} reporting basis · observed {escape(period.observed_at)}</p>{answer}'
            f'<p><a href="{escape(period.source_url, quote=True)}">SEC EDGAR {escape(period.form)}</a>'
            f' · accession {escape(period.accession)} · filed {escape(period.filed)}</p></section>')
    report = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        f'<title>{escape(ticker)} filing evidence</title>'
        '<style>body{margin:2rem auto;padding:0 1rem;max-width:46rem;font:1rem/1.55 system-ui;color:#152b24}'
        'section{border-top:1px solid #d3e0d7;margin-top:1rem}a{color:#144c3d}</style></head><body>'
        f'<main><h1>{escape(ticker)} filing evidence</h1>'
        '<p>Personal research. Dated observations from the current Workbench session.</p>'
        + ''.join(sections) + '</main></body></html>')
    return f'{ticker}-verified-filing-evidence.html', report.encode('utf-8')


def render_current_workbench_evidence_export(st, context):
    if not _private_evidence_available():
        return
    report = current_filing_report(context)
    if report is None:
        st.caption('Current evidence export is held until an eligible filing is verified in this session.')
        return
    filename, data = report
    st.download_button('Download verified filing evidence', data=data, file_name=filename,
        mime='text/html', key='current-verified-filing-export', on_click='ignore')


def _show_source(st, issuer, period):
    st.markdown(f'[{issuer} · {period.form} filed {period.filed}]({period.source_url})')
    st.caption(f'Source observed {period.observed_at[:10]} UTC')


def _render_own_period(st, issuer, period):
    st.subheader(issuer)
    if period is None:
        st.info('No verified filing facts for this period type in the saved snapshot.')
        return
    st.markdown(f'**{period.start} to {period.end}**')
    st.caption(f'{period.currency} reporting currency')
    _show_source(st, issuer, period)
    rows = []
    for name, (label, _) in _FIELDS.items():
        fact = period.facts.get(name)
        rows.append({
            'Measure': label,
            'Reported': f'{fact.value:,} {period.currency}' if fact else 'Held',
            'Filing definition': ' · '.join(fact.definition) if fact else 'Direct filing fact unavailable',
        })
    st.table(rows)


def _render_own_latest_periods(st, issuers, available, *, profile_key):
    kind = st.radio('Filing period', tuple(_FISCAL_PERIOD_LABELS), format_func=_FISCAL_PERIOD_LABELS.get,
                    horizontal=True, key=f'saved-compare-own-period-kind:{profile_key}', persist_state='session')
    st.caption('Each column shows that issuer’s latest verified period of this type in its saved snapshot.')
    periods = tuple(next((period for period in reports if period.kind == kind), None) for reports in available)
    left, right = periods
    if left is not None and right is not None:
        if left.duration != right.duration:
            st.info('Matched-period comparison held because the fiscal dates differ.')
        else:
            gaps = {gap for name in _FIELDS if (gap := _field_comparison_gap(
                left, right, left.facts.get(name), right.facts.get(name)))}
            if gaps:
                st.caption('Some matched amounts are held. ' + '. '.join(sorted(gaps)) + '.')
    for column, issuer, period in zip(st.columns(2, gap='small'), issuers, periods):
        with column:
            _render_own_period(st, issuer, period)


def _remember_comparison_selection(state, key):
    state[f'{key}:selected'] = state[key]


def _select_retained_option(st, label, options, *, key, display=str, missing_display=str, retain_default=True):
    state = st.session_state
    saved_key = f'{key}:selected'
    previous = state.get(saved_key)
    choices = tuple(options)
    if previous is not None and previous not in options:
        choices = (previous, *choices)
    selected = previous if previous is not None else next(iter(choices), None)
    if retain_default and previous is None and selected is not None:
        state[saved_key] = selected
    if selected != state.get(key):
        state[key] = selected
    selected = st.selectbox(
        label, choices, key=key,
        format_func=lambda value: display(value) if value in options else f'Unavailable · {missing_display(value)}',
        on_change=_remember_comparison_selection, args=(state, key),
    )
    return selected if selected in options else None


def _saved_version_label(saved_at, snapshot_id, *, latest):
    saved = datetime.fromisoformat(saved_at.replace('Z', '+00:00')).astimezone(timezone.utc)
    prefix = 'Latest saved' if latest else 'Saved'
    return f"{prefix} {saved:%Y-%m-%d %H:%M:%S} UTC · {snapshot_id[:12]}"


def _select_issuer_version(st, side, scope, *, profile_key, project_root):
    ticker, cik = scope['ticker'], scope['sec_cik']
    key = f'saved-compare-{side.lower()}-version:{profile_key}:{cik}:{ticker}'
    latest = scope['latest_snapshot_id']
    labels = {latest: _saved_version_label(scope['saved_at'], latest, latest=True)}
    if scope['snapshot_count'] > 1:
        versions = list_research_contexts(profile_key=profile_key, ticker=ticker, sec_cik=cik,
                                         project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        if not versions:
            raise ValueError('The selected issuer has no verified saved versions.')
        latest = versions[0]['snapshot_id']
        labels = {row['snapshot_id']: _saved_version_label(row['saved_at'], row['snapshot_id'],
                                                          latest=row['snapshot_id'] == latest)
                  for row in versions}
    if len(labels) > 1 or st.session_state.get(f'{key}:selected') not in (None, latest):
        # A version follows the newest snapshot until the user picks an exact snapshot.
        selected = _select_retained_option(st, f'{side} company snapshot', labels, key=key,
                                           display=labels.__getitem__, missing_display=lambda value: value[:12],
                                           retain_default=False)
    else:
        selected = latest
        st.caption(f'{ticker} · {labels[selected]}')
    return SavedIssuerSelection(ticker, cik, selected) if selected is not None else None


def render_saved_company_comparison(st, *, profile_key, project_root=None):
    if not _private_evidence_available():
        return
    panel = st.expander('Compare saved companies', key='saved-company-comparison', on_change='rerun')
    if not getattr(panel, 'open', False):
        return
    with panel:
        try:
            index = list_research_context_scopes(profile_key, project_root=project_root)
            options = {f"{row['ticker']} · CIK {row['sec_cik']}": row for row in index['scopes']}
            if index['errors']:
                st.warning('Some saved issuer scopes could not be verified and are excluded.')
            if len({scope['sec_cik'] for scope in options.values()}) < 2:
                st.caption('Save verified Workbench snapshots for two distinct issuers to compare their filings.')
                return
            st.caption('Uses the selected historical snapshots. Matched comparisons require identical fiscal dates, reporting currencies, and filing definitions.')
            first_label = _select_retained_option(st, 'First saved company', options, key=f'saved-compare-first:{profile_key}')
            first_cik = options[first_label]['sec_cik'] if first_label is not None else None
            others = tuple(label for label, scope in options.items() if scope['sec_cik'] != first_cik)
            second_label = _select_retained_option(st, 'Second saved company', others, key=f'saved-compare-second:{profile_key}')
            if first_label is None or second_label is None:
                st.warning('Choose two distinct available issuers to verify this comparison.')
                return
            first_version, second_version = st.columns(2, gap='small')
            with first_version:
                first = _select_issuer_version(st, 'First', options[first_label], profile_key=profile_key, project_root=project_root)
            with second_version:
                second = _select_issuer_version(st, 'Second', options[second_label], profile_key=profile_key, project_root=project_root)
            if first is None or second is None:
                st.warning('A selected snapshot is unavailable. Choose a verified version to compare these issuers.')
                return
            available, comparisons = compare_saved_company_evidence(profile_key, first, second, project_root=project_root)
        except (OSError, ValueError, TypeError, KeyError):
            st.warning('This saved comparison could not be verified in the selected research profile.')
            return
        if st.toggle('View own latest fiscal periods', key=f'saved-compare-own-periods:{profile_key}',
                     persist_state='session'):
            _render_own_latest_periods(st, (first_label, second_label), available, profile_key=profile_key)
            return
        if not comparisons:
            st.info('No verified annual or direct-quarter periods have identical start and end dates.')
        columns = ('Measure', first_label, second_label, 'Evidence gap')
        for a, b, rows in comparisons:
            st.markdown(f'**{a.kind.title()} · {a.start} to {a.end}**')
            _show_source(st, first_label, a)
            _show_source(st, second_label, b)
            st.table([dict(zip(columns, (label,
                f'{left:,} {a.currency}' if left is not None else 'Held',
                f'{right:,} {b.currency}' if right is not None else 'Held', gap)))
                for label, left, right, gap in rows])
        matched = {a.duration for a, _, _ in comparisons}
        for issuer, periods in zip((first_label, second_label), available):
            if not periods:
                st.caption(f'{issuer} has no eligible SEC Companyfacts periods in the saved snapshot.')
            for period in (period for period in periods if period.duration not in matched):
                st.caption(f'Unmatched {period.kind} period · {period.start} to {period.end}')
                _show_source(st, issuer, period)
