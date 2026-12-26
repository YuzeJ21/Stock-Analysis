"""Self-service tools over one issuer's online observations and private notes."""
from collections.abc import Mapping
from html import escape
import os
from pathlib import Path

from src.company_research_notes import CompanyNotesScope, load_company_notes, valid_notes_cik
from src.online_peer_sources import SESSION_KEY as PEER_SESSION_KEY
from src.online_research_tools import build_online_research_context, run_online_scenario
from src.online_scenario_ui import render_calculation, render_cases, same_source
from src.online_sec_receipt import usable_sec_identification
from src.online_company_identity import _mode_reason
from src.sec_online_quarter_view import ase_net_ppe_html, nee_quarter_cash_html

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEC_AGENT_KEY = 'company-research-sec-identification'


def sec_request_identification(st, *, show_input=False):
    configured = os.getenv('SEC_USER_AGENT')
    if usable_sec_identification(configured):
        return configured
    if show_input:
        st.session_state[SEC_AGENT_KEY] = st.text_input(
            'SEC request identification (name and contact)',
            value=st.session_state.get(SEC_AGENT_KEY, ''), key=SEC_AGENT_KEY + ':entry',
            help='Used for SEC requests in this app session. No credential or environment setting is changed.')
    entered = st.session_state.get(SEC_AGENT_KEY)
    if usable_sec_identification(entered):
        return entered
    if show_input and (configured or entered):
        st.warning("SEC identification cannot be used as a request header. Enter your name and contact "
                   "on one line using Latin-1 characters. This entry applies only to this session.")
    return None


def _label(value):
    return str(value or 'Not available').replace('_', ' ')


def _scope(context):
    return {key: context[key] for key in ('profile_key', 'ticker', 'sec_cik')}


def _scenario_key(profile, ticker, cik):
    return f'online-scenario:{profile}:{ticker}:{cik or "unverified"}'


def prepare_online_tools(ticker, bundle, state, *, profile_key, expected_cik=None):
    """Read qualified local notes; never call transport or adopt legacy model rows."""
    financial = bundle['financial']
    identity = financial.get('companyfacts_identity', {})
    cik = expected_cik or identity.get('sec_cik')
    notes = None
    note_gap = None
    if cik:
        try:
            notes = load_company_notes(CompanyNotesScope(profile_key, ticker, cik))
        except (OSError, ValueError, UnicodeError):
            note_gap = 'Saved issuer notes could not be verified.'
    prefix = _scenario_key(profile_key, ticker, cik)
    for key in list(state):
        if key.startswith(prefix + ':input:'):
            state[key] = state[key]
    options = dict(ticker=ticker, profile_key=profile_key, expected_cik=cik, notes=notes)
    peers = state.get(PEER_SESSION_KEY)
    context = build_online_research_context(financial, bundle['prices'], peers,
                                            bundle['association'], **options)
    result = state.get(prefix + ':result')
    if isinstance(result, Mapping) and result.get('source_revision') == context['source_revision']:
        context = build_online_research_context(financial, bundle['prices'], peers,
                                                bundle['association'], scenario=result, **options)
    if note_gap:
        context['gaps'].append(note_gap)
    bundle['research_context'] = context
    bundle['online_scenario_key'] = prefix
    return context


def filing_status_html(context, *, include_empty=True):
    coverage = context.get('filing_coverage', {})
    current = coverage.get('current', {})
    inventory = context.get('filing_inventory') or {}
    latest = inventory.get('latest') or {}
    rows = []
    for kind in ('annual', 'quarterly', 'interim'):
        state = current.get(kind) or {}
        anchor = state.get('anchor') or latest.get(kind)
        if anchor:
            exact_table = anchor.get('period_basis') in {'exact_native_quarter_table', 'exact_ibn_interim_table'}
            label = ('Year to date' if kind == 'interim' else 'Direct quarter') if exact_table else kind.title()
            rows.append(f"{label} {anchor.get('period_end') or 'period unverified'}: {_label(state.get('status'))}")
    if not rows:
        if not include_empty:
            return ''
        return '<p class="company-scope-note">Latest filing status has not been verified. Use Research company to check SEC reports and structured facts.</p>'
    return '<p class="company-scope-note" data-online-filing-status="1">' + escape(' · '.join(rows)) + '</p>'


