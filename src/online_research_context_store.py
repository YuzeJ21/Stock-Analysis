"""Bounded private normalized online research snapshots, with offline replay only.

These receipts are separate from annual SEC review receipts and canonical inputs.
A checksum verifies saved bytes; it is not a source approval or a signature.
"""
from __future__ import annotations

from base64 import b64decode, b64encode
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from itertools import islice
import json
import math
import os
from pathlib import Path
import re
import stat
import zlib

from src.sec_cover_observations import COVER_FIELDS, validate_cover_scope
from src.sec_native_quarter_comparisons import BASES as NATIVE_COMPARISON_BASES, FIELDS as NATIVE_COMPARISON_FIELDS
from src.sec_native_quarter_comparisons import reviewed_filing_revenue_definition
from src.sec_reported_numeric import SCHEMA as ARCHIVE_NUMBER_SCHEMA, valid_reported_numeric
from src.hosted_access_control import WorkspaceAction, WorkspaceResource
from src.workspace_authorization import require_workspace_access, workspace_storage_root
from src.workspace_evidence_policy import approved_snapshot_ids, require_new_evidence_allowed, require_snapshot_grant


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_VERSION = 'online-research-snapshot-v1'
CONTEXT_SCHEMA_VERSION = 'online-company-research-v1'
MAX_SNAPSHOT_BYTES = 512 * 1024
MAX_EXPANDED_SNAPSHOT_BYTES = 1024 * 1024
_COMPRESSED_SCHEMA = 'online-research-snapshot-zlib-v1'
MAX_SNAPSHOTS_PER_SCOPE = 100
MAX_RESEARCH_SCOPES = 100
MAX_JSON_DEPTH = 32
MAX_JSON_NODES = 40000
REPLAY_NOTICE = 'Historical saved research context. Explicitly refresh company research for current observations.'
_SCOPE_KEYS = ('profile_key', 'ticker', 'sec_cik')
_NATIVE_COMPARISON_KEYS = frozenset({'kind', 'currency', 'status', 'current', 'period_start', 'period_end',
    'current_period_end', 'comparison_basis', 'filed', 'form', 'accession', 'provisional', 'unaudited', 'fields'})
_SNAPSHOT_KEYS = {'schema_version', 'snapshot_id', 'snapshot_sha256', 'profile_key', 'ticker',
    'sec_cik', 'saved_at', 'observed_at', 'source_revision', 'context', 'historical', 'current', 'replay_notice'}
_RAW_KEYS = {'raw', 'body', 'raw_body', 'raw_payload', 'raw_response', 'response_body', 'payload',
    'bytes', 'base64', 'archive', 'archives', 'raw_archive', 'archive_body', 'html', 'xml'}
_METADATA_KEYS = {'observed_at', 'observed_at_utc', 'retrieved_at', 'retrieved_at_utc', 'fetched_at',
    'source_observed_at', 'association_observed_at', 'payload_sha256', 'raw_payload_sha256',
    'response_sha256', 'association_payload_sha256', 'source_last_modified', 'last_modified',
    'receipt_id', 'inventory_id', 'source_metadata_revision', 'metadata_revision', 'attempted_at',
    'packet_digest', 'digest', 'sha256'}


class ResearchSnapshotSizeError(ValueError):
    """The snapshot exceeds a storage or expansion limit."""

    def __init__(self, message, *, limit_kind='expanded'):
        super().__init__(message)
        self.limit_kind = limit_kind


def _json(value, *, max_bytes=None, limit_kind='expanded'):
    try:
        encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        if max_bytes is None:
            return encoder.encode(value).encode('ascii')
        output = bytearray()
        for chunk in encoder.iterencode(value):
            encoded = chunk.encode('ascii')
            if len(output) + len(encoded) > max_bytes:
                raise ResearchSnapshotSizeError('Research snapshot size limit exceeded', limit_kind=limit_kind)
            output.extend(encoded)
        return bytes(output)
    except ResearchSnapshotSizeError:
        raise
    except (TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise ValueError('Research context must be finite normalized JSON') from exc


def _digest(value):
    return sha256(_json(value)).hexdigest()


def _hex(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value) is not None


def _scope(profile_key, ticker, sec_cik):
    if (not isinstance(profile_key, str) or not 1 <= len(profile_key) <= 200
            or any(ord(c) < 32 for c in profile_key)):
        raise ValueError('Invalid research profile scope')
    if (not isinstance(ticker, str) or re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,19}', ticker) is None
            or '..' in ticker):
        raise ValueError('Invalid research ticker scope')
    if not isinstance(sec_cik, str) or re.fullmatch('[0-9]{10}', sec_cik) is None or int(sec_cik) == 0:
        raise ValueError('Invalid research CIK scope')
    return dict(profile_key=profile_key, ticker=ticker, sec_cik=sec_cik)


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Invalid research snapshot timestamp')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('Invalid research snapshot timestamp') from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('Research snapshot timestamp requires a timezone')
    return parsed.astimezone(timezone.utc)


