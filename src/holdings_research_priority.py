"""Private decisions about research time. A watchlist company always remains outside positions."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import fcntl
import re

from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import _source
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_events import _market_day
from src.holdings_fundamentals import quarter_sources
from src.holdings_hypothesis_store import _text
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_watchlist_fit import _comparison_changes, _spread_issue, latest_statement
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _list_directory, _read_list
from src.sec_research_review import _ticker

_FILE = "local.research-priorities.json"
_SCHEMA = "research-priorities-v1"
_BAD = "Cannot verify research priorities"
METRICS = ("Revenue growth", "Operating margin change", "Cash margin change", "Operating margin")


def _now():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class Basis:
    ticker: str
    sec_cik: str
    form: str
    start: str
    end: str
    prior_start: str
    prior_end: str
    accepted: str
    source: str
    prior_source: str
    definition: str
    values: tuple

    @property
    def key(self):
        return self.ticker, self.sec_cik

    @property
    def window(self):
        return self.form, self.start, self.end, self.prior_start, self.prior_end, self.definition

    def __post_init__(self):
        dates = tuple(map(_iso_date, (self.prior_start, self.prior_end, self.start, self.end)))
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik) or self.form not in ("10-K", "10-Q")
                or not all(dates) or not dates[0] < dates[1] < dates[2] < dates[3]
                or not _utc_timestamp(self.accepted) or not _text(self.definition)
                or len(self.values) != len(METRICS)
                or any(x is not None and (not isinstance(x, str) or not re.fullmatch(r"-?[0-9]{1,310}\.\d{2}", x))
                       for x in self.values)):
            raise ValueError(_BAD)
        for url in (self.source, self.prior_source):
            if not _source(url, self).startswith(("https://www.sec.gov/", "https://sec.gov/")):
                raise ValueError(_BAD)


def basis(key, statement):
    period, accepted = statement
    values = (*_comparison_changes(period), period.operating_margin_pct)
    return Basis(*key, *period.comparison_window, accepted.isoformat(), period.source_url, period.prior_source,
                 period.revenue_label, tuple(f"{x:.2f}" if x is not None else None for x in values))


def comparable(candidate, holding):
    if not candidate.statement or not holding.statement:
        return None, candidate.issue or holding.issue or "Check both filing histories."
    a, b = candidate.statement[0], holding.statement[0]
    if issue := _spread_issue(a, b):
        return None, issue
    return (a, b), ""


def gap(pair, metric):
    """Use exactly the precision shown in the review. Ties meet neither directional condition."""
    a, b = (p.values[METRICS.index(metric)] for p in pair)
    if a is not None and b is not None:
        with localcontext() as precision:
            precision.prec = 330
            return Decimal(a) - Decimal(b)


@dataclass(frozen=True)
class Priority:
    candidate: Basis
    holding: Basis
    focus: str
    why: str
    metric: str
    above: bool
    due: str
    lesson: str
    saved_at: str

    @property
    def pair(self):
        return self.candidate.key, self.holding.key

    def __post_init__(self):
        c, h = self.candidate, self.holding
        saved, due = _utc_timestamp(self.saved_at), _iso_date(self.due)
        if (not saved or not due or due < _market_day(saved) or c.window != h.window
                or any(_utc_timestamp(p.accepted) > saved for p in (c, h))
                or c.sec_cik == h.sec_cik or c.ticker.replace(".", "-") == h.ticker.replace(".", "-")
                or self.focus not in (c.ticker, h.ticker, "Undecided") or not _text(self.why)
                or self.metric not in METRICS or type(self.above) is not bool or gap((c, h), self.metric) is None
                or (self.lesson != "" and not _text(self.lesson))):
            raise ValueError(_BAD)


@dataclass(frozen=True)
class LinkedPriority(Priority):
    origin: str

    def __post_init__(self):
        super().__post_init__()
        if not isinstance(self.origin, str) or not re.fullmatch("[a-f0-9]{64}", self.origin):
            raise ValueError(_BAD)


def opposing_measures(pair, focus, metric):
    """Independent of the owner's first test direction. Higher is a measurement, not a verdict."""
    if focus not in (pair[0].ticker, pair[1].ticker) or pair[0].window != pair[1].window:
        return ()
    return tuple(m for m in METRICS if m != metric and (delta := gap(pair, m))
                 and (delta > 0) == (focus == pair[1].ticker))


def _validate_challenge(row):
    if (not _text(row.alternative) or row.alternative.casefold() == row.why.casefold()
            or row.counter_metric not in opposing_measures((row.candidate, row.holding), row.focus, row.metric)):
        raise ValueError(_BAD)


@dataclass(frozen=True)
class ChallengedPriority(Priority):
    alternative: str
    counter_metric: str

    def __post_init__(self):
        super().__post_init__()
        _validate_challenge(self)


@dataclass(frozen=True)
class ChallengedLinkedPriority(LinkedPriority):
    alternative: str
    counter_metric: str

    def __post_init__(self):
        super().__post_init__()
        _validate_challenge(self)


def _kind(fields):
    if "alternative" in fields:
        return ChallengedLinkedPriority if "origin" in fields else ChallengedPriority
    return LinkedPriority if "origin" in fields else Priority


def _schema(rows):
    if any(isinstance(r, (ChallengedPriority, ChallengedLinkedPriority)) for r in rows):
        return "research-priorities-v3"
    return "research-priorities-v2" if any(isinstance(r, LinkedPriority) for r in rows) else _SCHEMA


def _decode(**fields):
    for field in ("candidate", "holding"):
        data = fields.get(field)
        if not isinstance(data, dict) or not isinstance(data.get("values"), list):
            raise ValueError(_BAD)
        fields[field] = Basis(**dict(data, values=tuple(data["values"])))
    return _kind(fields)(**fields)