def qualify_current_answers(answers, context):
    """Do not present older facts as the response to a known new report."""
    pending = {kind: state for kind, state in (context.get('filing_coverage') or {}).get('current', {}).items()
               if isinstance(state, Mapping) and state.get('status') in {'facts_pending', 'amendment_unresolved'}}
    if not pending:
        return answers
    qualified = []
    for answer in answers:
        if answer['key'] != 'financial':
            qualified.append(answer)
            continue
        if answer.get('native_archive_annual'):
            latest = pending.get('annual')
            if not latest:
                qualified.append(answer)
                continue
        else:
            latest = max(pending.values(), key=lambda state: (state.get('anchor') or {}).get('period_end') or '')
        anchor = latest.get('anchor') or {}
        if answer.get('native_quarter_end') and (anchor.get('period_end') or '') <= answer['native_quarter_end']:
            qualified.append(answer)
            continue
        qualified.append({**answer, 'value': 'New filing · financial facts pending',
                          'context': f"Period ended {anchor.get('period_end')} · {_label(latest.get('reason'))}",
                          'evidence': ('Older observations remain dated history. Review the latest filing for the current period.',),
                          'links': (('Latest SEC filing', anchor['source_url']),) if anchor.get('source_url') else (),
                          'headline': None, 'headline_context': None, 'gap': None})
    return tuple(qualified)


def qualify_peer_view(view, context):
    """Carry current-context holds into every headline and valuation disclosure."""
    qualified = context.get('peer_read_through') or {}
    reason = qualified.get('reason') or ''
    if qualified.get('status') == 'withheld' and (
        reason == 'latest_annual_filing_not_corroborated' or reason.startswith('peer_subject_')
    ):
        return {**view, 'status':'withheld', 'reason':reason, 'subject':None,
                'peers':[], 'peer_count':0, 'peer_median':None, 'premium_fraction':None}
    return view


def _evidence(st, refs):
    if refs:
        st.json(refs, expanded=False)


def _business_trend(st, context):
    trend = context.get('business_trend') or {}
    with st.expander('Business Trend · online reported periods', expanded=False):
        narrative = trend.get('narrative') or []
        if isinstance(narrative, str):
            st.write(narrative)
        else:
            for line in narrative:
                st.write(line)
        metrics = trend.get('metrics') or []
        kinds = tuple(dict.fromkeys(row.get('period_kind') for row in metrics))
        selected = st.selectbox('Trend analysis basis', kinds,
            format_func=lambda value: {'annual':'Annual','quarterly':'Direct quarter','cumulative':'Year to date'}.get(value,value),
            key='online-trend-basis:' + context['profile_key'] + ':' + context['ticker'] + ':' + str(context.get('sec_cik'))) if kinds else None
        subset = [row for row in metrics if row.get('period_kind') == selected]
        latest_end = max((row['period_end'] for row in subset),default=None)
        for row in [row for row in subset if row['period_end'] == latest_end]:
            label = row.get('label') or _label(row.get('key'))
            value = row.get('value')
            if value is None:
                st.caption(f"{label}: {_label(row.get('reason'))}")
                continue
            unit = row.get('unit')
            shown = f'{value * 100:,.1f}%' if unit == 'ratio' else f'{value:,.2f} {_label(unit)}'
            st.write(f"**{label}: {shown}**")
            st.caption(f"{row.get('period_start')} to {row.get('period_end')} · {_label(row.get('basis'))}")
        if not metrics:
            st.caption('Reported periods are needed before trend calculations are available.')
        st.caption('Cash from operations less PP&E spending is descriptive cash generation, not issuer-defined free cash flow or FCFF for valuation. Year-to-date cash flow stays separate from direct quarters.')
        with st.expander('Trend definitions, sources and gaps', expanded=False):
            _evidence(st, metrics)
            for gap in trend.get('gaps') or []:
                st.write(_label(gap))
    components = context.get('earnings_components') or {}
    with st.expander('Earnings quality · reported annual components', expanded=False):
        st.caption('Direct standard SEC concepts from the selected annual filing. Missing adjustments, taxes and issuer-defined reconciliations remain gaps.')
        _evidence(st, components)