def _eps_numeric_proof(value):
    """Recognize a bounded numeric provenance token, never a transport body.

    The existing inline parser rederives the amount from text/scale/sign. This
    permits exact replay of normalized EPS evidence without approving a source
    or treating a stored proof as a substitute for its original filing receipt.
    """
    required = {'value', 'raw_text', 'scale', 'sign', 'decimals', 'transformation',
        'context_id', 'unit_id', 'unit', 'concept', 'namespace_uri', 'source_ref'}
    optional = {'context_source_ref', 'unit_source_ref'}
    if (not isinstance(value, dict) or not required <= value.keys()
            or not value.keys() <= required | optional
            or value.get('concept') != 'EarningsPerShareDiluted' or value.get('unit') != 'USD/shares'
            or not isinstance(value.get('namespace_uri'), str)
            or re.fullmatch(r'https?://fasb.org/us-gaap/\d{4}', value['namespace_uri']) is None
            or type(value.get('value')) not in {int, float}):
        return False
    token = value.get('raw_text')
    if not isinstance(token, str) or not 0 <= len(token) <= 100 or token != token.strip():
        return False
    if value.get('transformation') == 'fixed-zero' and token not in {'', '-', '\u2013', '\u2014'}:
        if re.fullmatch(r'[+-]?0+(?:\.0+)?', token) is None:
            return False
    for name in ('context_id', 'unit_id'):
        if not isinstance(value.get(name), str) or re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,199}', value[name]) is None:
            return False
    pattern = (r'https://www\.sec\.gov/Archives/edgar/data/[1-9]\d{0,9}/\d{18}/'
               r'([A-Za-z0-9][A-Za-z0-9_.-]{0,180}\.(?:htm|html|xhtml))#([A-Za-z0-9_][A-Za-z0-9_.:-]{0,199})')
    for key in ('source_ref', *optional):
        if key not in value:
            continue
        match = re.fullmatch(pattern, value[key]) if isinstance(value[key], str) else None
        if match is None or '..' in match[1]:
            return False
        if key in optional and match[2] != value['context_id' if key == 'context_source_ref' else 'unit_id']:
            return False
    try:
        from src.sec_inline_filing import valid_numeric_proof
        return math.isfinite(value['value']) and abs(value['value']) <= 1e20 and valid_numeric_proof(value)
    except (TypeError, ValueError, OverflowError, AttributeError):
        return False


