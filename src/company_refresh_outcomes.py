"""Describe current refresh results and independently dated Workbench evidence."""

import math
from html import escape
from urllib.parse import urlencode

from src.company_sec_online_preview import _iso_date
from src.online_company_identity import _cik, validated_price_filing_association
from src.online_peer_valuation_ui import _reason as peer_reason
from src.online_research_history_view import validated_online_price_history
from src.source_request_status import source_request_message

SESSION_KEY = 'company-workbench-last-verified'
SOURCE_LABELS = {'financial': 'SEC filings', 'prices': 'Yahoo daily prices', 'peers': 'Peer valuation'}
SOURCE_OUTAGES = {
    'financial': {'sec_fetch_unavailable'},
    'prices': {'price_source_unavailable'},
    'peers': {'peer_source_unavailable', 'vendor_context_source_unavailable',
              'industry_candidate_source_unavailable', 'listing_classification_unavailable'},
}
SOURCE_REASONS = {
    'sec_user_agent_required': 'Enter your name and contact in Refresh options to check SEC filings.',
    'unverified_sec_response': 'The SEC response could not be verified.',
    'sec_identity_mismatch': 'The issuer identity did not match the selected company.',
    'price_symbol_or_security_type_mismatch': 'The provider symbol or security type did not match.',
    'unverified_price_response': 'The Yahoo response could not be verified.',
    'unsupported_price_currency': 'The provider returned an unsupported price currency.',
}


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _financial_evidence(context):
    observations = []
    for row in context['business_trend']['periods']:
        if row.get('status') != 'available' or not _iso_date(row.get('period_end')):
            continue
        fields = row['fields']
        for key, label in (('revenue', 'Revenue'), ('net_profit_for_period', 'Net profit')):
            field = fields.get(key) or {}
            observed_at = field.get('observed_at') or field.get('observed_at_utc')
            if _number(field.get('value')) and observed_at and field.get('unit'):
                observations.append({
                    'observed_at': observed_at,
                    'detail': f"{field.get('label') or label} {field['unit']} {field['value']:,.6g}"
                              f" · period ended {row['period_end']}",
                    'date': row['period_end'],
                })
                break
    return max(observations, key=lambda record: (record['date'], record['observed_at']), default=None)


def _price_evidence(price):
    if (price.get('status') == 'inspection_only' and _iso_date(price.get('last_price_date'))
            and _number(price.get('close')) and price.get('observed_at')):
        return {
            'observed_at': price['observed_at'],
            'detail': f"{price['currency']} {price['close']:,.2f} · close dated {price['last_price_date']}",
        }
    return None


def _peer_evidence(peer):
    subject = peer.get('subject') or {}
    if (peer.get('status') == 'research_comparison' and _number(subject.get('multiple'))
            and _number(peer.get('peer_median')) and peer.get('attempted_at')
            and _iso_date(subject.get('price_date'))):
        return {
            'observed_at': peer['attempted_at'],
            'detail': f"Annual P/E {subject['multiple']:.2f}× · comparison median {peer['peer_median']:.2f}×"
                      f" · closes dated {subject['price_date']}",
        }
    return None


def _verified(context, association=None, *, saved=False):
    price = context['price_context']
    peer = context['peer_read_through']
    subject = peer.get('subject') or {}
    link = validated_price_filing_association(association)
    matching_price = (
        link is not None and link['ticker'] == context['ticker'] and link['sec_cik'] == context['sec_cik']
        and all(link['source_receipts'][1][key] == price.get(key)
                for key in ('source_url', 'observed_at', 'payload_sha256'))
    )
    saved_price_issuer = (
        saved and peer.get('status') == 'research_comparison'
        and subject.get('ticker') == context['ticker'] and subject.get('sec_cik') == context['sec_cik']
        and subject.get('price_date') == price.get('last_price_date')
        and _number(price.get('close')) and _number(subject.get('price'))
        and math.isclose(price['close'], subject['price'], rel_tol=1e-7, abs_tol=1e-6)
    )
    return {
        'financial': _financial_evidence(context),
        'prices': _price_evidence(price) if matching_price or saved_price_issuer else None,
        'peers': _peer_evidence(peer),
    }