def _scenario_result(st, result):
    if result.get('status') != 'calculated':
        st.info('Scenario unavailable: ' + _label(result.get('reason')))
        return
    st.metric('Hypothetical enterprise value', f"{result.get('currency')} {result['enterprise_value']:,.0f}")
    per_share = result.get('value_per_assumed_share')
    if per_share is not None:
        st.metric('Hypothetical value per assumed share', f"{result.get('currency')} {per_share:,.2f}")
    st.caption('An assumption exercise, not a price target. Enterprise value does not establish value for the selected traded share class.')
    render_calculation(st, result)
    with st.expander('Calculation details and input references', expanded=False):
        _evidence(st, {key: result.get(key) for key in ('assumptions', 'projected_fcfs', 'discounted_fcfs', 'sensitivity', 'reverse_dcf', 'gaps', 'input_identity')})


def _scenario(st, context, prefix):
    with st.expander('Scenario Lab · explicit assumptions', expanded=False):
        base = context.get('scenario_base') or {}
        st.caption('Use reported annual revenue as a starting point. Growth and the FCFF margin below are hypothetical assumptions; reported operating cash flow is not treated as FCFF.')
        st.caption('Results use the last calculated assumptions. Recalculate after editing the controls.')
        st.caption(f"Revenue basis: {base['period_start']} to {base['period_end']} · {base['currency']}" if base.get('status') == 'available'
            else 'Revenue basis unavailable: ' + _label(base.get('reason')))
        if base.get('status') == 'available' and base.get('source_refs') and isinstance(base['source_refs'][0], Mapping):
            from src.online_peer_valuation_ui import _link
            filing = base['source_refs'][0]
            link = _link(filing.get('source_ref'), 'Reported revenue')
            st.markdown(f"{link} · {escape(base['currency'])} {base['revenue']:,.2f} · "
                        f"filed {escape(str(filing.get('filed') or 'unavailable'))} · {escape(str(filing.get('accession') or ''))}",
                        unsafe_allow_html=True)
        parameters = {}
        controls = (
            ('revenue_growth', 'Revenue growth assumption (%)', -50., 40., 8.),
            ('fcf_margin', 'FCFF margin assumption (%)', -50., 45., 15.),
            ('wacc', 'Discount rate / WACC (%)', 5., 20., 10.),
            ('terminal_growth', 'Terminal growth assumption (%)', -2., 5., 2.),
        )
        for key, label, low, high, default in controls:
            widget_key = prefix + ':input:' + key
            default_args = {} if widget_key in st.session_state else {'value':default}
            parameters[key] = st.number_input(label, min_value=low, max_value=high,
                step=0.5, key=widget_key, **default_args) / 100
        year_key = prefix + ':input:forecast_years'
        parameters['forecast_years'] = st.number_input('Forecast years', min_value=1, max_value=10,
            step=1, key=year_key, **({} if year_key in st.session_state else {'value':5}))
        assumed_ev = None
        if base.get('status') == 'available':
            assumed_ev = st.number_input(
                f"Reverse DCF · assumed enterprise value ({base['currency']})", value=None,
                min_value=0., step=1e6, placeholder='Optional',
                key=prefix + ':input:enterprise_value:' + context['source_revision'],
                help='Enter a positive amount in full currency units to solve for the required FCFF margin. '
                     'Use enterprise value, which is distinct from equity value and share price.')
        debt = shares = basis = None
        if st.checkbox('Add explicit capital structure assumptions', key=prefix + ':input:capital'):
            debt = st.number_input('Assumed net debt (source currency; negative means net cash)',
                value=0., step=1e6, key=prefix + ':input:net_debt')
            shares = st.number_input('Assumed common shares', min_value=0., value=0.,
                step=1e6, key=prefix + ':input:shares')
            basis = st.text_input('Capital structure assumption and share basis', key=prefix + ':input:basis')
            st.caption('These entries are your assumptions, not verified current common-share inputs.')
        if st.button('Calculate hypothetical enterprise value', key=prefix + ':run'):
            st.session_state[prefix + ':result'] = run_online_scenario(
                context, parameters, assumed_net_debt=debt, assumed_shares=shares,
                capital_structure_basis=basis, assumed_enterprise_value=assumed_ev,
            )
            st.rerun()
        result = st.session_state.get(prefix + ':result')
        if isinstance(result, Mapping):
            if not same_source(context, result):
                st.warning('Online inputs changed. Rerun the scenario using the new source evidence; your draft assumptions are retained.')
            else:
                _scenario_result(st, result)
                if result.get('status') == 'calculated':
                    draft = dict(parameters, assumed_net_debt=debt, assumed_shares=shares,
                                 capital_structure_basis=basis, assumed_enterprise_value=assumed_ev)
                    render_cases(st, prefix, context, result, draft)
        elif base.get('reason'):
            st.info('Scenario base gap: ' + _label(base['reason']))
    peers = context.get('peer_read_through') or {}
    with st.expander('Peer read-through · observed industry references', expanded=False):
        st.caption('Observed annual P/E references and exclusions. Shared industry classification does not prove an economic transmission relationship or future performance.')
        _evidence(st, peers)