def _normalized(value):
    """Bound complexity before serializing, reject transport bodies at every level."""
    from src.sec_sap_snapshot_evidence import CIK as SAP_CIK, SUBJECT_PATH as SAP_SUBJECT_PATH, saved_sap_numeric_observation_indices
    active = set()
    nodes = 0
    cover_documents = set()
    inspection_numeric_nodes = set()

    def validate_comparison_rows(trend):
        rows = trend.get('comparative_periods', [])
        gaps = trend.get('comparative_gaps', {})
        if (not isinstance(rows, list) or len(rows) > len(NATIVE_COMPARISON_BASES)
                or not isinstance(gaps, dict) or not gaps.keys() <= NATIVE_COMPARISON_BASES.keys()
                or any(reason not in ('same_filing_comparison_unavailable', 'independent_comparison_revision_unresolved')
                       for reason in gaps.values())):
            raise ValueError('Invalid normalized native quarter comparisons')
        bases = set(gaps)
        for row in rows:
            if (not isinstance(row, dict) or row.keys() != _NATIVE_COMPARISON_KEYS
                    or not isinstance(row['comparison_basis'], str) or row['comparison_basis'] not in NATIVE_COMPARISON_BASES
                    or row['comparison_basis'] in bases or not isinstance(row['fields'], dict) or not row['fields']
                    or not row['fields'].keys() <= set(NATIVE_COMPARISON_FIELDS)
                    or any(not isinstance(field, dict) or field.get('reported_numeric_schema') != 'sec-native-table-number-v1'
                           for field in row['fields'].values())):
                raise ValueError('Invalid normalized native quarter comparison row')
            bases.add(row['comparison_basis'])

    def cover_owner(path, owner):
        if path in {('peer_read_through', 'subject'), ('peer_read_through', 'subject_source_context')}:
            if (owner.get('ticker', value.get('ticker')), owner.get('sec_cik')) != (value.get('ticker'), value.get('sec_cik')):
                raise ValueError('Normalized selected-security cover owner scope mismatch')
            return value.get('ticker'), value.get('sec_cik')
        if len(path) == 3 and path[:2] == ('peer_read_through', 'peers') and type(path[2]) is int:
            return owner.get('ticker'), owner.get('sec_cik')
        if (len(path) in {4, 5} and path[:2] == ('peer_read_through', 'excluded')
                and type(path[2]) is int and path[3] == 'diagnostics'
                and (len(path) == 4 or path[4] == 'independent_observation_not_in_benchmark')):
            excluded = value['peer_read_through']['excluded'][path[2]]
            diagnostics = excluded.get('diagnostics')
            ticker, cik = owner.get('ticker'), owner.get('sec_cik')
            if (not isinstance(diagnostics, dict) or excluded.get('ticker') != ticker
                    or excluded.get('sec_cik', cik) != cik
                    or (diagnostics.get('ticker'), diagnostics.get('sec_cik')) != (ticker, cik)):
                raise ValueError('Normalized selected-security excluded cover owner scope mismatch')
            return ticker, cik
        raise ValueError('Normalized cover evidence is outside selected-security document scope')

    def visit(item, depth, path=()):
        nonlocal nodes
        nodes += 1
        if depth > MAX_JSON_DEPTH or nodes > MAX_JSON_NODES:
            raise ValueError('Research context depth or node limit exceeded')
        if (path == SAP_SUBJECT_PATH and isinstance(item, dict)
                and (value.get('ticker') == 'SAP' or value.get('sec_cik') == SAP_CIK
                     or item.get('ticker') == 'SAP' or item.get('sec_cik') == SAP_CIK)):
            indices = saved_sap_numeric_observation_indices(item, context=value)
            if indices is None:
                raise ValueError('Normalized SAP security observations do not match the saved filing scope')
            inspection_numeric_nodes.update(SAP_SUBJECT_PATH + ('evidence_observations', index) for index in indices)
        if path == ('business_trend', 'bank_annual'):
            from src.sec_online_ibn_evidence import valid_saved_ibn_annual
            if not valid_saved_ibn_annual(item, context=value):
                raise ValueError('Normalized bank evidence is invalid or outside its exact filing scope')
        if path == ('business_trend', 'bank_interim'):
            from src.sec_online_ibn_interim_evidence import valid_saved_ibn_interim
            if not valid_saved_ibn_interim(item, context=value):
                raise ValueError('Normalized interim bank evidence is invalid or outside its exact filing scope')
        if path == ('business_trend', 'bank_interim_comparison'):
            from src.sec_online_ibn_interim_evidence import valid_saved_ibn_interim_comparison
            if not valid_saved_ibn_interim_comparison(item, context=value):
                raise ValueError('Normalized interim comparison evidence is invalid or outside its exact filing scope')
        if path == ('business_trend', 'capital_purchase_evidence'):
            from src.sec_online_quarter_evidence import valid_saved_capital_purchase_evidence
            if not valid_saved_capital_purchase_evidence(item, context=value):
                raise ValueError('Normalized capital purchase evidence is invalid or outside its exact filing scope')
        if path == ('business_trend', 'nee_quarter_cash'):
            from src.sec_nee_quarter_cash import valid_saved_nee_quarter_cash

            if not valid_saved_nee_quarter_cash(item, context=value):
                raise ValueError('Normalized NEE quarterly cash evidence is invalid or outside its exact filing scope')
        if path == ('business_trend', 'cash_reconciliation'):
            from src.sec_tsm_quarter_cash import cash_filing_events, matches_reviewed_cumulative_cash, valid_cash_reconciliation
            from src.online_filing_context import validated_filing_inventory

            as_of = _timestamp(value['observed_at'])
            inventory = validated_filing_inventory(value.get('filing_inventory'), ticker=value['ticker'],
                expected_cik=value['sec_cik'], as_of=as_of, allow_historical=True)
            row = _direct_native_quarter(value) or {}
            current = (row.get('fields') or {}).get('revenue')
            if not (inventory and cash_filing_events(inventory) and valid_cash_reconciliation(item, current=current, as_of=as_of)
                    and matches_reviewed_cumulative_cash(item, value['business_trend']['periods'])):
                raise ValueError('Normalized cash reconciliation is invalid or outside its exact filing scope')
        if path == ('business_trend', 'ase_net_ppe_payments'):
            from src.sec_online_native_quarter_evidence import valid_ase_net_ppe_payments

            if not valid_ase_net_ppe_payments(item, context=value, periods=value['business_trend']['periods']):
                raise ValueError('Normalized ASE net PP&E evidence is invalid or outside its exact filing scope')
        if item is None or isinstance(item, bool):
            return
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            if isinstance(item, float) and not math.isfinite(item):
                raise ValueError('Research context must contain finite numbers')
            return
        if isinstance(item, str):
            if len(item) > MAX_SNAPSHOT_BYTES:
                raise ResearchSnapshotSizeError('Research snapshot size limit exceeded', limit_kind='field')
            if item.lstrip().lower().startswith('data:') and ';base64,' in item.lower():
                raise ValueError('Research context must contain normalized observations, not base64 bodies')
            return
        if not isinstance(item, (dict, list)):
            raise ValueError('Research context must contain normalized JSON values')
        if id(item) in active:
            raise ValueError('Research context depth or cycle limit exceeded')
        active.add(id(item))
        if isinstance(item, dict):
            if path == ('business_trend',):
                validate_comparison_rows(item)
            if any(isinstance(key, str) and key.lower() in {'reported_text', 'reported_numeric_schema'} for key in item):
                typed = (len(path) == 5 and path[:2] == ('business_trend', 'periods')
                    and type(path[2]) is int and path[3] in {'fields', 'cumulative_fields'}
                    and isinstance(path[4], str))
                comparative = (len(path) == 5 and path[:2] == ('business_trend', 'comparative_periods')
                    and type(path[2]) is int and path[3] == 'fields' and isinstance(path[4], str))
                bank_field = (len(path) == 6 and path[0] == 'business_trend' and path[1] in {'bank_annual', 'bank_interim'}
                    and path[2] == 'periods' and type(path[3]) is int and path[4] == 'fields' and isinstance(path[5], str))
                bank_baseline = (len(path) == 7 and path[:5] == ('business_trend', 'bank_interim_comparison', 'baseline', 'periods', 0)
                    and path[5] == 'fields' and isinstance(path[6], str))
                capital_field = (len(path) == 4 and path[:3] == ('business_trend', 'capital_purchase_evidence', 'fields')
                    and isinstance(path[3], str))
                row = value['business_trend']['periods'][path[2]] if typed else None
                valid = False
                if len(path) == 3 and path[:2] == ('business_trend', 'ase_net_ppe_payments'):
                    valid = item.get('reported_numeric_schema') == 'sec-native-table-number-v1'
                elif len(path) == 3 and path[:2] == ('business_trend', 'nee_quarter_cash'):
                    valid = path[2] in {'six_months', 'nine_months'}
                elif capital_field:
                    valid = item.get('reported_numeric_schema') == 'sec-nee-capital-purchase-number-v1'
                elif bank_field or bank_baseline:
                    marker = 'sec-ibn-bank-number-v1' if path[1] == 'bank_annual' else 'sec-ibn-interim-number-v1'
                    valid = item.get('reported_numeric_schema') == marker
                elif comparative:
                    from src.sec_online_native_quarter_evidence import valid_native_quarter_comparative_field
                    prior = value['business_trend']['comparative_periods'][path[2]]
                    valid = valid_native_quarter_comparative_field(item, context=value, row=prior, field_name=path[4])
                elif typed and item.get('reported_numeric_schema') == 'sec-native-table-number-v1':
                    from src.sec_online_native_quarter_evidence import valid_native_quarter_field
                    valid = path[3] == 'fields' and valid_native_quarter_field(item, context=value, row=row, field_name=path[4])
                elif typed:
                    valid = valid_reported_numeric(item, context=value, row=row, field_name=path[4],
                                                   cumulative=path[3] == 'cumulative_fields')
                if not valid:
                    raise ValueError('Normalized reported numeric proof is invalid or outside its typed filing field')
            for key, child in item.items():
                if not isinstance(key, str) or not key or len(key) > 200:
                    raise ValueError('Invalid normalized research context key')
                name = key.lower()
                if name in COVER_FIELDS and (key != name or path not in cover_documents):
                    raise ValueError('Normalized cover fields require a validated selected-security document')
                numeric_token = name == 'raw_text' and (path in inspection_numeric_nodes or _eps_numeric_proof(item))
                if (name in _RAW_KEYS or 'base64' in name or name.endswith('_body')
                        or name.endswith('_bytes') or name.startswith('raw_') and not name.endswith(('_sha256', '_digest')) and not numeric_token):
                    raise ValueError('Research context must contain normalized observations, not raw/archive fields')
                if key == 'selected_security_scope' and isinstance(child, dict) and child.get('status') == 'supported_common':
                    ticker, cik = cover_owner(path, item)
                    validate_cover_scope(child, ticker=ticker, cik=cik)
                    cover_documents.update(path + (key, 'documents', index) for index, document in enumerate(child['documents'])
                        if 'cover_observations' in document)
                elif key == 'selected_security_scope' and isinstance(child, dict) and child.get('status') == 'inspection_only':
                    from src.sec_tsm_snapshot_evidence import POLICY_ID, SUBJECT_PATH, saved_tsm_numeric_observation_indices

                    if path + (key,) == SUBJECT_PATH and child.get('policy_id') == POLICY_ID:
                        indices = saved_tsm_numeric_observation_indices(child, context=value)
                        if not indices:
                            raise ValueError('Normalized TSM security observations do not match the saved filing scope')
                        inspection_numeric_nodes.update(SUBJECT_PATH + ('evidence_observations', index) for index in indices)
                visit(child, depth + 1, path + (key,))
        else:
            for index, child in enumerate(item):
                visit(child, depth + 1, path + (index,))
        active.remove(id(item))

    visit(value, 0)
    raw = _json(value, max_bytes=MAX_EXPANDED_SNAPSHOT_BYTES)
    return json.loads(raw)


