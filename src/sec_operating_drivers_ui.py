"""Private, explicit SEC disclosure inspection in Financial Trends."""
from __future__ import annotations

from decimal import Decimal
from html import escape

from src.personal_research_list import personal_research_list_enabled
from src.private_research_preferences import read_private_preferences
from src.sec_operating_drivers import (
    Disclosure, OperatingDrivers, eligible_filings, inspect_drivers, readable_tag,
)


def _topics(project_root, profile, cik):
    """Optional local review prompts only. They cannot classify or alter SEC numbers."""
    if profile != 'local' or not personal_research_list_enabled(profile):
        return ()
    try:
        entries = read_private_preferences(project_root, 'operating_metrics.json').get(cik)
        if (isinstance(entries, list) and 1 <= len(entries) <= 16
                and all(isinstance(v, str) and 1 <= len(v) <= 100 and v.isprintable() for v in entries)):
            return tuple(entries)
    except (ValueError, OSError):
        pass
    return ()


def _member_label(item):
    return ' · '.join(readable_tag(member) for _, _, _, member in item.dimensions) or 'Company total'


def _amount(item):
    return f'{item.value:,.6f}'.rstrip('0').rstrip('.') if abs(item.value) >= 0.000001 or not item.value else str(item.value)


def _link(source, item):
    if item is None:
        return '—'
    period = f'{item.start} to {item.end}' if item.start else f'At {item.end}'
    return (f'<a href="{escape(source, quote=True)}#{item.fact_id}" target="_blank" rel="noopener noreferrer">'
            f'{_amount(item)}</a><br><small>{period}</small>')


def _definitions(item: Disclosure):
    scope = ' · '.join(f'{axis} / {member}' for _, axis, _, member in item.dimensions)
    return escape(item.concept[1] + (' · ' + scope if scope else ''))


def _calculated(drivers):
    """Calculate margins only within one date, scope, currency and US GAAP namespace."""
    from src.sec_inline_filing import _taxonomy

    groups = {}
    for item, _ in drivers.rows:
        if item.start and _taxonomy(item.concept[0]) == 'us-gaap':
            key = (item.dimensions, item.start, item.end, item.unit, item.concept[0])
            groups.setdefault(key, {}).setdefault(item.label, []).append(item)
    results = []
    for (dimensions, start, end, currency, taxonomy), facts in groups.items():
        if len(facts.get('Revenue', [])) != 1 or (dimensions, taxonomy, 'Revenue') in drivers.conflicted_metrics:
            continue
        revenue = facts['Revenue'][0]
        if revenue.value <= 0:
            continue
        for label in ('Gross profit', 'Operating income'):
            if len(facts.get(label, [])) == 1:
                amount = facts[label][0]
                title = 'Gross margin' if label == 'Gross profit' else 'Operating margin'
                results.append((title, _member_label(revenue), 100 * amount.value / revenue.value,
                                f'{label} ÷ revenue', (amount, revenue)))
        # Limit this sensitivity to explicit, matching product members. Never
        # substitute the broader automotive-and-services segment or combine axes.
        if (len(dimensions) != 1 or dimensions[0][3] != 'AutomotiveMember'
                or revenue.row_label != 'total automotive revenues' or revenue.statement is None):
            continue
        if any((dimensions, taxonomy, metric) in drivers.conflicted_metrics
               for metric in ('Gross profit', 'Cost of revenue', 'Cost of goods and services')):
            continue
        cost_items = facts.get('Cost of revenue', []) + facts.get('Cost of goods and services', [])
        if (len(cost_items) != 1 or cost_items[0].value < 0 or cost_items[0].statement != revenue.statement
                or cost_items[0].row_label != 'total automotive cost of revenues'):
            continue
        cost = cost_items[0]
        if 'Gross profit' not in facts:
            results.append(('Gross margin', _member_label(revenue), 100 * (revenue.value-cost.value)/revenue.value,
                            '(Revenue − cost) ÷ revenue', (revenue, cost)))
        credits_scope = ((*dimensions[0][:3], 'AutomotiveRegulatoryCreditsMember'),)
        if (credits_scope, taxonomy, 'Revenue') in drivers.conflicted_metrics:
            continue
        candidates = groups.get((credits_scope, start, end, currency, taxonomy), {}).get('Revenue', [])
        if (len(candidates) == 1 and revenue.value > candidates[0].value
                and candidates[0].statement == revenue.statement
                and candidates[0].row_label == 'automotive regulatory credits'):
            credits = candidates[0]
            adjusted = revenue.value - credits.value
            results.append(('Gross margin excluding regulatory credits', _member_label(revenue),
                            100 * (adjusted-cost.value)/adjusted,
                            '(Revenue − credits − cost) ÷ (revenue − credits), holding costs fixed',
                            (revenue, credits, cost)))
    return results


