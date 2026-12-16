"""Read-only search and printable reports for the owner's issuer-scoped notes."""
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape

from src.company_research_notes import CompanyNotes, load_company_notes
from src.hosted_access_control import WorkspaceAction, WorkspaceResource
from src.online_company_identity import _mode_reason
from src.personal_research_list import personal_research_list_enabled
from src.workspace_authorization import require_workspace_access


@dataclass(frozen=True)
class Record:
    at: str
    kind: str
    detail: str
    reference: str


def _records(notes):
    for item in notes.journal:
        label = item.entry_type.replace("_", " ").capitalize()
        if item.evidence_direction:
            label += " · " + item.evidence_direction.replace("_", " ")
        fields = [item.summary]
        if item.confidence:
            fields.append("Confidence " + item.confidence)
        if item.review_due_date:
            fields.append("Review due " + item.review_due_date)
        yield Record(item.recorded_at, label, " · ".join(fields),
                     " · ".join(filter(None, [item.thesis_id, item.source, item.source_ref, item.source_published_at])))
    for item in notes.catalysts:
        yield Record(item.retrieved_at, f"Catalyst · {item.evidence_state.replace('_', ' ')}",
                     f"{item.title} · {item.effective_at} · {item.summary}", f"{item.source} · {item.source_ref}")
    for item in notes.outcomes:
        yield Record(item.reviewed_at, f"Outcome · {item.outcome_state.replace('_', ' ')}",
                     f"{item.summary} · {item.learning}", f"{item.source} · {item.source_ref}")


def enabled(profile):
    return personal_research_list_enabled(profile) and not _mode_reason("research")


def search_notes(profile, scopes, search, *, project_root=None):
    """Return one recent matching passage per issuer. Recheck the current profile on each request."""
    terms = search.casefold().split()
    if not enabled(profile) or not terms:
        return {}, False
    matches = {}
    gaps = False
    for scope in scopes:
        if scope.profile_key != profile:
            continue
        try:
            notes = load_company_notes(scope, project_root=project_root)
            def matching(item):
                text = " ".join((scope.ticker, scope.sec_cik, item.kind, item.detail, item.reference, item.at)).casefold()
                return all(word in text for word in terms)
            result = max((item for item in _records(notes) if matching(item)),
                         key=lambda item: datetime.fromisoformat(item.at.replace("Z", "+00:00")), default=None)
        except (OSError, ValueError, TypeError):
            gaps = True
            continue
        if result:
            matches[scope] = result
    return matches, gaps


def printable_notes(notes: CompanyNotes, *, profile):
    """Export only owner-entered text, with no scripts, links or remote resources."""
    scope = notes.scope
    if (not enabled(profile) or profile != scope.profile_key or not notes.record_count
            or any(item.profile_key != profile or item.ticker != scope.ticker
                   for item in (*notes.journal, *notes.catalysts, *notes.outcomes))):
        raise ValueError("Private issuer records are required")
    require_workspace_access(profile, WorkspaceAction.EXPORT, WorkspaceResource.RESEARCH_RECORD)
    body = []
    for record in sorted(_records(notes), key=lambda item: datetime.fromisoformat(item.at.replace("Z", "+00:00")),
                         reverse=True):
        body.append(f'<article><small>{escape(record.at)}</small><h2>{escape(record.kind)}</h2>'
                    f'<p>{escape(record.detail)}</p><small>{escape(record.reference)}</small></article>')
    title = escape(scope.ticker) + " · Research notebook"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>body{{max-width:48rem;margin:2rem auto;padding:1rem;color:#15332c;font:1rem/1.5 system-ui;
overflow-wrap:anywhere}}header{{border-top:5px solid #00695b}}article{{break-inside:avoid;
border-top:1px solid #c5d8d0;padding:1rem 0}}small{{color:#435b51}}h1{{font:2rem Georgia,serif}}
h2{{font-size:1rem;margin:.2rem 0}}p{{white-space:pre-wrap;margin:.4rem 0}}</style></head>
<body><header><h1>{title}</h1><small>CIK {escape(scope.sec_cik)} · Private · {len(body)} records ·
Prepared {datetime.now(timezone.utc).date()} UTC</small><p>Owner notes in reverse order of recording.
Judgments and references reflect what was entered at the time. Verify financial figures against the original sources.</p>
</header>{''.join(body)}</body></html>"""
