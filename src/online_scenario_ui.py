"""Read calculated online scenarios without refreshing or changing saved research."""
from collections.abc import Mapping
from html import escape

from src.online_research_tools import SCENARIO_SCHEMA, _finite


_STYLE = """<style>
.scenario-grid {width:100%; table-layout:fixed; border-collapse:collapse; background:#fff;
  color:#152b24; font-variant-numeric:tabular-nums; margin:.5rem 0 1rem}
.scenario-grid caption {text-align:left; caption-side:top; padding:.35rem 0; font-weight:650}
.scenario-grid :is(th,td) {text-align:right; padding:.45rem; overflow-wrap:anywhere;
  font-size:.88rem; border-bottom:1px solid #d3e0d7}
.scenario-grid th:first-child {width:32%; text-align:left}
.scenario-grid thead {background:#f4f7f3}
.scenario-grid .selected {background:#e8f3ed; font-weight:750}
@media(max-width:640px){.scenario-grid :is(th,td){padding:.35rem .15rem; font-size:.79rem}}
</style>"""


def _amount(value):
    if not _finite(value):
        return '—'
    for scale, suffix in ((1e12, 'T'), (1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if abs(value) >= scale:
            return f'{value/scale:,.2f}{suffix}'
    return f'{value:,.2f}' if abs(value) >= .01 or value == 0 else f'{value:.3g}'


def _rate(value):
    return f'{value * 100:.4g}%' if _finite(value) else '—'


def _table(title, row_header, columns, rows, selected=None):
    parts = [_STYLE, '<table class="scenario-grid"><caption>', escape(title), '</caption><thead><tr>']
    for name in (row_header, *columns):
        parts.append(f'<th scope="col">{escape(name)}</th>')
    parts.append('</tr></thead><tbody>')
    for i, (label, values) in enumerate(rows):
        parts.append(f'<tr><th scope="row">{escape(label)}</th>')
        for j, value in enumerate(values):
            content = escape(value)
            parts.append(f'<td class="selected"><strong>{content}</strong></td>'
                         if selected == (i, j) else f'<td>{content}</td>')
        parts.append('</tr>')
    return ''.join(parts) + '</tbody></table>'


def _grid(title, label, rates, margins, grid, selected):
    if not rates or not margins or len(grid) != len(rates) or any(len(row) != len(margins) for row in grid):
        return ''
    rows = [(_rate(rate), [_amount(cell) for cell in row]) for rate, row in zip(rates, grid)]
    row, col = selected
    coordinate = (rates.index(row), margins.index(col)) if row in rates and col in margins else None
    return _table(title, label, [_rate(m) for m in margins], rows, coordinate)


def render_calculation(st, result):
    """Render stored math as captured. Older snapshots have no operating grid or reverse result."""
    assumptions = result.get('assumptions') or {}
    sensitivity = result.get('sensitivity') or {}
    if not isinstance(assumptions, Mapping) or not isinstance(sensitivity, Mapping) or not sensitivity:
        return
    currency = str(result.get('currency') or '')
    reverse = result.get('reverse_dcf')
    if isinstance(reverse, Mapping) and _finite(assumptions.get('assumed_enterprise_value')):
        target = _amount(assumptions['assumed_enterprise_value'])
        if reverse.get('status') == 'calculated':
            st.metric('Implied FCFF margin', _rate(reverse['required_fcff_margin']))
            st.caption(f'Reverse DCF uses your assumed enterprise value of {currency} {target}. '
                       'Only the FCFF margin changes. The forward calculation verifies this result.')
        elif reverse.get('reason') == 'required_margin_exceeds_limit':
            st.info(f'An enterprise value of {currency} {target} would require a margin above '
                    f'the model limit of {_rate(reverse["margin_limit"])}. Reverse DCF withheld.')
        else:
            st.info('The model could not reproduce the assumed enterprise value. Reverse DCF withheld.')
    if _finite(result.get('terminal_value_contribution')) and result['enterprise_value'] > 0:
        st.caption(f"Discounted terminal value accounts for {_rate(result['terminal_value_contribution'])} "
                   "of enterprise value.")
    path = assumptions.get('growth_path') or []
    if any(abs(rate - assumptions['revenue_growth']) > 1e-10 for rate in path):
        st.caption("Growth was normalized. Applied rates by year · " + " → ".join(map(_rate, path)))
    with st.expander('Enterprise value sensitivity and cash flows'):
        st.caption(f'{currency} · Bold cells show the last calculation. Dashes mark unavailable values. '
                   'K, M, B and T denote thousands, millions, billions and trillions.')
        operating = sensitivity.get('operating')
        if operating:
            st.markdown(_grid('Revenue growth by FCFF margin', 'Growth', operating['growth'],
                        operating['margin'], operating['enterprise_value_grid'],
                        (assumptions['revenue_growth'], assumptions['fcf_margin'])), unsafe_allow_html=True)
            st.caption('Inputs move by up to two percentage points. Each cell uses the same growth '
                       'normalization as the main calculation.')
            for rate, applied in zip(operating['growth'], operating['growth_paths']):
                if any(abs(r - rate) > 1e-10 for r in applied):
                    st.caption(f"{_rate(rate)} growth input · " + " → ".join(map(_rate, applied)))
        st.markdown(_grid('Discount rate by terminal growth', 'WACC', sensitivity['wacc_values'],
                    sensitivity['terminal_growth_values'], sensitivity['enterprise_value_grid'],
                    (assumptions['wacc'], assumptions['terminal_growth'])), unsafe_allow_html=True)
        st.caption('Terminal growth must stay below the discount rate. Changing these rates can also '
                   'change the normalized growth path.')
        flows = [(str(i), [_rate(rate), _amount(flow), _amount(pv)])
                  for i, (rate, flow, pv) in enumerate(zip(path, result['projected_fcfs'],
                                                         result['discounted_fcfs']), 1)]
        st.markdown(_table('Cash flows under the selected assumptions', 'Year',
                    ['Growth', 'FCFF', 'Present value'], flows), unsafe_allow_html=True)
        st.caption(f"Discounted terminal value · {currency} {_amount(result.get('discounted_terminal_value'))}")


def same_source(context, result):
    return (isinstance(result, Mapping) and result.get('schema_version') == SCENARIO_SCHEMA
            and all(context.get(k) and result.get(k) == context[k]
                    for k in ('profile_key', 'ticker', 'sec_cik', 'source_revision')))


def render_cases(st, prefix, context, result, draft):
    """Session-only named cases. No automatic classification or writes to research snapshots."""
    assumptions = result['assumptions']
    key = prefix + ':cases'
    names = ('Bear', 'Base', 'Bull')
    cases = {name: case for name, case in st.session_state.get(key, {}).items()
             if name in names and same_source(context, case)
             and case.get('status') == 'calculated' and case.get('currency') == result['currency']}
    with st.expander('Compare bear, base and bull cases'):
        st.caption('Assign your own labels to calculations from this company and source revision. '
                   'Cases stay in this session. A research snapshot captures only the last calculation.')
        if any(assumptions.get(k) != v for k, v in draft.items()):
            st.info('Recalculate your edited assumptions before assigning a case.')
        else:
            label = st.radio('Case label', names, index=1, horizontal=True, key=prefix + ':case-label')
            action = 'Replace' if label in cases else 'Keep'
            if st.button(f'{action} {label.lower()} case', key=prefix + ':assign-case'):
                cases[label] = result
                st.session_state[key] = cases
                st.rerun()
        if not cases:
            return
        columns = [name for name in names if name in cases]
        rows = []
        for title, field in [('Revenue growth', 'revenue_growth'), ('FCFF margin', 'fcf_margin'),
                             ('WACC', 'wacc'), ('Terminal growth', 'terminal_growth'),
                             ('Years', 'forecast_years')]:
            fmt = str if field == 'forecast_years' else _rate
            rows.append((title, [fmt(cases[n]['assumptions'][field]) for n in columns]))
        rows.append(('Enterprise value', [_amount(cases[n]['enterprise_value']) for n in columns]))
        st.markdown(_table(f"Your cases · {result['currency']}", 'Input', columns, rows), unsafe_allow_html=True)
        if st.button('Clear session cases', key=prefix + ':clear-cases'):
            st.session_state.pop(key, None)
            st.rerun()