def _context(context, scope=None):
    if not isinstance(context, dict) or context.get('schema_version') != CONTEXT_SCHEMA_VERSION:
        raise ValueError('Unsupported research context schema')
    own_scope = _scope(*(context.get(key) for key in _SCOPE_KEYS))
    if scope is not None and scope != own_scope:
        raise ValueError('Research context scope mismatch')
    _timestamp(context.get('observed_at'))
    revision = context.get('source_revision')
    if not isinstance(revision, str) or not 1 <= len(revision) <= 200 or any(ord(c) < 32 for c in revision):
        raise ValueError('Invalid semantic source revision')
    if context.get('saved_readiness_promoted') is not False or context.get('commercial_eligible') is not False:
        raise ValueError('Research context cannot promote saved readiness or commercial eligibility')
    return _normalized(context)


def _identity(context):
    return dict(schema_version=SCHEMA_VERSION, **{key: context[key] for key in _SCOPE_KEYS}, context=context)


def _snapshot(context):
    result = dict(schema_version=SCHEMA_VERSION, snapshot_id=_digest(_identity(context)),
        **{key: context[key] for key in _SCOPE_KEYS},
        saved_at=datetime.now(timezone.utc).isoformat(), observed_at=context['observed_at'],
        source_revision=context['source_revision'], context=context, historical=True, current=False,
        replay_notice=REPLAY_NOTICE)
    result['snapshot_sha256'] = _digest(result)
    return result


def _validate_snapshot(snapshot, *, scope=None, snapshot_id=None):
    if not isinstance(snapshot, dict) or set(snapshot) != _SNAPSHOT_KEYS or snapshot.get('schema_version') != SCHEMA_VERSION:
        raise ValueError('Invalid saved research snapshot schema')
    own_scope = _scope(*(snapshot.get(key) for key in _SCOPE_KEYS))
    if scope is not None and own_scope != scope:
        raise ValueError('Saved research snapshot scope mismatch')
    context = _context(snapshot['context'], own_scope)
    _timestamp(snapshot['saved_at'])
    if (snapshot['observed_at'] != context['observed_at'] or snapshot['source_revision'] != context['source_revision']
            or snapshot['historical'] is not True or snapshot['current'] is not False
            or snapshot['replay_notice'] != REPLAY_NOTICE):
        raise ValueError('Invalid historical research snapshot metadata')
    if (not _hex(snapshot['snapshot_id']) or snapshot_id is not None and snapshot_id != snapshot['snapshot_id']
            or snapshot['snapshot_id'] != _digest(_identity(context))):
        raise ValueError('Research snapshot identity digest mismatch')
    if (not _hex(snapshot['snapshot_sha256']) or snapshot['snapshot_sha256'] !=
            _digest({key: value for key, value in snapshot.items() if key != 'snapshot_sha256'})):
        raise ValueError('Research snapshot checksum mismatch')
    return snapshot


def _root(project_root):
    return workspace_storage_root(PROJECT_ROOT if project_root is None else project_root)


def _safe(path, root):
    if not path.is_relative_to(root):
        raise ValueError('Research snapshot path escaped its store')
    cursor = path
    while cursor != root:
        if cursor.is_symlink():
            raise ValueError('Research snapshot store contains a symlink')
        cursor = cursor.parent
    if not path.resolve().is_relative_to(root):
        raise ValueError('Research snapshot path escaped its store')
    return path


def _store_root(root):
    return root / 'outputs/local/online-research-contexts'


def _profile_path(profile_key, project_root):
    # Validate the profile without accepting path-bearing ticker/CIK inputs.
    _scope(profile_key, 'VALID', '0000000001')
    root = _root(project_root)
    return _safe(_store_root(root) / sha256(profile_key.encode()).hexdigest(), root), root