def _read(fd, now):
    return read_history(fd, _FILE, _schema, _decode, now)


def earlier_judgment(root, priority, now):
    from src.holdings_portfolio_tests import judgment_version

    if not positions_enabled("local") or not isinstance(priority, LinkedPriority):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_SH)
        plan, review, latest = judgment_version(fd, priority.origin, priority.holding.key, now)
        if _utc_timestamp(review.saved_at) > _utc_timestamp(priority.saved_at):
            raise ValueError(_BAD)
        return plan, review, latest


def load_priorities(root, now):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return (), None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read(fd, now)


def eligible(pair, profile, tracked):
    candidate, holding = pair
    return (profile.confirmed and not profile.unmatched and candidate in tracked and holding in tracked
            and holding in {p.identity for p in profile.positions}
            and all(p.sec_cik != candidate[1] and p.ticker.replace(".", "-") != candidate[0].replace(".", "-")
                    for p in profile.positions))


def due_priorities(root, profile, tracked, now, *, upcoming=None):
    rows, _ = load_priorities(root, now)
    current = {r.pair: r for r in rows if eligible(r.pair, profile, tracked)}
    today = _market_day(now).isoformat()
    if upcoming is not None:
        upcoming.extend(r for r in current.values() if r.due > today)
    return sorted((r.due, pair, r.saved_at) for pair, r in current.items() if r.due <= today)


def comparison_issue(previous, current):
    if not current:
        return "No comparable filing pair. The earlier question stays open."
    old = previous.candidate, previous.holding
    if tuple(x.key for x in current) != previous.pair or current[0].window != current[1].window:
        return "Different companies or filing dates. No result."
    if current == old:
        return "No new filing pair yet."
    if any(x.end == y.end for x, y in zip(current, old, strict=True)):
        return "The saved period changed. Recheck the sources before drawing a conclusion."
    if any(x.definition != y.definition or x.form != y.form or x.end <= y.end
           or _utc_timestamp(x.accepted) <= _utc_timestamp(previous.saved_at)
           for x, y in zip(current, old, strict=True)):
        return "Both companies need a later comparable filing accepted after your decision."
    return ""


def outcome(previous, current):
    if issue := comparison_issue(previous, current):
        return issue
    difference = gap(current, previous.metric)
    if difference is None:
        return "No comparable reading for the original measure."
    if not difference:
        return "Tied at display precision. Neither direction was met."
    return "Revisit condition met" if (difference > 0) == previous.above else "Revisit condition not met"


def counter_outcome(previous, current):
    if issue := comparison_issue(previous, current):
        return issue
    change = gap(current, previous.counter_metric)
    if change is None:
        return "The second measure is unavailable."
    if not change:
        return "The two companies are now tied at display precision."
    higher = current[0 if change > 0 else 1].ticker
    result = "now" if higher == previous.focus else "still"
    return f"{higher} is {result} higher by {abs(change):.2f} pp for the period ending {current[0].end}."


def _verify_origin(fd, row, profile, companies, holding, checks, now):
    from src.holdings_portfolio_tests import judgment_version, observe

    key = row.holding.key
    plan, review, latest = judgment_version(fd, row.origin, key, now)
    if not latest or not {p.identity for p in profile.positions}.issuperset(plan.identities):
        raise ValueError(_BAD)
    link = plan.links[plan.identities.index(key)]
    evidence = observe(plan, link, issuers=companies, checks=checks, coverage={key: "Checked"}, incomplete=set(),
                       snapshots=quarter_sources({key: holding.saves[0]}, {key: holding.saves}),
                       inventories={key: holding.inventory}, now=now)
    if not evidence or evidence.evidence != review.evidence or evidence.reading != review.reading:
        raise ValueError(_BAD)


def save_priority(root, profile_revision, revision, records, checks, cache, current, *, origin=None, **answers):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        now = _now()
        rows, actual = _read(fd, now)
        tracked = _read_list(fd, "local")
        companies = {(i.ticker, i.sec_cik): i for i in tracked}
        profile = _profile(fd, tracked)
        if origin is not None:
            answers["origin"] = origin
        row = _kind(answers)(*current, **answers, saved_at=now.isoformat())
        prior = next((r for r in reversed(rows) if r.pair == row.pair), None)
        if (profile.revision != profile_revision or not eligible(row.pair, profile, companies)
                or actual != revision or monitor_cache_revision(fd, "local") != cache
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now) or bool(prior) != bool(row.lesson)
                or (prior and row.candidate.end < prior.candidate.end)):
            raise ValueError(_BAD)
        for expected, record in zip(current, records, strict=True):
            name, cik = key = expected.key
            retained = tuple(list_research_contexts(profile_key="local", ticker=name, sec_cik=cik,
                                                   limit=MAX_SNAPSHOTS_PER_SCOPE, project_root=root))
            if (not retained or retained != record.saves or not record.inventory
                    or now - _utc_timestamp(record.inventory["observed_at"]) > FILING_MAX_AGE):
                raise ValueError(_BAD)
            statement, _ = latest_statement(companies[key], retained[0], record.inventory, checks[key], "Checked",
                                            now, history=retained)
            if not statement or statement != record.statement or basis(key, statement) != expected:
                raise ValueError(_BAD)
        if isinstance(row, LinkedPriority):
            _verify_origin(fd, row, profile, companies, records[1], checks, now)
        updated = (*rows, row)
        publish_history(fd, _FILE, _schema(updated), updated)
        if _read(fd, now)[0] != updated:
            raise ValueError(_BAD)
        return row
