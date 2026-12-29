"""Read operating disclosures from a single explicitly requested SEC primary document.

Use the same-issuer, same-document comparative columns only. Never substitute
an axis member for a company total or carry an extension into another filing.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from hashlib import sha256
import re
from xml.etree.ElementTree import ParseError

from src.company_sec_online_preview import REVENUE_LABELS, _iso_date
from src.online_filing_context import _now
from src.sec_exact_filing import MAX_FILING_BYTES, _fetch_html, validated_filing_preview
from src.sec_inline_filing import (
    CATALOG, ISO, IX, X, _number, _qname, _taxonomy, _tree, extract_inline_filing,
)
from src.sec_online_quarter_evidence import _identity_inventory
from src.verified_workbench_evidence import _private_evidence_available, accession_counts
from src.workspace_authorization import selected_workspace_session
from src.workspace_evidence_policy import require_new_evidence_allowed

_DIMENSION = '{http://xbrl.org/2006/xbrldi}explicitMember'
_ID = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,127}')
_DURATION = {
    **{tag: 'Revenue' for tag in CATALOG['us-gaap']['revenue']},
    # Keep goods-only sales visible without treating them as a total revenue denominator.
    'SalesRevenueGoodsNet': REVENUE_LABELS['SalesRevenueGoodsNet'],
    'GrossProfit': 'Gross profit', 'OperatingIncomeLoss': 'Operating income',
    'NetIncomeLoss': 'Net income', 'CostOfRevenue': 'Cost of revenue',
    'CostOfGoodsAndServicesSold': 'Cost of goods and services',
    'InterestIncomeExpenseNet': 'Net interest income',
    'NetCashProvidedByUsedInOperatingActivities': 'Cash from operations',
    'ShareBasedCompensation': 'Share-based compensation',
    'PaymentsToAcquirePropertyPlantAndEquipment': 'PP&E spending',
}
_INSTANT = {'Assets': 'Assets', 'Liabilities': 'Liabilities', 'StockholdersEquity': 'Stockholders’ equity',
            'CashAndCashEquivalentsAtCarryingValue': 'Cash and equivalents', 'InventoryNet': 'Inventory, net'}
_SHARES = {'CommonStockSharesOutstanding': 'Common shares outstanding',
           'WeightedAverageNumberOfDilutedSharesOutstanding': 'Weighted average diluted shares'}
_COMPANY_EXTENSION = re.compile(
    r'(?:[A-Za-z]+Revenue[s]?|[A-Za-z]*NetInterestIncome|NetDeposits|'
    r'(?:Equity|Equities|Crypto|Cryptocurrency)NotionalTradingVolume|'
    r'AverageRevenuePerUser|AssetsUnderCustody|TotalPlatformAssets|PlatformAssets|(?:NumberOf)?FundedCustomers)'
)
_VEHICLE_COUNTS = {'VehicleDeliveries', 'TotalVehicleDeliveries', 'VehiclesDelivered', 'NumberOfVehiclesDelivered'}
_POINT_EXTENSIONS = {'AssetsUnderCustody', 'TotalPlatformAssets', 'PlatformAssets',
                     'NumberOfFundedCustomers', 'FundedCustomers'}
_Dimensions = tuple[tuple[str, str, str, str], ...]


@dataclass(frozen=True)
class Disclosure:
    label: str
    concept: tuple[str, str]
    dimensions: _Dimensions
    start: str | None
    end: str
    value: int | float
    unit: str
    fact_id: str
    statement: int | None
    row_label: str


@dataclass(frozen=True)
class OperatingDrivers:
    source: str
    observed_at: str
    payload_sha256: str
    rows: tuple[tuple[Disclosure, Disclosure | None], ...]
    conflicts: int
    conflicted_metrics: frozenset[tuple[_Dimensions, str, str]] = frozenset()
    conflicted_totals: frozenset[str] = frozenset()
    conflicted_prior_totals: frozenset[str] = frozenset()


def eligible_documents(inventory):
    """Apply the same document selection to a verified inventory before display and acquisition."""
    counts = accession_counts(inventory)
    return {kind: item for kind, form in [('quarterly', '10-Q'), ('annual', '10-K')]
            if (item := inventory['latest'].get(kind)) and item['form'] == form and not item['amendment']
            and counts[item['accession']] == 1
            and item['primary_document'].lower().endswith(('.htm', '.html', '.xhtml'))}


def eligible_filings(financial, *, ticker, cik, as_of=None):
    if not _private_evidence_available():
        return {}
    try:
        inventory = _identity_inventory(financial, ticker, cik, financial.get('filing_inventory'), as_of)
        return eligible_documents(inventory) if inventory else {}
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError):
        return {}


def _context(node, namespaces, cik):
    entity = node.find(f'{{{X}}}entity')
    period = node.find(f'{{{X}}}period')
    if entity is None or period is None or len(node) != 2:
        return None
    ident = entity.find(f'{{{X}}}identifier')
    if (ident is None or len(ident) or ident.get('scheme') != 'http://www.sec.gov/CIK'
            or not re.fullmatch(r'[0-9]{1,10}', ident.text or '') or ident.text.zfill(10) != cik):
        return None
    dimensions = []
    segment = entity.find(f'{{{X}}}segment')
    if segment is None and len(entity) != 1:
        return None
    if segment is not None:
        if len(entity) != 2 or not 1 <= len(segment) <= 4:
            return None
        for member in segment:
            axis = _qname(member.get('dimension'), namespaces)
            name = _qname(member.text, namespaces)
            if (member.tag != _DIMENSION or len(member)
                    or any(not uri or len(uri) > 256 or not _ID.fullmatch(key or '') for uri, key in (axis, name))
                    or any(axis == item[:2] for item in dimensions)):
                return None
            dimensions.append((*axis, *name))
    start, end = None, None
    if len(period) == 1:
        end = period.findtext(f'{{{X}}}instant')
    elif len(period) == 2:
        start = period.findtext(f'{{{X}}}startDate')
        end = period.findtext(f'{{{X}}}endDate')
        if not _iso_date(start):
            return None
    if not _iso_date(end) or (start and start >= end):
        return None
    return start, end, tuple(sorted(dimensions))


def readable_tag(tag):
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', tag.removesuffix('Member'))


def _metric(uri, concept, currency, instant):
    if not uri or not _ID.fullmatch(concept or ''):
        return None
    if _taxonomy(uri) == 'us-gaap':
        if concept == 'ConcentrationRiskPercentage1':
            return 'Concentration risk', (X, 'pure')
        if concept in _SHARES and instant == (concept == 'CommonStockSharesOutstanding'):
            return _SHARES[concept], (X, 'shares')
        label = (_INSTANT if instant else _DURATION).get(concept)
        if label:
            return label, (ISO, currency)
    elif (re.fullmatch(r'https?://[a-zA-Z0-9.-]+/[0-9]{8}', uri)
          and (_COMPANY_EXTENSION.fullmatch(concept) or concept in _VEHICLE_COUNTS)
          and instant == (concept in _POINT_EXTENSIONS)):
        count = concept in _VEHICLE_COUNTS or concept.endswith('FundedCustomers')
        unit = (X, 'pure') if count else (ISO, currency)
        return readable_tag(concept) + ' (issuer tag)', unit
    return None


def _prior(start, end, current):
    days = (date.fromisoformat(current['period_end']) - date.fromisoformat(end)).days
    if not 350 <= days <= 380:
        return False
    if not start:
        return True
    duration = (date.fromisoformat(end) - date.fromisoformat(start)).days
    if not (70 <= duration <= 105 if current['kind'] == 'quarterly' else 300 <= duration <= 430):
        return False
    starts = (date.fromisoformat(current['period_start']) - date.fromisoformat(start)).days
    return 350 <= starts <= 380 and abs(starts-days) <= 14


def _statement_rows(root):
    # A product name in a tag alone cannot establish subtotal composition.
    xhtml = '{http://www.w3.org/1999/xhtml}'
    labels = {'total automotive revenues', 'total automotive cost of revenues',
              'automotive regulatory credits'}
    rows = {}
    for index, table in enumerate(root.iter(xhtml+'table')):
        for section in [table, *table.findall(xhtml+'tbody')]:
            for row in section.findall(xhtml+'tr'):
                cells = row.findall(xhtml+'td')
                if len(cells) < 2:
                    continue
                label = ' '.join(''.join(cells[0].itertext()).casefold().split())
                if label not in labels:
                    continue
                for cell in cells[1:]:
                    for fact in cell.iter(f'{{{IX}}}nonFraction'):
                        rows[fact.get('id')] = (index, label)
    return rows


def _extract(raw, packet):
    root, namespaces = _tree(raw)
    current = next(p for p in packet['periods'] if p['kind'] == packet['period_kind'])
    statements = _statement_rows(root)
    contexts = {}
    for node in root.iter(f'{{{X}}}context'):
        if not _ID.fullmatch(node.get('id', '')):
            continue
        ref = _context(node, namespaces, packet['sec_cik'])
        if ref:
            start, end, dimensions = ref
            if ((end == current['period_end'] and start in (None, current['period_start']))
                    or _prior(start, end, current)):
                contexts[node.get('id')] = ref
    units = {node.get('id'): _qname(node[0].text, namespaces)
             for node in root.iter(f'{{{X}}}unit')
             if _ID.fullmatch(node.get('id', '')) and len(node) == 1 and node[0].tag == f'{{{X}}}measure'}
    current_facts, previous = {}, {}
    conflicts = set()
    for node in root.iter(f'{{{IX}}}nonFraction'):
        ref = contexts.get(node.get('contextRef'))
        if not ref:
            continue
        start, end, dimensions = ref
        qname = _qname(node.get('name'), namespaces)
        spec = _metric(*qname, packet['unit'], start is None)
        if not spec:
            continue
        label, required_unit = spec
        key = qname, dimensions
        latest = end == current['period_end']
        slot = current_facts if latest else previous
        numeric, _ = _number(node, namespaces)
        identifier = node.get('id', '')
        if (units.get(node.get('unitRef')) != required_unit or numeric is None or not _ID.fullmatch(identifier)):
            conflicts.add((key, latest))
            continue
        value, unit = numeric['value'], required_unit[1]
        if qname[1] == 'ConcentrationRiskPercentage1':
            # Concentration can be stated for either sales or receivables.
            # Retain its benchmark and observation basis, never infer revenue.
            if not 0 <= value <= 1 or not any(d[1] == 'ConcentrationRiskByBenchmarkAxis' for d in dimensions):
                conflicts.add((key, latest))
                continue
            value, unit = value * 100, '%'
        elif required_unit == (X, 'pure'):
            if value < 0 or value != int(value):
                conflicts.add((key, latest))
                continue
            unit = 'vehicles' if qname[1] in _VEHICLE_COUNTS else 'customers'
        elif qname[1].endswith('NotionalTradingVolume') and value < 0:
            conflicts.add((key, latest))
            continue
        item = Disclosure(label, qname, dimensions, start, end, value, unit, identifier,
                          *statements.get(identifier, (None, '')))
        if key in slot:
            old = slot[key]
            if (old.start, old.end, old.value) != (start, end, item.value):
                conflicts.add((key, latest))
            elif not old.row_label and item.row_label:
                slot[key] = item
        else:
            slot[key] = item
    rows = []
    for key, item in current_facts.items():
        if (key, True) in conflicts:
            continue
        prior = previous.get(key)
        if (key, False) in conflicts or (prior and (bool(prior.start) != bool(item.start) or prior.unit != item.unit)):
            prior = None
        # A custom tag can span a change in the populations, products or
        # businesses counted. A matching QName cannot establish that scope.
        if prior and _taxonomy(item.concept[0]) != 'us-gaap':
            item = replace(item, label=item.label + ' · prior scope unverified')
            prior = None
        rows.append((item, prior))
    # A conflicting current fact cannot be replaced by another tag or an inferred subtotal.
    blocked = frozenset((dimensions, uri, _DURATION.get(tag) or _SHARES[tag])
                        for ((uri, tag), dimensions), latest in conflicts
                        if latest and (tag in _DURATION or tag in _SHARES))
    totals = frozenset(tag for ((uri, tag), dims), latest in conflicts
                       if latest and not dims and _taxonomy(uri) == 'us-gaap')
    prior_totals = frozenset(tag for ((uri, tag), dims), latest in conflicts
                             if not latest and not dims and _taxonomy(uri) == 'us-gaap')
    return OperatingDrivers(packet['source_url'], packet['observed_at'], packet['payload_sha256'],
                            tuple(sorted(rows, key=lambda pair: (pair[0].dimensions, pair[0].concept))),
                            len(conflicts), blocked, totals, prior_totals)


def inspect_drivers(financial, *, ticker, cik, kind, user_agent, as_of=None, fetcher=None):
    """Fetch one verified primary document. No transport on missing/expired identity."""
    anchor = eligible_filings(financial, ticker=ticker, cik=cik, as_of=as_of).get(kind)
    if (not anchor or not isinstance(user_agent, str) or not user_agent.strip()
            or any(c in user_agent for c in '\r\n')):
        return None
    require_new_evidence_allowed(selected_workspace_session())
    try:
        url = anchor['source_url']
        raw, _, endpoint = (fetcher or _fetch_html)(url, user_agent)
        if endpoint != url or not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_FILING_BYTES:
            return None
        identity = financial['companyfacts_identity']
        selection = dict(anchor, status='selected', ticker=ticker, sec_cik=cik, period_kind=kind,
                         source_receipts=[
                             dict(source_url=identity['association_source_url'],
                                  observed_at=identity['association_observed_at'],
                                  payload_sha256=identity['association_payload_sha256']),
                             financial['filing_inventory']['source_receipt'],
                         ])
        receipt = dict(status='ready', source_url=url, observed_at=_now(as_of).isoformat(),
                       payload_sha256=sha256(raw).hexdigest())
        packet = validated_filing_preview(extract_inline_filing(raw, selection, receipt), ticker, kind)
        if not packet or packet['taxonomy'] != 'us-gaap':
            return None
        return _extract(raw, packet)
    except (AttributeError, KeyError, OSError, ParseError, RecursionError, RuntimeError, TypeError,
            ValueError, OverflowError, StopIteration):
        return None