def _directory(scope, project_root):
    profile, root = _profile_path(scope['profile_key'], project_root)
    return _safe(profile / scope['sec_cik'] / scope['ticker'], root), root


def _entries(directory, root, limit):
    _safe(directory, root)
    try:
        with os.scandir(directory) as entries:
            paths = [Path(entry.path) for entry in islice(entries, limit + 1)]
    except FileNotFoundError:
        return []
    if len(paths) > limit:
        raise ValueError('Saved research history limit exceeded')
    return sorted(paths)


def _read(path, root):
    _safe(path, root)
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
        with os.fdopen(descriptor, 'rb') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_SNAPSHOT_BYTES:
                raise ValueError('Saved research snapshot size/type limit exceeded')
            raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
    except FileNotFoundError as exc:
        raise ValueError('Saved research snapshot not found') from exc
    if not 0 < len(raw) <= MAX_SNAPSHOT_BYTES:
        raise ValueError('Saved research snapshot size limit exceeded')
    snapshot = _parse_json(raw)
    if isinstance(snapshot, dict) and snapshot.get('schema_version') == _COMPRESSED_SCHEMA:
        snapshot = _expand_snapshot(snapshot)
    return snapshot


def _parse_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Saved research snapshot has a duplicate JSON key')
            result[key] = value
        return result

    def constant(_):
        raise ValueError('Saved research snapshot has a nonfinite number')

    try:
        return json.loads(raw, object_pairs_hook=unique, parse_constant=constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError) as exc:
        raise ValueError('Saved research snapshot could not be parsed') from exc


def _expand_snapshot(wrapper):
    size = wrapper.get('expanded_bytes')
    payload = wrapper.get('payload_base64')
    if (set(wrapper) != {'schema_version', 'expanded_bytes', 'payload_base64'}
            or type(size) is not int or not 0 < size <= MAX_EXPANDED_SNAPSHOT_BYTES
            or not isinstance(payload, str) or not payload):
        raise ValueError('Invalid compressed research snapshot envelope')
    try:
        compressed = b64decode(payload, validate=True)
        if b64encode(compressed).decode('ascii') != payload:
            raise ValueError('Noncanonical compressed research snapshot encoding')
        decoder = zlib.decompressobj()
        expanded = decoder.decompress(compressed, size + 1)
    except (ValueError, zlib.error) as exc:
        raise ValueError('Invalid compressed research snapshot payload') from exc
    if (len(expanded) != size or not decoder.eof
            or decoder.unconsumed_tail or decoder.unused_data):
        raise ValueError('Invalid compressed research snapshot stream or size')
    return _parse_json(expanded)


def _stored_snapshot(snapshot):
    raw = _json(snapshot, max_bytes=MAX_EXPANDED_SNAPSHOT_BYTES - 1) + b'\n'
    if len(raw) <= MAX_SNAPSHOT_BYTES:
        return raw
    compressed = zlib.compress(raw)
    wrapper = dict(schema_version=_COMPRESSED_SCHEMA, expanded_bytes=len(raw),
                   payload_base64=b64encode(compressed).decode('ascii'))
    return _json(wrapper, max_bytes=MAX_SNAPSHOT_BYTES - 1, limit_kind='stored') + b'\n'


def _limit(value, maximum):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise ValueError('Invalid saved research list limit')
    return value


def load_research_context(snapshot_id, *, profile_key, ticker, sec_cik, project_root=None):
    """Read one exact selected-profile/company snapshot; never fetch or mark live."""
    session = require_workspace_access(profile_key, WorkspaceAction.READ, WorkspaceResource.SAVED_WORKSPACE_STATE)
    grant_scope = dict(snapshot_id=snapshot_id, ticker=ticker, sec_cik=sec_cik)
    require_snapshot_grant(session, **grant_scope)
    scope = _scope(profile_key, ticker, sec_cik)
    if not _hex(snapshot_id):
        raise ValueError('Invalid research snapshot identifier')
    directory, root = _directory(scope, project_root)
    snapshot = _validate_snapshot(_read(directory / (snapshot_id + '.json'), root), scope=scope, snapshot_id=snapshot_id)
    if session is not None and session.retained_evidence is not None:
        require_snapshot_grant(require_workspace_access(profile_key), **grant_scope)
    return snapshot


def list_research_contexts(*, profile_key, ticker, sec_cik, project_root=None, limit=20):
    """Return newest first; invalid matching saved content fails this exact scope."""
    session = require_workspace_access(profile_key, WorkspaceAction.READ, WorkspaceResource.SAVED_WORKSPACE_STATE)
    scope = _scope(profile_key, ticker, sec_cik)
    _limit(limit, MAX_SNAPSHOTS_PER_SCOPE)
    if session is not None and session.retained_evidence is not None:
        rows = [load_research_context(snapshot_id, **scope, project_root=project_root)
            for snapshot_id in approved_snapshot_ids(session, ticker=ticker, sec_cik=sec_cik)]
        return sorted(rows, key=lambda row: (_timestamp(row['saved_at']), row['snapshot_id']), reverse=True)[:limit]
    directory, root = _directory(scope, project_root)
    result = []
    for path in _entries(directory, root, MAX_SNAPSHOTS_PER_SCOPE):
        _safe(path, root)
        if path.suffix != '.json' or not _hex(path.stem):
            raise ValueError('Invalid saved research snapshot file identity')
        result.append(_validate_snapshot(_read(path, root), scope=scope, snapshot_id=path.stem))
    return sorted(result, key=lambda row: (_timestamp(row['saved_at']), row['snapshot_id']), reverse=True)[:limit]