def _saved_observations(profile_key, ticker, cik, sources, project_root):
    from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts

    try:
        snapshots = list_research_contexts(profile_key=profile_key, ticker=ticker, sec_cik=cik,
                                           project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    except (OSError, ValueError, TypeError, UnicodeError):
        return {}
    result = {}
    for snapshot in snapshots:
        verified = _verified(snapshot['context'], saved=True)
        for name in sources:
            observation = verified[name]
            if observation and (name not in result or observation['observed_at'] > result[name]['observed_at']):
                result[name] = {**observation, 'snapshot_id': snapshot['snapshot_id']}
    return result


def _description(name, source, context, projection):
    if source.get('status') in (None, 'not_requested'):
        return 'Not requested. Check Valuation & Peers to run a peer comparison.' if name == 'peers' else 'Not requested.'
    reason = source.get('reason')
    provider = {'financial': 'The SEC', 'prices': 'Yahoo Finance', 'peers': 'The peer lookup'}[name]
    transport = source_request_message(provider, source.get('transport_status'))
    if name == 'financial' and projection.get('period_end') and not projection['identity_conflict']:
        available = f"Verified reported period ended {projection['period_end']}."
        return available + (' ' + transport if transport else '')
    if name == 'prices' and validated_online_price_history(source, ticker=context['ticker']):
        return f"Completed close dated {source['last_price_date']}. Provider observation {source['observed_at']}."
    if name == 'peers' and source.get('status') == 'research_comparison':
        return f"Comparison verified on closes dated {source['subject']['price_date']}."
    if transport or reason in SOURCE_REASONS:
        return transport or SOURCE_REASONS[reason]
    if reason in SOURCE_OUTAGES[name]:
        return 'Source unavailable. Retry when the provider is available.'
    if name == 'peers':
        return peer_reason(reason)
    return 'No verified observation from this attempt. See Data Sources.'


def refresh_outcomes_html(state, context, bundle, peer_view, *, expected_cik, requested, project_root):
    """Display previous evidence without replacing the latest provider results."""
    sources = {'financial': bundle['financial'], 'prices': bundle['prices'], 'peers': peer_view}
    if all(source.get('status') in (None, 'not_requested') for source in sources.values()) and not requested:
        return ''
    profile, ticker = context['profile_key'], context['ticker']
    projection = bundle['projection']
    records = state.get(SESSION_KEY, {})
    scope = (profile, ticker)
    previous = records.get(scope, {})
    cik = expected_cik or context.get('sec_cik') or previous.get('sec_cik')
    histories = {}
    if _cik(cik) and not projection['identity_conflict']:
        if previous.get('sec_cik') == cik:
            histories = previous['evidence'].copy()
        verified = _verified(context, bundle['association'])
        for name in requested:
            record = verified[name]
            if record and context.get('sec_cik') == cik and (
                name not in histories or record['observed_at'] >= histories[name]['observed_at']
            ):
                histories[name] = record
        if histories:
            updated = {**records, scope: {'sec_cik': cik, 'evidence': histories}}
            if len(updated) > 20:
                del updated[next(iter(updated))]
            state[SESSION_KEY] = updated
    elif projection['identity_conflict'] and scope in records:
        state[SESSION_KEY] = {key: value for key, value in records.items() if key != scope}

    failed = {
        name for name, source in sources.items() if source.get('reason') in SOURCE_OUTAGES[name]
        and source.get('transport_status') != 'access_denied'
    }
    saved = _saved_observations(profile, ticker, cik, failed, project_root) if (
        failed and _cik(cik) and not projection['identity_conflict']
    ) else {}
    items = []
    for name, source in sources.items():
        description = _description(name, source, context, projection)
        history = max((record for record in (histories.get(name), saved.get(name)) if record),
                      key=lambda record: record['observed_at'], default=None) if name in failed else None
        historical = ''
        if history:
            historical = '<br><strong>Previous verified observation</strong> · ' + escape(
                f"{history['detail']} · observed {history['observed_at']}")
            if snapshot_id := history.get('snapshot_id'):
                href = '?' + urlencode(dict(mode='research', page='company-workbench', ticker=ticker,
                                            research_cik=cik, research_snapshot=snapshot_id, section='overview'))
                historical += f' <a href="{escape(href, quote=True)}" target="_self">Open saved snapshot</a>'
        items.append(f"<div><dt>{SOURCE_LABELS[name]}</dt><dd>{escape(description)}{historical}</dd></div>")
    return '<dl class="company-observation-context" aria-label="Research refresh outcomes">' + ''.join(items) + '</dl>'