def _forward_decision(st, context):
    with st.expander('Forward View and Decision Lab', expanded=False):
        st.caption('Reported trends, explicit hypotheses and your issuer-scoped research records. Filing detections are review triggers, not reviewed catalysts or earnings forecasts.')
        forward = context.get('forward_view') or {}
        if 'review_triggers' not in forward and (context.get('business_trend') or {}).get('bank_interim_comparison'):
            forward = {**forward, 'review_triggers': context['filing_inventory']['review_triggers']}
        decision = context.get('decision_lab') or {}
        if decision.get('next_process_step'):
            st.write('**Next research action:** ' + str(decision['next_process_step']))
        for lane in decision.get('lanes') or []:
            st.write('**' + str(lane.get('label') or _label(lane.get('key'))) + '**')
            st.write(lane.get('answer') or _label(lane.get('state')))
            if lane.get('next_step'):
                st.caption(lane['next_step'])
        st.json({'forward_view': forward, 'research_process': decision}, expanded=False)


def _filing_pair(st, pair):
    sequential = pair.get('comparison_basis') == 'quarter_over_quarter'
    st.markdown('#### Quarter-over-quarter SEC filing comparison' if sequential else
                '#### Same-quarter SEC filing comparison' if pair['status'] == 'available' else '#### SEC filing comparison')
    if pair['status'] != 'available':
        st.warning(pair['reason'])
        return
    if sequential:
        for key, label in (('baseline', 'Baseline'), ('current', 'Later')):
            filing = pair[key]
            st.caption(f"{label} quarter · {filing['period_start']} through {filing['period_end']} · {pair['currency']}")
    else:
        st.caption(f"{pair['period_start']} through {pair['period_end']} · {pair['currency']} · Direct quarter")
    links = [f"[{label} SEC filing · {pair[key]['filed']}]({pair[key]['source_url']})"
             for key, label in (('baseline', 'Baseline'), ('current', 'Later'))]
    st.markdown(' · '.join(links))
    with st.expander('Exact filing receipts'):
        for key, label in (('baseline', 'Baseline'), ('current', 'Later')):
            filing = pair[key]
            st.caption(f"{label} · {filing['accession']} · Accepted {filing['accepted_at']} · Observed {filing['observed_at']}")
            if sequential:
                st.caption(f"Filing SHA-256 · `{filing['payload_sha256']}`")
    labels = {'revenue': 'Revenue', 'operating_income': 'Operating income',
              'cash_from_operations': 'Operating cash flow', 'capital_expenditures': 'PP&E purchases'}
    scales = {0: 'units', 3: 'thousands', 6: 'millions', 9: 'billions'}
    with st.container(key='native-filing-pair'):
        for name, field in pair['fields'].items():
            status = field['status'].replace('_', ' ').capitalize()
            st.write(f"**{labels[name]}** · {status}" + (f" · {field['reason']}" if field['reason'] else ''))
            amounts = []
            for key, title in (('baseline', 'Baseline'), ('current', 'Later')):
                value = field[key]
                if value:
                    if sequential:
                        amounts.append(f"[{title} {value['unit']} {value['value']:,.12g}]({value['source_ref']})")
                    else:
                        amounts.append(f"{title} {value['reported_text']} {value['unit']} {scales[value['scale']]}")
            if sequential and field['change'] is not None:
                amounts.append(f"Change {pair['currency']} {field['change']:+,.12g}")
            if amounts:
                st.caption(' · '.join(amounts))
            definition_evidence = field.get('definition_evidence')
            if sequential and field['reason'] == 'Filing field definitions differ':
                st.caption(f"Reported concepts · Baseline: {field['baseline']['concept']} · Later: {field['current']['concept']}")
            elif definition_evidence or field['reason'] == 'Filing field definitions differ':
                st.caption(f"Reported lines · Baseline: {field['baseline']['row_label']} · Later: {field['current']['row_label']}")
            if definition_evidence:
                st.caption(f"{definition_evidence['explanation']} "
                           f"[{definition_evidence['source_label']}]({definition_evidence['source_url']})")
    st.caption('Year-to-date figures appear separately in Financial Trends.')
    if sequential:
        st.caption('Different reporting quarters can reflect seasonality.')
    if 'cash_reconciliation' in pair:
        from src.sec_online_quarter_view import tsm_cash_reconciliation_html

        st.markdown(tsm_cash_reconciliation_html(pair['cash_reconciliation']), unsafe_allow_html=True)