def _publish_snapshot(raw, pending, target, directory_fd):
    pending.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    descriptor = os.open(pending, flags, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            if handle.write(raw) != len(raw):
                raise OSError('Incomplete research snapshot write')
            handle.flush()
            os.fsync(handle.fileno())
        # Link the complete file without replacing an existing immutable ID.
        os.link(pending, target.name, dst_dir_fd=directory_fd, follow_symlinks=False)
    finally:
        pending.unlink(missing_ok=True)


def save_research_context(context, *, profile_key, ticker, sec_cik, project_root=None):
    """Save an immutable normalized copy; exact repeated inputs are idempotent."""
    session = require_workspace_access(profile_key, WorkspaceAction.APPEND, WorkspaceResource.SAVED_WORKSPACE_STATE)
    require_new_evidence_allowed(session)
    try:
        import fcntl
    except ImportError as exc:
        raise OSError('Research snapshot saves require local filesystem locking') from exc

    scope = _scope(profile_key, ticker, sec_cik)
    snapshot = _snapshot(_context(context, scope))
    raw = _stored_snapshot(snapshot)
    directory, root = _directory(scope, project_root)
    store = _store_root(root)
    directory.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        pending = _safe(store / '.pending' / directory.relative_to(store) / 'snapshot.tmp', root)
        existing = list_research_contexts(**scope, project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
        for saved in existing:
            if saved['snapshot_id'] == snapshot['snapshot_id']:
                os.fsync(directory_fd)
                return saved
        if len(existing) >= MAX_SNAPSHOTS_PER_SCOPE:
            raise ValueError('Saved research history limit exceeded')
        target = _safe(directory / (snapshot['snapshot_id'] + '.json'), root)
        require_workspace_access(profile_key, WorkspaceAction.APPEND, WorkspaceResource.SAVED_WORKSPACE_STATE)
        # A stopped writer can leave a pending file; clear it only while still
        # authorized to publish. Pending files are never included in history.
        pending.unlink(missing_ok=True)
        try:
            _publish_snapshot(raw, pending, target, directory_fd)
        except FileExistsError:
            snapshot = load_research_context(snapshot['snapshot_id'], **scope, project_root=project_root)
        os.fsync(directory_fd)
        return snapshot
    finally:
        os.close(directory_fd)


def _metadata_key(key):
    return key in _METADATA_KEYS or key.endswith(('_sha256', '_observed_at'))


def _without_metadata(value):
    if isinstance(value, dict):
        return {key: _without_metadata(child) for key, child in value.items() if not _metadata_key(key)}
    if isinstance(value, list):
        return [_without_metadata(child) for child in value]
    return value


def _metadata(value, path=''):
    result = {}
    if isinstance(value, dict):
        for key, child in value.items():
            name = path + '/' + key
            if _metadata_key(key):
                result[name] = child
            else:
                result.update(_metadata(child, name))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            result.update(_metadata(child, path + '/' + str(index)))
    return result


def _comparison_context(value):
    if isinstance(value, dict) and value.get('schema_version') == SCHEMA_VERSION:
        return _validate_snapshot(value)['context']
    return _context(value)


def _direct_native_quarter(context):
    periods = (context.get('business_trend') or {}).get('periods', [])
    rows = [row for row in periods if row.get('period_basis') == 'direct_quarter'
            and row.get('current') is True and row.get('status') == 'available'
            and any(field.get('reported_numeric_schema') == 'sec-native-table-number-v1'
                    for field in row.get('fields', {}).values())]
    return rows[0] if len(rows) == 1 else None


def _compare_native_amount(baseline, current, *, definition_confirmed=False):
    if any(not field or field.get('reported_numeric_schema') != 'sec-native-table-number-v1'
           for field in (baseline, current)):
        return 'withheld', 'No standalone-quarter figure in both filings'
    if (any(baseline[k] != current[k] for k in ('taxonomy', 'unit', 'rights_status'))
            or (baseline['concept'] != current['concept'] and not definition_confirmed)):
        return 'withheld', 'Filing field definitions differ'
    quantum, current_quantum = (
        Decimal(10) ** (field['scale'] - len(field['reported_text'].partition('.')[2].rstrip(' )')))
        for field in (baseline, current)
    )
    if current_quantum > quantum:
        return 'withheld', 'Later filing reports at lower precision'
    left, right = (Decimal(str(field['value'])) for field in (baseline, current))
    rounded = (right / quantum).to_integral_value(rounding=ROUND_HALF_UP) * quantum
    return ('agrees_at_baseline_precision' if rounded == left else 'differs_at_baseline_precision'), None


def compare_native_filing_pair(before, after):
    """Compare separate validated SEC filings for one direct quarter and profile."""
    left, right = _comparison_context(before), _comparison_context(after)
    if any(left[key] != right[key] for key in _SCOPE_KEYS):
        raise ValueError('Research filing pair scope mismatch')
    baseline, current = _direct_native_quarter(left), _direct_native_quarter(right)
    if not baseline or not current:
        return {'status': 'unavailable', 'reason': 'A directly reported quarter is missing or unverified'}
    if baseline['accession'] == current['accession']:
        return {'status': 'same_filing', 'reason': 'Both observations use the same filing'}
    if any(baseline[k] != current[k] for k in ('period_start', 'period_end', 'currency')):
        return {'status': 'withheld', 'reason': 'Quarter dates or reporting currencies differ'}

    def filing(row):
        field = next(field for field in row['fields'].values()
                     if field.get('reported_numeric_schema') == 'sec-native-table-number-v1')
        return {key: field[key] for key in ('source_url', 'accession', 'filed', 'accepted_at', 'observed_at')}

    earlier, later = filing(baseline), filing(current)
    if (_timestamp(later['accepted_at']) <= _timestamp(earlier['accepted_at'])
            or _timestamp(right['observed_at']) < _timestamp(left['observed_at'])):
        return {'status': 'withheld', 'reason': 'A later SEC acceptance and ordered observations are required'}
    fields = {}
    for name in NATIVE_COMPARISON_FIELDS:
        old, new = (row['fields'].get(name) for row in (baseline, current))
        evidence = reviewed_filing_revenue_definition(old, new) if name == 'revenue' else None
        status, reason = _compare_native_amount(old, new, definition_confirmed=evidence is not None)
        fields[name] = dict(status=status, reason=reason, baseline=old, current=new)
        if evidence:
            fields[name]['definition_evidence'] = evidence
    result = dict(status='available', baseline=earlier, current=later, fields=fields,
                  period_start=current['period_start'], period_end=current['period_end'], currency=current['currency'])
    from src.sec_tsm_quarter_cash import is_reviewed_cash_scope

    if is_reviewed_cash_scope(current['fields'].get('revenue')):
        result['cash_reconciliation'] = right['business_trend'].get('cash_reconciliation')
    return result


def find_saved_native_filing_pair(snapshots, after):
    """Choose the newest compatible observed baseline from verified saved snapshots."""
    current = _direct_native_quarter(_comparison_context(after))
    if current is None:
        return None
    for snapshot in snapshots:
        older = _direct_native_quarter(snapshot['context'])
        if older and older['accession'] != current['accession'] and all(
                older[k] == current[k] for k in ('period_start', 'period_end', 'currency')):
            pair = compare_native_filing_pair(snapshot, after)
            if pair['status'] == 'available':
                return snapshot, pair
    return None


def _archive_quarter(context):
    from src.online_filing_context import _ref
    from src.sec_exact_filing import MAP_URL, RIGHTS, SOURCE_ID

    periods = (context.get('business_trend') or {}).get('periods', [])
    rows = [row for row in periods if row.get('kind') == 'quarterly'
            and row.get('status') == 'available' and row.get('currency') == 'USD'
            and row.get('form') == '10-Q'
            and (row.get('fields', {}).get('revenue') or {}).get('reported_numeric_schema') == ARCHIVE_NUMBER_SCHEMA]
    if len(rows) != 1:
        return None
    row = rows[0]
    revenue = row['fields']['revenue']
    binding = ('source_url', 'observed_at', 'payload_sha256', 'accepted_at')
    if any(field.get('reported_numeric_schema') != ARCHIVE_NUMBER_SCHEMA or field.get('taxonomy') != 'us-gaap'
           or field.get('source_id') != SOURCE_ID or any(field[key] != revenue[key] for key in binding)
           for field in row['fields'].values()):
        return None
    receipts = [ref for ref in context.get('source_receipts', []) if ref.get('source') == 'exact_quarter_receipt']
    urls = (MAP_URL, f"https://data.sec.gov/submissions/CIK{context['sec_cik']}.json", revenue['source_url'])
    as_of = _timestamp(context['observed_at'])
    if len(receipts) != 3 or any(ref.get('rights_status') != RIGHTS or not _ref(ref, url, as_of, historical=True)
                                 for ref, url in zip(receipts, urls)):
        return None
    times = [_timestamp(ref['observed_at']) for ref in receipts]
    if (times != sorted(times) or times[-1] - times[0] > timedelta(hours=24)
            or any(receipts[-1][key] != revenue[key] for key in ('observed_at', 'payload_sha256'))):
        return None
    filing = {key: revenue[key] for key in ('source_url', 'accession', 'filed', 'accepted_at',
              'observed_at', 'payload_sha256', 'period_start', 'period_end')}
    return row, filing


def compare_exact_filing_pair(before, after):
    """Compare just the compatible direct periods of two verified observations."""
    from src.online_research_tools import _compatible, _definition

    left, right = _comparison_context(before), _comparison_context(after)
    if any(left[key] != right[key] for key in _SCOPE_KEYS):
        raise ValueError('Research filing pair scope mismatch')
    if _direct_native_quarter(right):
        return compare_native_filing_pair(before, after)

    baseline, current = _archive_quarter(left), _archive_quarter(right)
    if not baseline or not current:
        return {'status': 'withheld', 'reason': 'Exact standalone-quarter evidence is missing or unverified'}
    old_row, old_filing = baseline
    new_row, new_filing = current
    if old_filing['accession'] == new_filing['accession']:
        return {'status': 'same_filing', 'reason': 'Both observations use the same filing'}
    if not _compatible(old_row, new_row, 'quarterly', sequential=True):
        return {'status': 'withheld', 'reason': 'Consecutive standalone quarters in the same currency are required'}
    if (_timestamp(new_filing['accepted_at']) <= _timestamp(old_filing['accepted_at'])
            or _timestamp(new_filing['observed_at']) < _timestamp(old_filing['observed_at'])
            or _timestamp(right['observed_at']) < _timestamp(left['observed_at'])):
        return {'status': 'withheld', 'reason': 'A later SEC acceptance and ordered observations are required'}
    fields = {}
    for name in NATIVE_COMPARISON_FIELDS:
        old, new = (row['fields'].get(name) for row in (old_row, new_row))
        reason = None
        if old is None or new is None:
            cumulative_only = all(
                name not in row['fields'] and (row.get('cumulative_fields', {}).get(name) or {}).get(
                    'reported_numeric_schema') == ARCHIVE_NUMBER_SCHEMA for row in (old_row, new_row))
            reason = ('Both filings report only a year-to-date figure' if cumulative_only
                      else 'No standalone-quarter figure in both filings')
        elif not _definition(old, new):
            reason = 'Filing field definitions differ'
        change = None if reason else new['value'] - old['value']
        status = 'withheld' if change is None else 'increased' if change > 0 else 'decreased' if change < 0 else 'unchanged'
        fields[name] = dict(status=status, reason=reason, baseline=old, current=new, change=change)
    return dict(status='available', comparison_basis='quarter_over_quarter', currency=old_row['currency'],
                baseline=old_filing, current=new_filing, fields=fields)


def find_saved_filing_pair(snapshots, after):
    """Select a compatible saved baseline using the current filing's comparison method."""
    current = _comparison_context(after)
    if _direct_native_quarter(current):
        return find_saved_native_filing_pair(snapshots, after)
    if not _archive_quarter(current):
        return None
    for snapshot in snapshots:
        if _archive_quarter(snapshot['context']):
            pair = compare_exact_filing_pair(snapshot, after)
            if pair['status'] == 'available':
                return snapshot, pair
    return None


def _assumptions(context):
    value = context.get('assumptions')
    scenario = context.get('scenario')
    if value is None and isinstance(scenario, dict):
        # The current context schema stores a result with nested assumptions;
        # a direct parameter dictionary is also useful for retained drafts.
        value = scenario.get('assumptions') if 'schema_version' in scenario or 'status' in scenario else scenario
    if isinstance(value, dict):
        return {key: child for key, child in value.items()
            if key not in {'source_revenue', 'source_period_start', 'source_period_end', 'growth_path'}}
    return value


def compare_research_contexts(before, after):
    """Separate source facts/versions, transport metadata and user-authored inputs."""
    right = _comparison_context(after)
    result = dict(status='baseline_missing', source_changed=False, financial_changed=False,
        filing_changed=False, source_metadata_changed=False, assumptions_changed=False,
        notes_changed=False, changed_sections=[])
    if before is None:
        return result
    left = _comparison_context(before)
    if any(left[key] != right[key] for key in _SCOPE_KEYS):
        raise ValueError('Research snapshot comparison scope mismatch')
    sections = ('business_trend', 'earnings_components', 'filing_inventory', 'filing_coverage',
        'peer_read_through', 'forward_view', 'decision_lab', 'gaps', 'status')
    result['changed_sections'] = [key for key in sections
        if _without_metadata(left.get(key)) != _without_metadata(right.get(key))]
    result['source_changed'] = left['source_revision'] != right['source_revision']
    result['financial_changed'] = any(key in result['changed_sections'] for key in ('business_trend', 'earnings_components'))
    result['filing_changed'] = any(key in result['changed_sections'] for key in ('filing_inventory', 'filing_coverage'))
    result['source_metadata_changed'] = (left.get('source_receipts') != right.get('source_receipts') or
        _metadata({key: value for key, value in left.items() if key not in ('notes', 'scenario', 'assumptions')}) !=
        _metadata({key: value for key, value in right.items() if key not in ('notes', 'scenario', 'assumptions')}))
    result['assumptions_changed'] = _assumptions(left) != _assumptions(right)
    result['notes_changed'] = left.get('notes') != right.get('notes')
    result['status'] = ('changed' if result['source_changed'] or result['financial_changed'] or result['filing_changed']
        else 'user_inputs_changed' if result['assumptions_changed'] or result['notes_changed']
        else 'source_metadata_only' if result['source_metadata_changed']
        else 'changed' if result['changed_sections'] else 'unchanged')
    return result


def list_research_context_scopes(profile_key, *, project_root=None, limit=MAX_RESEARCH_SCOPES):
    """Bounded Monitor index; a damaged company does not hide verified scopes."""
    session = require_workspace_access(profile_key, WorkspaceAction.READ, WorkspaceResource.SAVED_WORKSPACE_STATE)
    _limit(limit, MAX_RESEARCH_SCOPES)
    if session is not None and session.retained_evidence is not None:
        result = dict(scopes=[], errors=[])
        now = datetime.now(timezone.utc).timestamp()
        scopes = sorted({(grant.ticker, grant.sec_cik) for grant in session.retained_evidence
            if grant.expires_at > now})
        if len(scopes) > limit:
            result['errors'].append('Additional approved research scopes exceed this bounded Monitor list.')
        for ticker, sec_cik in scopes[:limit]:
            try:
                rows = list_research_contexts(profile_key=profile_key, ticker=ticker, sec_cik=sec_cik,
                    project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
                if rows:
                    result['scopes'].append(dict(profile_key=profile_key, ticker=ticker, sec_cik=sec_cik,
                        snapshot_count=len(rows), latest_snapshot_id=rows[0]['snapshot_id'], saved_at=rows[0]['saved_at']))
            except (ValueError, OSError):
                result['errors'].append('Approved saved research could not be verified.')
        return result
    profile, root = _profile_path(profile_key, project_root)
    result = dict(scopes=[], errors=[])
    try:
        issuers = _entries(profile, root, MAX_RESEARCH_SCOPES)
    except (ValueError, OSError):
        result['errors'].append('Saved online research issuer list could not be verified or exceeds its limit.')
        return result
    examined = 0
    for issuer in issuers:
        try:
            _safe(issuer, root)
            _scope(profile_key, 'VALID', issuer.name)
            companies = _entries(issuer, root, MAX_RESEARCH_SCOPES)
        except (ValueError, OSError):
            result['errors'].append('A saved online research issuer scope could not be verified.')
            continue
        for company in companies:
            if examined >= limit:
                result['errors'].append('Additional saved online research scopes exceed this bounded Monitor list. Exact snapshot links remain available.')
                return result
            examined += 1
            try:
                scope = _scope(profile_key, company.name, issuer.name)
                rows = list_research_contexts(**scope, project_root=project_root, limit=MAX_SNAPSHOTS_PER_SCOPE)
                if rows:
                    result['scopes'].append(dict(**scope, snapshot_count=len(rows),
                        latest_snapshot_id=rows[0]['snapshot_id'], saved_at=rows[0]['saved_at']))
            except (ValueError, OSError):
                result['errors'].append('A saved online research company scope could not be verified.')
    return result
