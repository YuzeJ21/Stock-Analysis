"""Owner-defined cross-company tests fixed before quarter end, with independent lessons."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
from itertools import combinations
import re

from src import holdings_hypothesis_store as hypotheses
from src.company_research_notes import valid_notes_cik
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_events import _market_day
from src.holdings_explanation_ranges import Predictions, definition
from src.holdings_fundamentals import quarter_sources
from src.holdings_post_earnings import _checked_inventory
from src.holdings_private_history import publish_history, read_history
from src.holdings_profile import _profile, positions_enabled
from src.holdings_thesis_filings import FiledTest, _SALES, linked_filed_test
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import MAX_TRACKED_ISSUERS, _json, _list_directory, _read_list
from src.sec_research_review import _ticker

_FILE = "local.portfolio-tests.json"
_SCHEMA = "portfolio-tests-v1"
_BAD = "Cannot verify the private portfolio test"
CONDITIONS = tuple(f"{metric} {verb} {window}." for metric in ("Revenue", "Operating margin", "Net income")
                   for verb in ("rises", "falls") for window in ("YoY", "QoQ"))


def matches_prediction(plan, identity, basis):
    return (not isinstance(plan, RangeInvestigation)
            or plan.predictions[plan.identities.index(identity)].basis == basis)


def _now():
    return datetime.now(timezone.utc)


def reference(row):
    return sha256(_json(asdict(row))).hexdigest()


@dataclass(frozen=True)
class Link:
    ticker: str
    sec_cik: str
    role: str
    test: str
    start: str
    end: str

    @property
    def identity(self):
        return self.ticker, self.sec_cik

    def __post_init__(self):
        start, end = _iso_date(self.start), _iso_date(self.end)
        if (not _ticker(self.ticker) or not valid_notes_cik(self.sec_cik) or not hypotheses._text(self.role)
                or self.test not in CONDITIONS or not start or not end or not 70 <= (end-start).days <= 105):
            raise ValueError(_BAD)


@dataclass(frozen=True)
class Plan:
    minimum_links = 2
    event: str
    question: str
    links: tuple[Link, ...]
    review_by: str
    source: str
    saved_at: str

    def __post_init__(self):
        stamp, due = _utc_timestamp(self.saved_at), _iso_date(self.review_by)
        if (not stamp or not due or not hypotheses._text(self.event) or not hypotheses._text(self.question)
                or not isinstance(self.source, str) or (self.source and not re.fullmatch("[0-9a-f]{64}", self.source))
                or type(self.links) is not tuple or not self.minimum_links <= len(self.links) <= MAX_TRACKED_ISSUERS
                or any(type(link) is not Link or not stamp.date() < _iso_date(link.end) < due for link in self.links)
                or len({link.sec_cik for link in self.links}) != len(self.links)
                or len({link.ticker.replace(".", "-") for link in self.links}) != len(self.links)):
            raise ValueError(_BAD)

    @property
    def identities(self):
        return tuple(link.identity for link in self.links)


@dataclass(frozen=True)
class Investigation(Plan):
    """An owner explanation tested prospectively, with an optional comparison holding."""
    minimum_links = 1
    opening: tuple[str, ...]

    def __post_init__(self):
        super().__post_init__()
        if (not self.source or len(self.links) > 2 or type(self.opening) is not tuple
                or not len(self.links) <= len(self.opening) <= 8
                or any(not isinstance(s, str) or not 1 <= len(s) <= 1024 or not s.isprintable() for s in self.opening)
                or len({(link.start, link.end) for link in self.links}) != 1):
            raise ValueError(_BAD)


@dataclass(frozen=True)
class RangeInvestigation(Investigation):
    predictions: tuple[Predictions, ...]

    def __post_init__(self):
        super().__post_init__()
        if (type(self.predictions) is not tuple or len(self.predictions) != len(self.links)
                or any(type(p) is not Predictions for p in self.predictions)):
            raise ValueError(_BAD)
        for pair, link in zip(self.predictions, self.links, strict=True):
            pair.validate(link)


@dataclass(frozen=True)
class RangeRetest(RangeInvestigation):
    """Keep the two explanations and measures fixed. Re-enter ranges for a later quarter."""
    evidence: tuple[str, str]

    def __post_init__(self):
        super().__post_init__()
        if (len(self.links) != 2 or len(self.opening) != 2 or type(self.evidence) is not tuple
                or len(self.evidence) != 2
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v) for v in self.evidence)):
            raise ValueError(_BAD)

    def check_parent(self, parent):
        if (not isinstance(parent, RangeInvestigation) or self.source != reference(parent)
                or (parent.identities, parent.event, parent.question) != (self.identities, self.event, self.question)):
            raise ValueError(_BAD)
        for old, new, original, prediction in zip(parent.links, self.links, parent.predictions, self.predictions,
                                                  strict=True):
            if (old.role != new.role or old.test != new.test or old.end >= new.start
                    or original.basis != prediction.basis):
                raise ValueError(_BAD)


@dataclass(frozen=True)
class FollowUp(Plan):
    """A new owner hypothesis prompted by two earlier, independently verified filing tests."""
    alternative: str
    evidence: tuple[str, str]
    readings: tuple[str, str]

    def __post_init__(self):
        super().__post_init__()
        if (not self.source or len(self.links) != 2 or not hypotheses._text(self.alternative)
                or self.event.casefold() == self.alternative.casefold()
                or type(self.evidence) is not tuple or type(self.readings) is not tuple
                or len(self.evidence) != 2 or len(self.readings) != 2
                or any(not isinstance(v, str) or not re.fullmatch("[a-f0-9]{64}", v) for v in self.evidence)
                or any(not isinstance(v, str) or not 1 <= len(v) <= 1024 or not v.isprintable() for v in self.readings)):
            raise ValueError(_BAD)


def _schema(rows):
    if any(isinstance(r, RangeRetest) for r in rows):
        return "portfolio-tests-v6"
    if any(isinstance(r, FollowUp) for r in rows):
        return "portfolio-tests-v5"
    if any(isinstance(r, RangeInvestigation) for r in rows):
        return "portfolio-tests-v4"
    if any(isinstance(r, Judgment) for r in rows):
        return "portfolio-tests-v3"
    return "portfolio-tests-v2" if any(isinstance(r, Investigation) for r in rows) else _SCHEMA


@dataclass(frozen=True)
class Lesson:
    plan: str
    ticker: str
    sec_cik: str
    evidence: str
    reading: str
    note: str
    saved_at: str

    @property
    def identity(self):
        return self.ticker, self.sec_cik


JUDGMENTS = ("Keep my explanation", "Revise my explanation", "Still uncertain")


@dataclass(frozen=True)
class Judgment(Lesson):
    position: str
    reason: str
    revised: str
    forecasts: tuple[str, ...]
    valuation: tuple[str, ...]
    follow_up: tuple[str, ...]

    def __post_init__(self):
        if (self.position not in JUDGMENTS or not hypotheses._text(self.reason)
                or (not hypotheses._text(self.revised) if self.position == JUDGMENTS[1] else self.revised != "")
                or type(self.follow_up) is not tuple or len(self.follow_up) not in (0, 4)
                or any(type(lines) is not tuple or len(lines) > 16 or any(
                    not isinstance(line, str) or not 1 <= len(line) <= 1024 or not line.isprintable() for line in lines)
                       for lines in (self.forecasts, self.valuation))):
            raise ValueError(_BAD)

    def next_plan(self, parent):
        if not self.follow_up:
            return
        start, end, challenge, due = self.follow_up
        link = Link(*self.identity, "Company under review", challenge, start, end)
        return Investigation(self.revised or parent.event, parent.question, (link,), due, reference(self),
                             self.saved_at, (self.reading, self.position, self.reason, self.note))


def _record(**values):
    if "links" not in values:
        if "position" in values:
            for name in ("forecasts", "valuation", "follow_up"):
                if not isinstance(values.get(name), list):
                    raise ValueError(_BAD)
                values[name] = tuple(values[name])
            return Judgment(**values)
        return Lesson(**values)
    if not isinstance(values["links"], list):
        raise ValueError(_BAD)
    values["links"] = tuple(Link(**link) for link in values["links"])
    if "readings" in values:
        for name in ("evidence", "readings"):
            if not isinstance(values.get(name), list):
                raise ValueError(_BAD)
            values[name] = tuple(values[name])
        return FollowUp(**values)
    if "opening" in values:
        if not isinstance(values["opening"], list):
            raise ValueError(_BAD)
        values["opening"] = tuple(values["opening"])
        if "predictions" in values:
            if not isinstance(values["predictions"], list):
                raise ValueError(_BAD)
            values["predictions"] = tuple(Predictions(**p) for p in values["predictions"])
            if "evidence" in values:
                if not isinstance(values["evidence"], list):
                    raise ValueError(_BAD)
                values["evidence"] = tuple(values["evidence"])
                return RangeRetest(**values)
            return RangeInvestigation(**values)
        return Investigation(**values)
    return Plan(**values)


def _index(rows):
    plans, latest, seen = {}, {}, set()
    for row in rows:
        if isinstance(row, Plan):
            if isinstance(row, RangeRetest):
                row.check_parent(plans.get(row.source))
            if isinstance(row, FollowUp):
                parent = plans.get(row.source)
                if not parent or isinstance(parent, Investigation):
                    raise ValueError(_BAD)
                by_key = {link.identity: link for link in parent.links}
                for link in row.links:
                    earlier = by_key.get(link.identity)
                    if not earlier or earlier.role != link.role or earlier.end >= link.start:
                        raise ValueError(_BAD)
            signature = row.event, row.question, row.links
            if signature in seen:
                raise ValueError(_BAD)
            seen.add(signature)
            plans[reference(row)] = row
            continue
        plan = plans.get(row.plan) if isinstance(row.plan, str) else None
        if (not plan or row.identity not in plan.identities or not hypotheses._text(row.note)
                or not isinstance(row.reading, str) or not 1 <= len(row.reading) <= 1024 or not row.reading.isprintable()
                or not isinstance(row.evidence, str) or not re.fullmatch("[0-9a-f]{64}", row.evidence)
                or _utc_timestamp(row.saved_at).date().isoformat() <= plan.links[plan.identities.index(row.identity)].end):
            raise ValueError(_BAD)
        key = row.plan, row.identity
        if key in latest and latest[key].evidence == row.evidence:
            raise ValueError(_BAD)
        if isinstance(row, Judgment):
            if not isinstance(plan, Investigation):
                raise ValueError(_BAD)
            next_plan = row.next_plan(plan)
            if next_plan:
                signature = next_plan.event, next_plan.question, next_plan.links
                if signature in seen:
                    raise ValueError(_BAD)
                seen.add(signature)
                plans[reference(next_plan)] = next_plan
        latest[key] = row
    return plans, latest


def verify_history(fd, now, origins):
    """Check all restored plans and priority links, including former holdings, without exposing a view."""
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    rows, _ = read_history(fd, _FILE, _schema, _record, now)
    _index(rows)
    saved = {(reference(row), row.identity): _utc_timestamp(row.saved_at)
             for row in rows if isinstance(row, Judgment)}
    for ref, identity, recorded in origins:
        earlier = saved.get((ref, identity))
        if not earlier or earlier > _utc_timestamp(recorded):
            raise ValueError(_BAD)


def judgment_version(fd, ref, identity, now):
    """Resolve the exact private entry, including a superseded one. Caller holds the directory lock."""
    rows, _ = read_history(fd, _FILE, _schema, _record, now)
    plans, latest = _index(rows)
    for row in reversed(rows):
        if isinstance(row, Judgment) and row.identity == identity and reference(row) == ref:
            return plans[row.plan], row, row == latest[row.plan, identity]
    raise ValueError(_BAD)


def load_tests(root, profile, now):
    if not positions_enabled("local") or not profile.confirmed or profile.unmatched:
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            return {}, {}, None
        fcntl.flock(fd, fcntl.LOCK_SH)
        return read_tests(fd, profile, now)


def read_tests(fd, profile, now):
    """Read active tests while the caller holds the private directory lock."""
    if not positions_enabled("local") or not profile.confirmed or profile.unmatched:
        raise ValueError(_BAD)
    rows, revision = read_history(fd, _FILE, _schema, _record, now)
    plans, latest = _index(rows)
    held = {p.identity for p in profile.positions}
    active = {k: p for k, p in plans.items() if held.issuperset(p.identities)}
    return active, {k: v for k, v in latest.items() if k[0] in active}, revision


def _append(root, profile_revision, revision, build):
    if not positions_enabled("local"):
        raise ValueError(_BAD)
    with _list_directory(root) as fd:
        if fd is None:
            raise ValueError(_BAD)
        fcntl.flock(fd, fcntl.LOCK_EX)
        now = _now()
        profile = _profile(fd, _read_list(fd, "local"))
        rows, current = read_history(fd, _FILE, _schema, _record, now)
        if (not profile.confirmed or profile.unmatched or profile.revision != profile_revision or current != revision
                or (rows and _utc_timestamp(rows[-1].saved_at) >= now)):
            raise ValueError(_BAD)
        plan, entry = build(fd, now)
        if not {p.identity for p in profile.positions}.issuperset(plan.identities):
            raise ValueError(_BAD)
        updated = (*rows, entry)
        if _index(updated)[0].get(reference(plan)) != plan:
            raise ValueError(_BAD)
        publish_history(fd, _FILE, _schema(updated), updated)
        if read_history(fd, _FILE, _schema, _record, now)[0] != updated:
            raise ValueError(_BAD)
        return entry


def save_plan(root, profile_revision, revision, event, question, links, due, source=None, *, pair=None):
    def build(fd, now):
        if pair:
            pair.verify(fd, now, links)
        if source:
            rows, _ = hypotheses._read(fd)
            latest = next((r for r in reversed(rows) if r.group == source.group), None)
            if (latest != source or _utc_timestamp(source.saved_at) >= now or source.event != event
                    or [(x.identity, x.role) for x in source.links] != [(x.identity, x.role) for x in links]):
                raise ValueError(_BAD)
        plan = Plan(event, question, links, due, reference(source) if source else "", now.isoformat())
        return plan, plan

    return _append(root, profile_revision, revision, build)


def save_investigation(root, profile_revision, revision, event, alternative, links, due, original, context, cache,
                       *, predictions=()):
    from src.holdings_business_review import _company
    from src.holdings_investigation import matched, opening

    def build(fd, now):
        if monitor_cache_revision(fd, "local") != cache:
            raise ValueError(_BAD)
        companies = []
        for link in links:
            key = link.identity
            issuer = context["issuers"].get(key)
            inventory = context["inventories"].get(key)
            if (not issuer or not inventory or key in context["incomplete"]
                    or now - _utc_timestamp(inventory["observed_at"]) > FILING_MAX_AGE):
                raise ValueError(_BAD)
            saves = list_research_contexts(profile_key="local", ticker=link.ticker, sec_cik=link.sec_cik,
                                           project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
            if not saves or _utc_timestamp(saves[0]["saved_at"]) > now:
                raise ValueError(_BAD)
            source = quarter_sources({key: saves[0]}, {key: saves})[key]
            companies.append(_company(issuer, source, inventory, context["checks"].get(key, {}),
                                      context["coverage"].get(key), (), (), now))
        rows = matched(companies)
        if len(rows) < 2 or opening(rows) != original:
            raise ValueError(_BAD)
        inputs = (event, alternative, links, due, original[0], now.isoformat(), original[1])
        if predictions:
            plan = RangeInvestigation(*inputs, predictions)
            for item, link, pair in zip(rows[-1], links, predictions, strict=True):
                if pair.basis != definition(item, link):
                    raise ValueError(_BAD)
        else:
            plan = Investigation(*inputs)
        return plan, plan

    return _append(root, profile_revision, revision, build)


@dataclass(frozen=True)
class Observation:
    test: FiledTest
    evidence: str
    reading: str


def observe(plan, link, *, issuers, snapshots, inventories, checks, coverage, incomplete, now):
    """Never substitute the latest filing for the exact quarter the owner named."""
    key = link.identity
    issuer = issuers.get(key)
    if not issuer or key in incomplete or key not in snapshots or now.date().isoformat() <= link.end:
        return
    checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage.get(key), now)
    if not checked or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
        return
    test = linked_filed_test(issuer, plan, snapshots[key], checked, now, interval=(link.start, link.end))
    if not test:
        return
    anchor = original_period_filing(checked, link.end)
    prior = original_period_filing(checked, test.sources[0][0])
    if not anchor or not prior or _utc_timestamp(prior["accepted_at"]) != _utc_timestamp(test.prior_accepted_at):
        return
    # A routine recheck changes packet timestamps. Only a change to this pair reopens its lesson.
    scope = (reference(plan), key, anchor["accession"], anchor["accepted_at"], prior["accession"],
             test.prior_accepted_at, test.sources, test.starts, test.revenue_basis,
             test.before.as_integer_ratio(), test.after.as_integer_ratio())
    if isinstance(plan, Investigation):
        # The owner also sees the quarter's actuals beside the explanation.
        from src.holdings_expectations import _direct_quarter
        report, _ = _direct_quarter(issuer, snapshots[key], checked, now, link.end)
        if not report:
            return
        scope += (tuple((k, n.as_integer_ratio()) for k, n in sorted(report.figures.items())),
                  sorted(report.conflicts))
    reading = f"{test.intervals} · {test.result} · SEC acceptance {test.prior_accepted_at} → {anchor['accepted_at']}"
    if isinstance(plan, RangeInvestigation):
        pair = plan.predictions[plan.identities.index(key)]
        _, verdict = pair.assess(link, test)
        reading += f" · Range fit · {verdict}"
    return Observation(test, sha256(_json(scope)).hexdigest(), reading)


@dataclass(frozen=True)
class Split:
    ref: str
    due: str
    pairs: tuple

    @property
    def names(self):
        return ", ".join(sorted({key[0] for pair in self.pairs for key, _ in pair}))

    def route(self, sheet):
        return {"hp-section": "Business review", "hp-portfolio-focus": (sheet, self.ref, None, self)}


def contrasts(plan, readings):
    checked = [(link, readings[link.ticker][0]) for link in plan.links if readings[link.ticker][0]]
    return [(a, b) for a, b in combinations(checked, 2) if mixed_results(a[1].test, b[1].test)]


def signature(pair):
    return tuple((link.identity, result.evidence) for link, result in pair)


def open_split(plan, readings, plans):
    """One question per event. A revised result can reopen an otherwise completed pair."""
    if isinstance(plan, Investigation):
        return
    ref = reference(plan)
    followed = {tuple(zip(p.identities, p.evidence, strict=True)) for p in plans.values()
                if isinstance(p, FollowUp) and p.source == ref}
    pending = []
    for pair in contrasts(plan, readings):
        version = signature(pair)
        if version in followed:
            continue
        if all(lesson and observation.evidence == lesson.evidence
               for observation, lesson in (readings[link.ticker] for link, _ in pair)):
            continue
        pending.append(version)
    if pending:
        return Split(ref, plan.review_by, tuple(pending))


def due_tests(root, profile, context, *, details=None, splits=None, upcoming=None, ranges=None, partial=None,
              locks=None, signals=None):
    plans, latest, _ = load_tests(root, profile, context["now"])
    today = _market_day(context["now"]).isoformat()
    pending = []
    groups = []
    sales = {(r.ticker, r.sec_cik, r.start, r.end) for r in locks or () if r.basis in _SALES}
    eligible = sales.copy()
    eligible.update((r.ticker, r.sec_cik, r.start, r.end) for r in locks or () if r.basis == "NetIncomeLoss")
    for ref, plan in plans.items():
        readings = {}

        def read(link):
            if link.ticker not in readings:
                readings[link.ticker] = observe(plan, link, **context), latest.get((ref, link.identity))
            return readings[link.ticker][0]

        if signals is not None and eligible:
            linked = [link for link in plan.links if link.end < context["now"].date().isoformat()
                      and (*link.identity, link.start, link.end) in eligible]
            if len(linked) >= 2:
                from src.holdings_filed_warnings import signal
                for link in linked:
                    read(link)
                if item := signal(plan, readings, locks):
                    signals.append(item)
        if plan.review_by > today:
            if (partial is not None and isinstance(plan, RangeInvestigation) and len(plan.links) == 2
                    and plan.links[0].end < context["now"].date().isoformat()):
                from src.holdings_staggered_results import awaiting
                observed = tuple(read(link) for link in plan.links)
                if cue := awaiting(plan, observed, context):
                    partial.append(cue)
            elif (partial is not None and sales and len(plan.links) == 2
                  and not isinstance(plan, RangeInvestigation)
                  and all(link.test.startswith("Revenue ") and link.end < context["now"].date().isoformat()
                          and (*link.identity, link.start, link.end) in sales for link in plan.links)):
                from src.holdings_sales_readthrough import cue as sales_cue
                for link in plan.links:
                    read(link)
                if item := sales_cue(plan, readings, locks, context):
                    partial.append(item)
            if (ranges is not None and isinstance(plan, RangeInvestigation)
                    and plan.links[0].end > context["now"].date().isoformat()):
                ranges[ref] = plan
            if upcoming is not None and sum(link.end > context["now"].date().isoformat()
                                            for link in plan.links) >= 2:
                upcoming[ref] = plan
            continue
        for link in plan.links:
            previous = latest.get((ref, link.identity))
            if previous or details is not None or splits is not None:
                current = read(link)
                if previous and current and current.evidence == previous.evidence:
                    continue
                if details is not None:
                    details[ref, link.identity] = (link.end, current.evidence if current else None)
            pending.append((plan.review_by, ref, link.identity))
        if splits is not None and (group := open_split(plan, readings, plans)):
            groups.append(group)
    if splits is not None:
        splits.extend(sorted(groups, key=lambda x: x.due))
    return sorted(pending)


def _verified_context(root, plan, link, observation, context, now):
    key = link.identity
    saves = list_research_contexts(profile_key="local", ticker=link.ticker, sec_cik=link.sec_cik,
                                   project_root=root, limit=MAX_SNAPSHOTS_PER_SCOPE)
    if not saves or link not in plan.links:
        raise ValueError(_BAD)
    current = dict(context, now=now, snapshots=quarter_sources({key: saves[0]}, {key: saves}))
    if not observation or observation != observe(plan, link, **current):
        raise ValueError(_BAD)
    return current


def matched_tests(a, b):
    def window(t):
        return t.subject, t.window, t.revenue_basis, t.starts, tuple(day for day, _ in t.sources)
    return window(a) == window(b)


def mixed_results(a, b):
    return matched_tests(a, b) and {a.direction, b.direction} == {"Same direction", "Opposite direction"}


def save_retest(root, profile, revision, parent, results, links, predictions, due, context, cache):
    def build(fd, now):
        if (monitor_cache_revision(fd, "local") != cache or len(results) != 2
                or not isinstance(parent, RangeInvestigation) or len(parent.links) != 2):
            raise ValueError(_BAD)
        for link, result, original in zip(parent.links, results, parent.predictions, strict=True):
            _verified_context(root, parent, link, result, context, now)
            if original.assess(link, result.test)[1].startswith("Unknown"):
                raise ValueError(_BAD)
        opening = tuple(f"{link.ticker} · {r.reading}" for link, r in zip(parent.links, results, strict=True))
        plan = RangeRetest(parent.event, parent.question, links, due, reference(parent), now.isoformat(),
                           opening, predictions, tuple(r.evidence for r in results))
        plan.check_parent(parent)
        return plan, plan

    return _append(root, profile.revision, revision, build)


def save_follow_up(root, profile, revision, proposal, question, links, due, context, cache):
    def build(fd, now):
        if (monitor_cache_revision(fd, "local") != cache or not mixed_results(*(r.test for r in proposal.results))
                or not {p.identity for p in profile.positions}.issuperset(proposal.parent.identities)):
            raise ValueError(_BAD)
        for old, result, new in zip(proposal.links, proposal.results, links, strict=True):
            if old.identity != new.identity:
                raise ValueError(_BAD)
            _verified_context(root, proposal.parent, old, result, context, now)
        plan = FollowUp(proposal.event, question, links, due, reference(proposal.parent), now.isoformat(),
                        proposal.alternative, tuple(r.evidence for r in proposal.results),
                        tuple(r.reading for r in proposal.results))
        return plan, plan

    return _append(root, profile.revision, revision, build)


def save_lesson(root, profile_revision, revision, plan, link, observation, note, context, cache, *, review=None):
    def build(fd, now):
        key = link.identity
        if monitor_cache_revision(fd, "local") != cache:
            raise ValueError(_BAD)
        current = _verified_context(root, plan, link, observation, context, now)
        if review is not None:
            from src.holdings_investigation_review import packet
            if not isinstance(plan, Investigation) or packet(link, current, review.include_prices, fd=fd) != review.packet:
                raise ValueError(_BAD)
            if review.follow_up:
                from src.holdings_challenge_switch import from_context
                if from_context(current, link, *review.follow_up[:3]) != review.comparison:
                    raise ValueError(_BAD)
            return plan, Judgment(reference(plan), *key, observation.evidence, observation.reading, note,
                                  now.isoformat(), review.position, review.reason, review.revised,
                                  review.packet.forecasts, review.packet.valuation, review.follow_up)
        return plan, Lesson(reference(plan), *key, observation.evidence, observation.reading, note, now.isoformat())

    return _append(root, profile_revision, revision, build)