def render_saved_online_snapshot(st, historical, *, baseline=None):
    from src.online_research_context_store import compare_exact_filing_pair

    if baseline is not None:
        _filing_pair(st, compare_exact_filing_pair(baseline, historical))
    trend = historical['context'].get('business_trend') or {}
    if trend.get('ase_net_ppe_payments'):
        st.markdown(ase_net_ppe_html(trend['ase_net_ppe_payments']), unsafe_allow_html=True)
    if trend.get('nee_quarter_cash'):
        st.markdown(nee_quarter_cash_html(trend['nee_quarter_cash']), unsafe_allow_html=True)
    if baseline is None and trend.get('cash_reconciliation'):
        from src.sec_online_quarter_view import tsm_cash_reconciliation_html

        st.markdown(tsm_cash_reconciliation_html(trend['cash_reconciliation']), unsafe_allow_html=True)
    if trend.get('capital_purchase_evidence'):
        from src.sec_online_quarter_view import capital_purchase_html
        st.markdown(capital_purchase_html(trend['capital_purchase_evidence']), unsafe_allow_html=True)
    if trend.get('bank_annual'):
        from src.sec_exact_filing_view import bank_annual_html, bank_interim_html, bank_quarter_comparison_html
        interim = trend.get('bank_interim')
        if interim:
            pair = trend.get('bank_interim_comparison')
            if pair:
                st.markdown(bank_quarter_comparison_html(interim, pair), unsafe_allow_html=True)
            st.markdown(bank_interim_html(interim), unsafe_allow_html=True)
        st.markdown(bank_annual_html(trend['bank_annual'], show_interim_gap=not interim), unsafe_allow_html=True)
    comparisons = trend.get('comparative_periods') or []
    if comparisons:
        from src.sec_online_quarter_view import native_quarter_comparisons_html
        current_quarter = next(row for row in trend['periods']
            if row.get('current') is True and row.get('period_basis') == 'direct_quarter')
        st.markdown(native_quarter_comparisons_html(current_quarter, comparisons,
                    trend.get('comparative_gaps')), unsafe_allow_html=True)
    from src.online_peer_valuation_ui import saved_depositary_security_html

    security = saved_depositary_security_html(historical['context'])
    if security:
        st.markdown(security, unsafe_allow_html=True)
    _evidence(st, historical['context'])


def render_research_snapshot_save(st, context, bundle, *, key='online-research-save'):
    """Save the qualified current context only on an explicit button action."""
    from src.hosted_access_control import WorkspaceAction
    from src.online_research_context_store import save_research_context
    from src.workspace_authorization import can_workspace_access

    scope = _scope(context)
    identity = bundle['financial'].get('companyfacts_identity') or {}
    matched = isinstance(identity, Mapping) and identity.get('status') == 'source_matched'
    matched = matched or bool(context.get('business_trend', {}).get('bank_annual'))
    if not valid_notes_cik(scope['sec_cik']) or bundle.get('projection', {}).get('identity_conflict'):
        reason = 'A matched issuer identity is required to save research.'
    elif not can_workspace_access(scope['profile_key'], WorkspaceAction.APPEND):
        reason = 'Read-only workspace. An editor membership is required to save research snapshots.'
    elif not matched:
        reason = 'Check the SEC financials to verify this company before saving.'
    else:
        reason = None
    pressed = st.button('Save research snapshot', key=key, disabled=reason is not None)
    if reason:
        st.caption(reason)
        return
    if pressed:
        try:
            saved = save_research_context(context, **scope, project_root=PROJECT_ROOT)
        except (OSError, ValueError, TypeError, UnicodeError):
            st.warning('Research snapshot could not be saved in this issuer and profile scope.')
        else:
            st.success('Research snapshot saved: ' + saved['snapshot_id'][:12])