def _year_change(item, previous):
    if not previous:
        return '—'
    new, old = Decimal(str(item.value)), Decimal(str(previous.value))
    if item.unit == '%':
        return f'{new - old:+,.2f} pp'
    if old <= 0:
        return '—'
    return f'{new / old - 1:+,.2%}'


def drivers_html(drivers: OperatingDrivers, *, filter_text=''):
    needle = filter_text.strip().casefold()
    visible = [(item, previous) for item, previous in drivers.rows if needle in
               f'{_member_label(item)} {item.label} {_definitions(item)}'.casefold()]
    parts = ['<div style="overflow-x:auto"><table><thead><tr><th>Reported measure</th>'
             '<th>Selected period</th><th>Prior year in this filing</th><th>Yearly change</th></tr></thead><tbody>']
    for item, previous in visible[:100]:
        parts.append(f'<tr><th scope="row">{escape(_member_label(item))} · {escape(item.label)} '
                     f'({escape(item.unit)})<br><small>{_definitions(item)}</small></th>'
                     f'<td>{_link(drivers.source, item)}</td><td>{_link(drivers.source, previous)}</td>'
                     f'<td>{_year_change(item, previous)}</td></tr>')
    parts.append('</tbody></table></div>')
    if len(visible) > 100:
        parts.append(f'<p>Showing 100 of {len(visible)}. Narrow the filter to see additional results.</p>')
    if not visible:
        parts = []
    if drivers.conflicts:
        parts.append(f'<p>Withheld {drivers.conflicts} observations with conflicting or incomplete source evidence.</p>')
    formulas = []
    for title, scope, result, basis, inputs in _calculated(drivers):
        if needle and needle not in f'{scope} {title} {basis}'.casefold():
            continue
        refs = ' · '.join(f'<a href="{escape(drivers.source, quote=True)}#{fact.fact_id}" target="_blank" '
                          f'rel="noopener noreferrer">{_amount(fact)} {fact.unit}</a>' for fact in inputs)
        formulas.append(f'<li>{escape(scope)} · {title} <strong>{result:,.2f}%</strong>'
                        f'<br><small>{basis} · {refs}</small></li>')
    if formulas:
        parts.append('<h4>Calculated margins</h4><ul>' + ''.join(formulas[:100]) + '</ul>')
    if not visible and not formulas:
        parts.append('<p>No matching tagged facts. Read the filing for untagged disclosures and changed definitions.</p>')
    return ''.join(parts)


def render_drivers(st, context, financial, *, project_root, user_agent, as_of=None):
    """No document acquisition on selection, rerender, saved replay or hosted use."""
    profile = context.get('profile_key')
    ticker, cik = context.get('ticker'), context.get('sec_cik')
    if not personal_research_list_enabled(profile):
        return
    options = eligible_filings(financial, ticker=ticker, cik=cik, as_of=as_of)
    if not options:
        return
    scope = f'operating-drivers:{profile}:{ticker}:{cik}'
    with st.expander('Segments, products and balance sheet', expanded=False):
        topics = _topics(project_root, profile, cik)
        if topics:
            st.caption('Private review topics · Confirm the definition and reporting scope in each filing.')
            st.text(' · '.join(topics))
        kinds = tuple(sorted(options, key=lambda k: options[k]['period_end'], reverse=True))
        kind = st.radio('Filing to inspect', kinds, horizontal=True, key=scope+':kind',
                        format_func=lambda k: options[k]['form']+' · '+options[k]['period_end'])
        anchor = options[kind]
        st.markdown(f"[Open {anchor['form']} filed {anchor['filed']}]({anchor['source_url']})")
        st.caption('Check tagged figures for this filing only. Results stay in this session, separate from saved research.')
        key = scope + ':' + kind
        digest = financial['filing_inventory']['packet_digest']
        if st.button('Check reported drivers', key=key+':check'):
            if not user_agent:
                st.info('Add SEC request identification in the research controls and retry.')
            else:
                with st.spinner('Checking this SEC filing…'):
                    drivers = inspect_drivers(financial, ticker=ticker, cik=cik, kind=kind,
                                              user_agent=user_agent, as_of=as_of)
                if drivers is not None:
                    st.session_state[key] = (digest, drivers)
                else:
                    st.warning('The filing could not be verified. Any prior check below retains its original date.')
        saved_digest, current = st.session_state.get(key, (None, None))
        if digest != saved_digest or not isinstance(current, OperatingDrivers) or current.source != anchor['source_url']:
            return
        st.caption(f'Checked {current.observed_at} · Each figure links to its SEC tag. '
                   'A dash means the same concept and dimensions lack a comparable prior-year value.')
        search = st.text_input('Filter by product, segment or measure', key=key+':filter', max_chars=100)
        st.markdown(drivers_html(current, filter_text=search), unsafe_allow_html=True)
