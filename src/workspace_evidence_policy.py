"""Exact retained-context grants for the version-two workspace registry."""
from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time


@dataclass(frozen=True)
class RetainedEvidenceGrant:
    snapshot_id: str
    ticker: str
    sec_cik: str
    review_ref: str
    expires_at: float


def parse_retained_evidence_policy(policy):
    """Validate operator declarations without granting or inferring source rights."""
    if (not isinstance(policy, dict) or set(policy) != {'mode', 'grants'}
            or policy['mode'] != 'retained_only' or not isinstance(policy['grants'], list)
            or len(policy['grants']) > 100):
        raise ValueError('Invalid retained evidence policy')
    grants, identities = [], set()
    for row in policy['grants']:
        if (not isinstance(row, dict) or set(row) != {
                'snapshot_id', 'ticker', 'sec_cik', 'review_ref', 'expires_at', 'approved_uses'}
                or not isinstance(row['snapshot_id'], str)
                or re.fullmatch('[0-9a-f]{64}', row['snapshot_id']) is None
                or not isinstance(row['ticker'], str)
                or re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,19}', row['ticker']) is None
                or not isinstance(row['sec_cik'], str)
                or re.fullmatch('[0-9]{10}', row['sec_cik']) is None or int(row['sec_cik']) == 0
                or not isinstance(row['review_ref'], str) or not 1 <= len(row['review_ref']) <= 200
                or row['review_ref'].strip() != row['review_ref'] or not row['review_ref'].isprintable()
                or not isinstance(row['expires_at'], str) or not 1 <= len(row['expires_at']) <= 40
                or not isinstance(row['approved_uses'], list)
                or not all(isinstance(value, str) for value in row['approved_uses'])
                or sorted(row['approved_uses']) != ['display', 'replay', 'retain']):
            raise ValueError('Invalid retained evidence grant')
        expiry = datetime.fromisoformat(row['expires_at'].replace('Z', '+00:00'))
        if expiry.utcoffset() != timezone.utc.utcoffset(expiry):
            raise ValueError('UTC evidence expiry required')
        if row['snapshot_id'] in identities:
            raise ValueError('Duplicate retained evidence grant')
        identities.add(row['snapshot_id'])
        grants.append(RetainedEvidenceGrant(row['snapshot_id'], row['ticker'], row['sec_cik'],
            row['review_ref'], expiry.timestamp()))
    return tuple(grants)


def approved_snapshot_ids(session, *, ticker, sec_cik):
    return tuple(grant.snapshot_id for grant in session.retained_evidence
        if grant.ticker == ticker and grant.sec_cik == sec_cik and grant.expires_at > time.time())


def require_snapshot_grant(session, *, snapshot_id, ticker, sec_cik):
    if session is None or session.retained_evidence is None:
        return
    from src.workspace_authorization import deny_workspace_access

    grant = next((grant for grant in session.retained_evidence
        if (grant.snapshot_id, grant.ticker, grant.sec_cik) == (snapshot_id, ticker, sec_cik)), None)
    if grant is None:
        deny_workspace_access('evidence_scope_unapproved', session=session)
    if grant.expires_at <= time.time():
        deny_workspace_access('evidence_retention_expired', session=session)


def require_new_evidence_allowed(session):
    if session is not None and session.retained_evidence is not None:
        from src.hosted_access_control import WorkspaceAction
        from src.workspace_authorization import deny_workspace_access

        deny_workspace_access('evidence_acquisition_held', session=session, action=WorkspaceAction.APPEND)