def _snapshots(st, context, bundle):
    if _mode_reason('research'):
        st.info('Personal online research replay is unavailable in this workspace.')
        return
    from src.online_research_context_store import (
        compare_research_contexts, find_saved_filing_pair, list_research_contexts,
    )
    with st.expander('Saved online research · replay and compare', expanded=False):
        st.caption('Private normalized observations, assumptions and notes. Replay is dated history; refresh explicitly for current online research. Source permissions remain unchanged.')
        render_research_snapshot_save(st, context, bundle)
        cik = context.get('sec_cik')
        if not cik:
            return
        scope = _scope(context)
        try:
            snapshots = list_research_contexts(**scope, project_root=PROJECT_ROOT)
            live_match = find_saved_filing_pair(snapshots, context)
            if live_match:
                _filing_pair(st, live_match[1])
            net = (context.get('business_trend') or {}).get('ase_net_ppe_payments')
            if net:
                st.markdown(ase_net_ppe_html(net), unsafe_allow_html=True)
            if not snapshots:
                st.caption('No saved online research in this exact company scope.')
                return
            labels = {r['snapshot_id']: f"{r['observed_at']} · {r['snapshot_id'][:12]}" for r in snapshots}
            selected = st.selectbox('Replay saved research', tuple(labels), format_func=labels.get,
                key='online-research-replay:' + scope['profile_key'] + ':' + scope['ticker'] + ':' + cik)
            if st.button('Open historical research snapshot', key='online-research-replay-open'):
                st.query_params['research_snapshot'] = selected
                st.query_params['research_cik'] = cik
                st.query_params.pop('research_baseline', None)
                st.rerun()
            if len(snapshots) >= 2:
                comparison = compare_research_contexts(snapshots[1], snapshots[0])
                st.write('**Latest saved comparison:** ' + _label(comparison.get('status')))
                _evidence(st, comparison)
            latest_pair = (snapshots[0]['context'].get('business_trend') or {}).get('bank_interim_comparison')
            live_pair = (context.get('business_trend') or {}).get('bank_interim_comparison')
            if not latest_pair or live_pair:
                current = compare_research_contexts(snapshots[0], context)
                st.caption('Current versus latest saved: ' + _label(current.get('status')))
                _evidence(st, current)
            from src.research_workspace import open_research_monitor
            st.button('Open Monitor', key='online-research-open-monitor',
                on_click=open_research_monitor,args=(st,scope['ticker'],scope['profile_key']))
        except (OSError, ValueError, TypeError, UnicodeError):
            st.warning('Saved research could not be verified in this exact profile and issuer scope. No other company snapshot was substituted.')


def render_online_tools(st, section, bundle):
    if _mode_reason('research'):
        st.info('Personal online research tools are unavailable in this workspace.')
        return
    context = bundle['research_context']
    if section in {'valuation', 'sources'}:
        from src.online_peer_valuation_ui import sap_price_basis_html

        basis = sap_price_basis_html(context)
        if basis:
            st.markdown(basis, unsafe_allow_html=True)
        from src.sap_fx_review_ui import render_sap_fx_review

        render_sap_fx_review(st, context)
    if section == 'financials':
        trend = context['business_trend']
        if not trend.get('bank_annual') or trend['metrics']:
            _business_trend(st, context)
    elif section == 'valuation':
        _scenario(st, context, bundle['online_scenario_key'])
    elif section == 'notes':
        _forward_decision(st, context)
        _snapshots(st, context, bundle)
    elif section == 'sources':
        from src.verified_workbench_evidence import render_current_workbench_evidence_export

        render_current_workbench_evidence_export(st, context)
        with st.expander('Latest SEC filings and structured-data coverage', expanded=True):
            st.json({key: context.get(key) for key in ('filing_inventory', 'filing_coverage', 'source_receipts', 'gaps')}, expanded=False)


