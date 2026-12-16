"""Private Workbench comparisons of directly corroborated SEC periods."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import escape
from math import isfinite

from src.company_sec_online_preview import REVENUE_LABELS
from src.verified_workbench_evidence import (
    FilingPeriod, _private_evidence_available, _verified_periods,
)


@dataclass(frozen=True)
class OperatingMetric:
    label: str
    value: float
    definitions: tuple[tuple[str, str], ...]
    formula: str = ''
    percent: bool = False


def _same_year_interval(earlier, later):
    a, b, c, d = map(date.fromisoformat, (earlier.start, earlier.end, later.start, later.end))
    return (earlier.kind == later.kind and earlier.currency == later.currency
            and 350 <= (d-b).days <= 380 and 350 <= (c-a).days <= 380
            and abs((d-c).days - (b-a).days) <= 14
            and (later.kind != 'annual' or (c-b).days == 1))


def _trailing_periods(quarters: list[FilingPeriod]):
    """Require four adjacent direct quarters. Never create an implied Q4."""
    recent = quarters[:4]
    if len(recent) != 4 or len({period.currency for period in recent}) != 1:
        return ()
    if any((date.fromisoformat(later.start)-date.fromisoformat(earlier.end)).days != 1
           for later, earlier in zip(recent, recent[1:])):
        return ()
    if not 350 <= (date.fromisoformat(recent[0].end)-date.fromisoformat(recent[-1].start)).days <= 380:
        return ()
    return tuple(recent)


def _metrics(periods: tuple[FilingPeriod, ...]) -> dict[str, OperatingMetric]:
    if not periods:
        return {}
    result = {}
    for name, label in (
        ('revenue', 'Revenue'), ('operating_income', 'Operating income'),
        ('cash_from_operations', 'Cash from operations'), ('capital_expenditures', 'PP&E spending'),
    ):
        rows = [period.facts.get(name) for period in periods]
        if not all(rows) or len({row.definition for row in rows}) != 1:
            continue
        if name == 'capital_expenditures' and (any(row.value <= 0 for row in rows)
                or rows[0].definition[1] not in {'PaymentsToAcquirePropertyPlantAndEquipment',
                                                'PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities'}):
            continue
        if name == 'cash_from_operations' and 'ContinuingOperations' in rows[0].definition[1]:
            continue
        if name == 'revenue':
            label = REVENUE_LABELS.get(rows[0].definition[1], label)
        result[name] = OperatingMetric(label, sum(row.value for row in rows), (rows[0].definition,))
    if 'cash_from_operations' in result and 'capital_expenditures' in result:
        cash, spending = result['cash_from_operations'], result['capital_expenditures']
        result['cash_generation'] = OperatingMetric(
            'Cash after PP&E', cash.value-spending.value, cash.definitions+spending.definitions,
            'Cash from operations − PP&E spending',
        )
    revenue = result.get('revenue')
    # Sales of goods omit services and cannot support company-wide margins.
    if revenue and revenue.value > 0 and revenue.definitions[0][1] != 'SalesRevenueGoodsNet':
        for name, label in (('operating_income', 'Operating margin'), ('cash_generation', 'Cash after PP&E / revenue'),
                            ('capital_expenditures', 'PP&E spending / revenue')):
            if name in result:
                amount = result[name]
                ratio = amount.value / revenue.value * 100
                if not isfinite(ratio):
                    continue
                result[name+'_ratio'] = OperatingMetric(
                    label, ratio, amount.definitions+revenue.definitions,
                    amount.label+' ÷ '+revenue.label, True,
                )
    return result


def _display(metric):
    return f'{metric.value:,.2f}%' if metric.percent else f'{metric.value:,.2f}'.removesuffix('.00')


def _change(current, prior):
    if prior is None or prior.definitions != current.definitions:
        return '—'
    if current.percent:
        return f'{current.value - prior.value:+,.2f} pp'
    if prior.value <= 0:
        return '—'
    change = (current.value / prior.value - 1) * 100
    return f'{change:+,.2f}%' if isfinite(change) else '—'


def _table(label, periods, prior=None):
    metrics = _metrics(periods)
    if not metrics:
        return ''
    previous = _metrics((prior,)) if prior else {}
    header = f'{label} · {periods[-1].start} to {periods[0].end} · {periods[0].currency}'
    comparison = f'<th>{prior.end}</th><th>YoY</th>' if prior else ''
    result = [f'<h4>{header}</h4><div style="overflow-x:auto"><table><thead><tr>'
              f'<th>Measure</th><th>{periods[0].end}</th>{comparison}</tr></thead><tbody>']
    formulas = []
    for key, metric in metrics.items():
        prev = previous.get(key)
        result.append(f'<tr><th scope="row">{metric.label}</th><td>{_display(metric)}</td>')
        if prior:
            match = prev and prev.definitions == metric.definitions
            result.append(f'<td>{_display(prev) if match else "—"}</td><td>{_change(metric, prev)}</td>')
        result.append('</tr>')
        if metric.formula:
            formulas.append(f'{metric.label} = {escape(metric.formula)}')
        else:
            formulas.append(f'{metric.label} · {escape(metric.definitions[0][1])}')
    result.append('</tbody></table></div><p>')
    if prior:
        result.append('YoY compares matching definitions. Dashes indicate a missing match or a nonpositive growth base. '
                      'Margin changes are in percentage points. ')
    if len(periods) > 1:
        result.append('Amounts sum four directly reported quarters. Ratios use the totals. ')
    if 'cash_generation' in metrics:
        result.append('Cash after PP&E is a calculated measure. ')
    result.append('</p><details><summary>Filing dates, sources and calculations</summary><ul>')
    for period in periods + ((prior,) if prior else ()):
        result.append(f'<li>{period.start} to {period.end} · <a href="{escape(period.source_url, quote=True)}" '
                      f'target="_blank" rel="noopener noreferrer">{escape(period.form)} filed {period.filed}</a></li>')
    return ''.join(result) + '</ul>' + '<br>'.join(formulas) + '</details>'


def operating_metrics_html(context, *, as_of=None):
    """Render only verified observations available when this context was built."""
    if not _private_evidence_available():
        return ''
    periods = _verified_periods(context, as_of=as_of or datetime.now(timezone.utc), current_only=False)
    result = []
    for kind, label in (('annual', 'Fiscal year'), ('quarterly', 'Direct quarter')):
        rows = [p for p in periods if p.kind == kind]
        if not rows:
            continue
        latest = rows[0]
        matches = [p for p in rows[1:] if _same_year_interval(p, latest)]
        result.append(_table(label, (latest,), matches[0] if len(matches) == 1 else None))
        if kind == 'quarterly':
            trailing = _trailing_periods(rows)
            if trailing:
                result.append(_table('Trailing twelve months', trailing))
            else:
                result.append('<p>Trailing totals require four consecutive direct quarters in one currency.</p>')
    return ''.join(result)


def render_operating_metrics(st, context):
    summary = operating_metrics_html(context)
    if summary:
        with st.expander('Operating trends and cash conversion', expanded=False):
            st.caption('Historical SEC observations in this research version. Each period links to its filing.')
            st.markdown(summary, unsafe_allow_html=True)