def render_online_research_monitor(st, *, profile_key, monitor_origin=None, retained_only=False):
    if _mode_reason('research'):
        st.info('Personal online research snapshots are unavailable in this workspace.')
        return
    from src.online_research_context_store import (
        compare_exact_filing_pair, compare_research_contexts, find_saved_filing_pair,
        list_research_context_scopes, list_research_contexts, load_research_context,
    )
    st.markdown('### Saved online research updates')
    st.caption('Monitor checks approved saved observations.' if retained_only else
        'Private company-context snapshots, separate from the saved SEC evidence review counts. Monitor checks saved observations; use Research company for new online filings.')
    try:
        index = list_research_context_scopes(profile_key, project_root=PROJECT_ROOT)
        if index.get('errors'):
            st.warning('Some saved research could not be verified; those records are excluded.')
        scopes = index.get('scopes') or []
        if not scopes:
            st.caption('No online research snapshots saved in this profile.')
            return
        labels = {f"{r['ticker']} · CIK {r['sec_cik']}": r for r in scopes}
        pinned = monitor_origin if monitor_origin and monitor_origin.research_snapshot else None
        returning = f'{pinned.ticker} · CIK {pinned.research_cik}' if pinned else None
        if pinned and returning not in labels:
            raise ValueError('Pinned research scope no longer available')
        picker_key = 'online-research-monitor:' + profile_key
        if pinned:
            picker_key += f':{pinned.research_snapshot}:{pinned.research_baseline}:{pinned.section}'
        choice = st.selectbox('Saved online research company', tuple(labels),
            index=tuple(labels).index(returning) if returning else 0, key=picker_key)
        scope = labels[choice]
        exact_scope = dict(profile_key=profile_key, ticker=scope['ticker'], sec_cik=scope['sec_cik'],
                           project_root=PROJECT_ROOT)
        exact = pinned if choice == returning else None
        snapshots = []
        if exact:
            latest = load_research_context(exact.research_snapshot, **exact_scope)
            baseline = load_research_context(exact.research_baseline, **exact_scope) if exact.research_baseline else None
            filing_match = (baseline, compare_exact_filing_pair(baseline, latest)) if baseline else None
        else:
            snapshots = list_research_contexts(**exact_scope)
            latest = snapshots[0]
            filing_match = find_saved_filing_pair(snapshots[1:], latest) if len(snapshots) >= 2 else None
        st.caption(('Selected observation: ' if exact else 'Latest observation: ') + latest['observed_at'])
        if exact:
            st.caption('Snapshot ' + latest['snapshot_id'][:12])
        trend = latest['context'].get('business_trend') or {}
        pair = trend.get('bank_interim_comparison')
        if len(snapshots) >= 2 and not filing_match:
            label = 'Saved snapshot comparison' if pair else 'Latest pair'
            st.write(label + ': ' + _label(compare_research_contexts(snapshots[1], latest)['status']))
        if pair:
            from src.sec_exact_filing_view import bank_quarter_comparison_html
            st.markdown(bank_quarter_comparison_html(trend['bank_interim'], pair), unsafe_allow_html=True)
        if filing_match:
            _filing_pair(st, filing_match[1])
        if trend.get('ase_net_ppe_payments'):
            st.markdown(ase_net_ppe_html(trend['ase_net_ppe_payments']), unsafe_allow_html=True)
        if trend.get('nee_quarter_cash'):
            st.markdown(nee_quarter_cash_html(trend['nee_quarter_cash']), unsafe_allow_html=True)
        if trend.get('capital_purchase_evidence'):
            from src.sec_online_quarter_view import nee_gross_ppe_review_html

            st.markdown(nee_gross_ppe_review_html(trend['capital_purchase_evidence']), unsafe_allow_html=True)
        from src.online_peer_valuation_ui import saved_depositary_security_html

        security = saved_depositary_security_html(latest['context'])
        if security:
            st.markdown(security, unsafe_allow_html=True)
        for gap in latest['context'].get('gaps') or []:
            st.write(_label(gap))
        label = 'Reopen exact filing pair' if pair or filing_match else 'Reopen exact saved research'
        if exact:
            from src.research_workspace import return_to_research_workbench

            callback, args = return_to_research_workbench, (st, exact)
        else:
            query = dict(mode='research', page='company-workbench', ticker=scope['ticker'],
                         section='notes', research_cik=scope['sec_cik'], research_snapshot=latest['snapshot_id'])
            if filing_match:
                query['research_baseline'] = filing_match[0]['snapshot_id']
            callback, args = st.query_params.from_dict, (query,)
        st.button(label, key='online-research-monitor-open:' + profile_key, on_click=callback, args=args)
        if not retained_only:
            from src.personal_research_list_ui import render_track_company

            render_track_company(st, profile_key, scope['ticker'], scope['sec_cik'], project_root=PROJECT_ROOT,
                                 saved_snapshot=latest, in_monitor=True)
    except (OSError, ValueError, TypeError, UnicodeError, IndexError):
        st.warning('Online research snapshots could not be verified. Existing SEC review and company notes remain separate.')
