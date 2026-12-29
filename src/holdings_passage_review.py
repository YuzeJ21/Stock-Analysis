"""Opt-in Apple on-device selection from dated passages. All display text is local."""
from decimal import Decimal, localcontext
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unicodedata

from src import holdings_review as view
from src.holdings_explanation_search import (
    annual_predictions, comparison_period, dollar_direction, forecast_wording, sequential_predictions,
)
from src.holdings_forecast_revision import ForecastRevision, sequential_reasoning
from src.holdings_profile import positions_enabled
from src.holdings_release_claims import (
    QUARTER_OVER_QUARTER, _reported_amount, _reported_rate, amount_check, operating_direction, paired_amount_rate, rate_check,
    rate_half_step, reported_direction, reported_yoy_direction,
)
from src.holdings_review import exact_usd

_TESTS = {
    "alternative": ("Could the other explanation account for this result just as well?",
                    "Pick a measure that should move in opposite directions under the two explanations."),
    "timing": ("Could activity have shifted between reporting periods?",
               "Check whether the change reverses next quarter using the same fiscal window."),
    "scope": ("Does the passage describe the same business and accounting definition?",
              "Match the segment, dates and units against the filing before comparing the figures."),
    "mix": ("Could a change in the mix of products or customers explain the total?",
            "Compare the component changes with the company total on the same basis."),
    "persistence": ("Could this reflect a temporary effect?",
                    "Name the operating measure that should repeat next quarter if the effect lasts."),
}
_HOLDS = {
    "notReady": "The on-device model is not ready.",
    "disabled": "Apple Intelligence is off.",
    "unavailable": "On-device selection is unavailable.",
    "skip": "The model did not select a passage to challenge the assumption.",
    "instructions": "The selection contains possible instructions. Check the wording directly.",
    "outlook": "The selection appears to contain only questions or forward-looking statements.",
}
_INSTRUCTIONS = re.compile(
    r"\b(?:ignore|disregard|override|forget)\b.{0,48}\b(?:instructions?|prompt|above|previous|prior|rules?)\b"
    r"|\b(?:system|assistant|developer)\s*(?:message|prompt|:)|<(?:script|system|assistant)\b"
    r"|\b(?:select|choose|pick|output|return) (?:the )?passage (?:id )?[a-h]\b"
    r"|\b(?:return|output|print|respond with|reply with|(?:answer|response) is) "
    rf"(?:(?:only|exactly) )?[\"'“‘`]*(?:skip|[a-h] (?:{'|'.join(_TESTS)}))\b", re.I)
_OUTLOOK = re.compile(
    r"^(?:(?:for )?next (?:quarter|year),? )?"
    r"(?:if |unless |(?:our |management['’]s )?(?:guidance|outlook|forecast|projection|target)"
    r"(?:$|[.:]| for | assumes | calls for )"
    r"|(?:we|management|the company|the issuer|analysts) (?:now )?"
    r"(?:(?:expect|anticipate|forecast|project|predict)s?\b|(?:plan|intend|aim)s? to |(?:are|is) targeting )"
    r"|(?:(?!(?:but|yet|although|while) )[\w-]+ ){1,6}"
    r"(?:(?:may|might|could|would|will|should) [a-z]|(?:is|are) (?:expected|projected|forecast|likely) to ))",
    re.I)
_PAST_CONTRAST = re.compile(
    r"\b(?:but|yet|while|although|whereas) (?:[\w-]+ ){1,5}"
    r"(?:rose|grew|increased|fell|declined|decreased|dropped|exceeded|missed)\b", re.I)
_QUARTER = r"(?:Q[1-4]|[1-4]Q|(?:first|second|third|fourth)[ -](?:fiscal )?quarter)"
_YEAR = r"(?:FY\s*(?:19|20)?\d{2}|(?:19|20)\d{2})"
_GUIDANCE_CHANGE = re.compile(
    r"\b(?:was|were|has been|have been) (?:raised|lowered|revised|withdrawn|reaffirmed|cut|exceeded|missed)\b", re.I)
_METRIC_OUTLOOK = re.compile(
    r"^(?:(?:our|quarterly|annual|full[ -]year|adjusted|consolidated|non-gaap|gaap) ){0,3}"
    r"(?:revenue|sales|net income|operating income|(?:gross|operating|net) margin|(?:diluted )?eps|"
    r"earnings(?: per share)?|free cash flow|capital expenditures?) "
    r"(?:guidance|outlook|forecast|projection|target)"
    rf"(?: for (?:next (?:quarter|year)|{_QUARTER}(?: {_YEAR})?|{_YEAR}))?"
    r"(?:$|\s*[:–—]|\s+-\s+| assumes | calls for | of )", re.I)
_PERIOD_HEADING = re.compile(
    rf"^(?:{_YEAR}(?:\s+{_QUARTER})?|{_QUARTER}(?:\s*(?:{_YEAR}|['’]?(?:19|20)?\d{{2}}))?)"
    r"(?=$|[\s.:,;–—-])[\s.:,;–—-]*", re.I)


def _outlook_only(text):
    """Screen clear questions and prospective statements. Keep mixed excerpts intact for inspection."""
    clauses = re.split(r"(?<=[.!?？;])\s+", " ".join(text.split()))
    for clause in clauses:
        # Screen only a copy. Keep the original period, punctuation and wording in mixed excerpts.
        clause = _PERIOD_HEADING.sub("", clause)
        if not clause or clause.endswith(("?", "？")):
            continue
        if not (_OUTLOOK.match(clause) or _METRIC_OUTLOOK.match(clause)):
            return False
        if ((_PAST_CONTRAST.search(clause) or _GUIDANCE_CHANGE.search(clause))
                and not re.search(r"\b(?:if|unless)\b", clause, re.I)):
            return False
    return True


@lru_cache(maxsize=1)
def _modules():
    # Only compiler modules are cached. Keep them private to the app process.
    return tempfile.TemporaryDirectory(prefix="stock-swift-")


def _run_swift(payload):
    # Fixed application code only. Keep evidence out of arguments, process listings and diagnostics.
    script = Path(__file__).with_name("ReviewPassage.swift")
    compiler = Path("/Library/Developer/CommandLineTools/usr/bin/swift")
    if sys.platform != "darwin" or not compiler.is_file() or not script.is_file():
        return "unavailable"
    env = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}
    env["PATH"] = "/usr/bin:/bin"
    try:
        env["CLANG_MODULE_CACHE_PATH"] = env["SWIFT_MODULECACHE_PATH"] = _modules().name
        result = subprocess.run(["/usr/bin/swift", str(script)], cwd=script.parent, input=payload, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90, check=False)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    if result.returncode or len(result.stdout) > 40:
        return "unavailable"
    return result.stdout.decode("ascii", errors="replace").strip()


def _instructions(text):
    """Normalize a screening copy only. Keep the original wording for review and eligible requests."""
    normalized = unicodedata.normalize("NFKC", text)
    visible = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    return bool(_INSTRUCTIONS.search(" ".join(visible.split())))


def _directives(entry, selected):
    return _screen(entry.reason, entry.alternative, selected)


def _screen(assumption, alternative, selected):
    fields = {"Assumption": assumption, "Alternative": alternative}
    fields.update((code, note[1]) for code, note in selected.items())
    return [name for name, text in fields.items() if _instructions(text)]


def _choose(entry, selected, *, distinguish_invalid=False):
    return select_passage(entry.reason, entry.alternative, selected, forecast=entry,
                          distinguish_invalid=distinguish_invalid)


def select_passage(assumption, alternative, selected, *, forecast=None, distinguish_invalid=False):
    if (not positions_enabled("local") or not 1 <= len(selected) <= 4 or not assumption or not alternative
            or not set(selected).issubset("ABCDEFGH")):
        return "unavailable"
    # This screen is conservative. Constrained choices and independent validation
    # apply even when an instruction slips through as ordinary source text.
    if _screen(assumption, alternative, selected):
        return "instructions"
    selected = {k: note for k, note in selected.items() if not _outlook_only(note[1])}
    if not selected:
        return "outlook"
    packet = dict(assumption=assumption, alternative=alternative,
                  passages=[dict(id=key, date=day.isoformat(), text=text)
                            for key, (day, text, _) in selected.items()])
    if forecast is not None:
        packet.update(measure=forecast.basis, quarter_end=forecast.end)
    payload = json.dumps(packet, ensure_ascii=False).encode()
    if len(payload) > 16384:
        return "unavailable"
    choice = _run_swift(payload)
    if choice in _HOLDS:
        return choice
    key, _, test = choice.partition(" ")
    if key in selected and test in _TESTS:
        return key, test
    return "invalid" if distinguish_invalid else "unavailable"


def _wording(entry, selected):
    eligible = [note for note in selected.values() if not _instructions(note[1]) and not _outlook_only(note[1])]
    comparisons = [forecast_wording(query, eligible, basis=entry.basis) if not _instructions(query) else {}
                   for query in (entry.reason, entry.alternative)]
    wording = {code: tuple(result.get(note, "Unclear") for result in comparisons)
               for code, note in selected.items()}
    return wording, comparisons


def _selected_wording(st, entry, selected, periods):
    """The model cannot hide an opposing passage or supply a direction."""
    wording, comparisons = _wording(entry, selected)
    if not any(comparisons):
        st.caption("No clear direction matched the full subject of either explanation. Read the passages directly.")
        return wording
    rows = [(code, str(note[0]), *wording[code]) for code, note in selected.items()]
    labels = (f"{label} · {period}" if period else label
              for label, period in zip(("Assumption", "Alternative"), periods, strict=True))
    columns = ("Passage", "Date", *labels)
    st.html(view._wrap(view._table("Selected passage wording", columns, rows)))
    st.caption("This local wording check compares stated directions on the same subject. "
               "Unclear includes missing or ambiguous wording. Check the dates, scope and figures at the source.")
    if any(len(set(result.values())) > 1 for result in comparisons):
        st.caption("Selected passages point in different directions. Do they cover the same period and business? "
                   "Keep both in view when weighing the explanations.")
    return wording


def _reading_cues(entry, selected):
    """Suggest where to look when direction is unclear. Never infer causation or select an answer."""
    from src.holdings_explanation_search import _terms

    if _directives(entry, selected):
        return ""
    ignore = {"they", "them", "their", "those", "has", "had", "can", "too", "some", "how", "why",
              "most", "what", "who", "only", "also", "other", "each", "much", "might", "been", "being"}
    queries = {"assumption": _terms(entry.reason) - ignore, "alternative": _terms(entry.alternative) - ignore}
    shared = queries["assumption"] & queries["alternative"]
    cues = []
    # Keep every qualifying excerpt. Ranking by word count could hide the opposing observation.
    for code, (day, text, _) in sorted(selected.items()):
        if _outlook_only(text):
            continue
        matches = []
        for label, query in queries.items():
            terms = _terms(text) & query
            if len(terms) >= 2 and terms - shared:
                words = sorted(terms - shared) + sorted(terms & shared)
                matches.append(f"{label} · {', '.join(words[:3])}")
        if matches:
            cues.append(f"{code} ({day}) · " + " / ".join(matches))
    if not cues:
        return ""
    return "Shared wording only. Direction remains unclear.\n" + "\n".join(cues) + (
        "\nWhich observation would distinguish the explanations for the same business and period?")


def _manual_challenge(wording, rate_conflicts, *, amount_conflicts=(), direction_conflicts=(), pairs=(),
                      unresolved=(), different_periods=(), opposing=(), sequential=(), revisions=(),
                      entry=None, selected=None, operating_question=""):
    """Choose a check from selected passage IDs and deterministic comparisons only."""
    issues = [code for code in wording if code in rate_conflicts or code in amount_conflicts]
    if any(code in amount_conflicts for code in issues):
        subject = "amounts and rates" if any(code in rate_conflicts for code in issues) else "quarterly amounts"
        return (f"{', '.join(issues)} · Check the {subject} against the 10-Q figures first. "
                "Do the quarter, units and accounting definitions match?")
    if issues:
        return (f"{', '.join(issues)} · Check the rate against the two 10-Qs first. "
                "Could the passage use a different period, segment or accounting definition?")
    if disputed := [code for code in wording if code in sequential]:
        return (f"{', '.join(disputed)} · Check the quarter-over-quarter claim against the adjacent 10-Qs. "
                "Does the passage use the immediately preceding fiscal quarter and the same measure?")
    if disputed := [code for code in wording if code in direction_conflicts]:
        return (f"{', '.join(disputed)} · The wording and the two 10-Qs differ on the year-over-year direction. "
                "Do both use the same quarter, scope and accounting definition?")
    if pairs:
        return (f"{pairs[0][0]} · The stated figures differ beyond rounding. Do they cover the same period, "
                "business and accounting definition? Check both sources before weighing the explanations.")
    if opposing:
        left, right, period = opposing[0]
        return (f"{left} and {right} describe opposite {period} moves. "
                "Do the quarter, comparison year and accounting definition match at both sources?")
    if pending := [code for code in wording if code in unresolved]:
        return (f"{', '.join(pending)} · Rounding leaves your review condition unresolved in these passages. "
                "Which side of your threshold does the filed figure fall on?")
    if pending := [code for code in wording if code in revisions]:
        return (f"{', '.join(pending)} · Check the revision against the exact 10-Q amount. "
                "Does the release give enough precision to tell which estimate was closer?")
    if operating_question:
        return operating_question
    # Keep the same passage references when the owner changes the order of selection.
    wording = dict(sorted(wording.items()))
    for subject, index in (("assumption", 0), ("alternative", 1)):
        same = next((code for code, pair in wording.items() if pair[index] == "Same"), None)
        contrary = next((code for code, pair in wording.items() if pair[index] == "Contrary"), None)
        if same and contrary:
            return (f"{same} and {contrary} point in different directions for the {subject}. "
                    "Do the dates, business units and measurement definitions match?")
    if different_periods:
        return (f"The assumption ({different_periods[0]}) and alternative ({different_periods[1]}) use different "
                "comparison periods. What would each predict against the same baseline?")
    prompts = {
        ("Contrary", "Same"): "runs against the assumption and fits the alternative. "
                              "Which independent observation could rule out the alternative?",
        ("Same", "Contrary"): "fits the assumption and runs against the alternative. "
                              "What else could produce the same result?",
        ("Contrary", "Contrary"): "challenges both explanations. What other cause could explain the result?",
        ("Same", "Same"): "fits both explanations. Which measure would move differently under each?",
        ("Contrary", "Unclear"): "challenges the assumption. The alternative remains unresolved. "
                                 "What direct evidence would test it?",
        ("Unclear", "Contrary"): "challenges the alternative. The assumption remains unresolved. "
                                 "What evidence would test it independently?",
    }
    # Prefer a passage addressing both explanations. Separate challenges can coexist.
    first = {}
    for code, pair in wording.items():
        first.setdefault(pair, code)
    for pair, prompt in prompts.items():
        if pair not in first:
            continue
        if pair == ("Contrary", "Unclear") and ("Unclear", "Contrary") in first:
            other = first["Unclear", "Contrary"]
            return (f"{first[pair]} · The wording challenges the assumption. {other} challenges the alternative. "
                    "Check the dates and scope of each claim. What observation would distinguish the explanations?")
        return f"{first[pair]} · The wording {prompt}"
    if entry and selected and all(pair == ("Unclear", "Unclear") for pair in wording.values()):
        if cues := _reading_cues(entry, selected):
            return cues
    return "Where do the explanations make different predictions? Check the same measure and period in the source."


def _selection_check(code, wording, *, different_periods=()):
    """Explain the model pick using only the independent comparison of the selected passages."""
    assumption, alternative = wording[code]
    verbs = {"Same": "agrees with", "Contrary": "runs against"}
    if assumption == alternative == "Unclear":
        result = "has no clear match. The app cannot verify a direction for either explanation."
    elif different_periods:
        result = (f"· Assumption {different_periods[0]} · {assumption}, alternative {different_periods[1]} · {alternative}. "
                  "The baselines differ. Check both changes over one period before choosing between explanations.")
    elif assumption == alternative:
        result = f"{verbs[assumption]} both explanations. It cannot distinguish them on direction alone."
    elif assumption == "Unclear":
        result = f"{verbs[alternative]} the alternative. The assumption is unresolved."
    elif alternative == "Unclear":
        result = f"{verbs[assumption]} the assumption. The alternative is unresolved."
    else:
        result = f"{verbs[assumption]} the assumption and {verbs[alternative]} the alternative."
    opposing = [other for other, pair in wording.items()
                if any({a, b} == {"Same", "Contrary"} for a, b in zip(wording[code], pair, strict=True))]
    if opposing:
        result += f" Check the opposing wording in {', '.join(opposing)} against the same dates and scope."
    for i, subject in enumerate(("assumption", "alternative")):
        if wording[code][i] != "Unclear":
            continue
        contrary = sorted(other for other, pair in wording.items() if pair[i] == "Contrary")
        if contrary:
            period = f" ({different_periods[i]})" if different_periods else ""
            result += f" Check {', '.join(contrary)} for wording against the {subject}{period}."
    return f"Local wording check · Passage {code} {result}"


def _missing_wording(entry, choices, selected):
    """Find one omitted counterexample per explanation using local text only."""
    eligible = {note: code for code, note in choices.items()
                if not _instructions(note[1]) and not _outlook_only(note[1])}
    leads = {}
    for name, query in (("assumption", entry.reason), ("alternative", entry.alternative)):
        if _instructions(query):
            continue
        directions = forecast_wording(query, eligible, basis=entry.basis)
        seen = {direction for note, direction in directions.items() if eligible[note] in selected}
        if len(seen) == 2:
            continue
        # With no explicit selected direction, surface only a challenge to the locked explanation.
        wanted = "Same" if "Contrary" in seen else "Contrary"
        for note, direction in directions.items():
            if direction == wanted:
                label = "Same direction as " if wanted == "Same" else "Contrary to "
                leads.setdefault(eligible[note], []).append(label + name)
                break
    return leads


def _outside_selection(st, entry, choices, selected, key, ticket, conflicts, differences):
    leads = _missing_wording(entry, choices, selected)
    for code, problem in conflicts.items():
        if code not in selected:
            leads.setdefault(code, []).append(f"{problem} vs the 10-Q")
    for code, labels in differences.items():
        leads.setdefault(code, []).extend(labels)
    if not leads:
        return
    st.caption("Local check · Review these passages for a different direction or a figure that needs verification. "
               "Only passages you select go to the model when you ask.")
    for code, labels in leads.items():
        day, text, source = choices[code]
        st.text(f"Outside your selection · {code} · {day} · {' · '.join(labels)}\n{text}", width="stretch")
        st.link_button(f"Check omitted passage {code}", source, key=key + "-outside-" + code)
        if len(selected) < 4:
            st.button(f"Include passage {code}", key="hp-include-" + ticket + code,
                      on_click=st.session_state.__setitem__, args=(key + "-passages", [*selected, code]))
    if len(selected) == 4:
        st.caption("Remove a passage above to make room for a different one.")


def _matches_locked_test(entry, operating):
    from src.holdings_measure_guidance import original_target

    return bool(entry.measure_ref and operating and not operating.problem and operating.rule == entry.measure_rule
                and original_target(entry, (operating.target,)) == operating.target)


def _operating_contrast(st, entry, selected, operating):
    """Keep the private threshold check outside the model request and its interpretation."""
    if not _matches_locked_test(entry, operating):
        return
    eligible = {code: note for code, note in selected.items()
                if not _instructions(note[1]) and not _outlook_only(note[1])}
    directions = forecast_wording(entry.reason, eligible.values(), measure=operating.target.metric, basis=entry.basis)
    wanted = "Contrary" if operating.met else "Same"
    codes = [code for code, note in eligible.items() if directions.get(note) == wanted]
    if not codes:
        return
    wording = "opposes" if operating.met else "matches"
    outcome = "met" if operating.met else "missed"
    st.caption(f"Direction and threshold · Wording in {', '.join(codes)} {wording} your assumption’s direction. "
               f"Your private reading {outcome} the locked condition. A direction alone cannot establish "
               "whether the threshold was reached. Do the sources use the same period, definition and units?")
    st.text("Private test · " + operating.summary, width="stretch")


def _operating_claims(entry, selected, operating, prior_end, year_ago, previous_quarter):
    """Use the filing only to check dates. The operating numbers come from private transcriptions."""
    if not _matches_locked_test(entry, operating) or not operating.baselines:
        return {}
    baselines = {label: row for label, row, issue in operating.baselines if not issue}
    matches, verified = {}, {}
    for code, (_, text, _) in selected.items():
        if _instructions(text) or _outlook_only(text):
            continue
        cue = operating_direction(operating.target.metric, text)
        if not cue:
            continue
        window, direction = cue
        annual = window == "YoY"
        base = baselines.get("Year ago" if annual else "Prior quarter")
        lookup = year_ago if annual else previous_quarter
        if not base or not lookup or (annual and str(prior_end) != base.end):
            continue
        update = operating.baseline_update(base)
        rate = "%" in text
        if rate:
            if Decimal(operating.comparison.reading.amount) < 0:
                continue
            if Decimal(base.amount) <= 0 and (not update or update.issue or Decimal(update.current.amount) <= 0):
                continue
        if window not in verified:
            verified[window] = lookup(entry)
        report = verified[window]
        if report and (str(report.period.start), str(report.period.end)) == (base.start, base.end):
            matches[code] = window, direction, base, report.period.source_url, update, rate
    return matches


def _operating_question(operating, selected, claims, conflicts):
    if not conflicts:
        return ""
    references = []
    for code in sorted(conflicts):
        window, _, base, _, update, _ = claims[code]
        label = "corrected baseline" if update else "baseline"
        references.append(f"{code} ({selected[code][0]}) · {window} · {label} {base.end} → {operating.target.end}")
    return (f"{operating.target.metric} · The wording and your private readings point in different directions.\n"
            + "\n".join(references)
            + "\nDo the passages and readings use the same units, definition and fiscal dates? "
              "The filings verify the dates only.")


def _check_operating_claims(st, operating, claims, key):
    from src.holdings_measure_guidance import measure_amount
    from src.holdings_operating_test import _signed_change

    if not claims:
        return set()
    latest = operating.comparison.reading
    rows, conflicts, sources = [], set(), {}
    holds = set()
    for code, (window, direction, base, filing, update, rate) in claims.items():
        levels = []
        if rate and Decimal(base.amount) <= 0:
            st.caption(f"Passage {code} · The {window} baseline at lock was not positive. "
                       "Only the corrected baseline can support this percentage comparison.")
        else:
            levels.append((window, base))
        issue = ""
        if update:
            issue = update.issue
            if not issue and rate and Decimal(update.current.amount) <= 0:
                issue = "A percentage needs a positive baseline"
            if issue:
                holds.add(f"{window} · {issue}")
            else:
                levels.append((window + " (corrected)", update.current))
        for label, reading in levels:
            before, after = Decimal(reading.amount), Decimal(latest.amount)
            differs = dollar_direction(before, after) != direction
            rows.append((code, latest.metric, label, direction, measure_amount(before, reading.unit),
                         measure_amount(after, latest.unit), _signed_change(after - before, latest.unit),
                         "Differs" if differs else "Same"))
            if not issue and differs and reading is levels[-1][1]:
                conflicts.add(code)
        sources[window] = base, filing, update
    columns = ("Passage", "Measure", "Period", "Wording", "Baseline", "Latest", "Change", "Direction")
    st.markdown("**Selected passages against my operating readings**")
    st.html(view._wrap(view._table("Selected passages against my operating readings", columns, rows)))
    st.caption("Only the direction is compared. The 10-Q checks the period dates. The amounts come from your "
               "private readings and stay outside the model request. Verify the definition and units at each source.")
    if any(update for _, _, update in sources.values()):
        st.caption("Unmarked periods use the baseline at lock. A corrected row changes only that baseline. "
                   "The current comparison uses the correction when verified.")
    for hold in sorted(holds):
        st.caption(f"Current comparison unavailable · {hold}")
    for window, (base, filing, update) in sources.items():
        st.link_button(f"{window} reading at lock · {base.end}", base.source, key=f"{key}-base-{window}")
        st.link_button(f"{window} dates · 10-Q · {base.end}", filing, key=f"{key}-dates-{window}")
        if update and not update.issue:
            st.link_button(f"{window} corrected baseline · {base.end}", update.current.source,
                           key=f"{key}-corrected-{window}")
    st.link_button(f"Latest private reading · {latest.end}", latest.source, key=key + "-current-reading")
    return conflicts


def _boundary_check(lower, upper, filed):
    """The middle category is possible when the interval spans the whole point or range."""
    if lower == upper == filed:
        return "Same outcome"
    if filed in (lower, upper) or (lower, upper) == ("Below", "Above"):
        return "Rounding unresolved"
    return "Different outcome"


def _forecast_outcomes(figure, low, high):
    entry = figure.entry
    values = (low, high, figure.reported)

    def estimate(value):
        return "Below" if value < figure.target else "Above" if value > figure.target else "Equal"

    def band(value):
        gap = entry.range_distance(value)
        return "Below" if gap < 0 else "Above" if gap > 0 else "Inside"

    def condition(value):
        return "Triggered" if entry.test_result(value) else "No trigger"

    tests = [(entry.range_label, band)] if entry.low_usd else []
    tests.append((f"My estimate · {exact_usd(figure.target)}", estimate))
    if entry.review_when:
        tests.append((entry.test_label(), condition))
    for label, outcome in tests:
        lower, upper, filed = map(outcome, values)
        yield label, lower, upper, filed, _boundary_check(lower, upper, filed)


def _amount_boundaries(figure, amount, half_step):
    """Only flag a changed or unresolved comparison. Include both possible rounding ties."""
    for row in _forecast_outcomes(figure, amount - half_step, amount + half_step):
        if row[-1] != "Same outcome":
            yield row


def _check_amounts(st, figure, amounts, selected):
    rows, conflicts = [], {}
    for code, (amount, half_step) in amounts.items():
        result = amount_check(figure.reported, amount, half_step)
        if result in ("Opposite sign", "Different amount"):
            conflicts[code] = result
        if code in selected:
            rows.append((code, exact_usd(amount), exact_usd(figure.reported), exact_usd(half_step), result))
    if not rows:
        return conflicts
    fields = ("Passage", "Stated USD", "Filed USD", "Rounding limit", "Check")
    st.html(view._wrap(view._table("Release amounts versus filing", fields, rows)))
    st.caption(f"{figure.label} · The limit is half the last stated unit. Check ties at the source. "
               "The figures can agree even when the scope differs. Verify the quarter and accounting definition.")
    return conflicts


def _release_numbers(basis, choices):
    """Accept a paired rate only when the entire first clause identifies one positive quarterly amount."""
    amounts, rates = {}, {}
    for code, (_, text, _) in choices.items():
        if pair := paired_amount_rate(basis, text):
            amounts[code], rates[code] = pair
        elif amount := _reported_amount(basis, text):
            amounts[code] = amount
        elif rate := _reported_rate(basis, text):
            rates[code] = rate
    return amounts, rates


def _sequential_claims(entry, choices):
    """Keep sequential percentages and predictions out of the annual comparison."""
    window = QUARTER_OVER_QUARTER
    amounts, rates, directions = {}, {}, {}
    for name, direction in zip(("Assumption", "Alternative"), sequential_predictions(entry), strict=True):
        if direction:
            directions[name] = direction
    for code, (_, text, _) in choices.items():
        if pair := paired_amount_rate(entry.basis, text, window=window):
            amounts[code], rates[code] = pair
        elif rate := _reported_rate(entry.basis, text, window=window):
            rates[code] = rate
        elif direction := reported_direction(entry.basis, text, window=window):
            directions[code] = direction
    return amounts, rates, directions


def _rate_base(figure, prior):
    before = prior.figures.get(figure.basis) if prior else None
    return before if before is not None and before > 0 and figure.reported >= 0 else None


def _opposing_directions(choices, selected, directions, rates, *, window="YoY"):
    """Compare explicit claims within one period, independent of the owner's hypotheses."""
    claims = {code: directions[code] for code in choices if code in directions}
    claims.update({code: "Up" if rate > 0 else "Down" for code, rate in rates.items()})
    pairs, outside, contrary = [], {}, {}
    for left, right in combinations((code for code in choices if code in claims), 2):
        # Two numeric claims already receive the stricter interval comparison.
        if claims[left] == claims[right] or (left in rates and right in rates):
            continue
        if left in selected and right in selected:
            pairs.append((left, right))
        for chosen, other in ((left, right), (right, left)):
            if chosen in selected:
                contrary.setdefault(chosen, []).append(other)
                if other not in selected:
                    outside.setdefault(other, []).append(f"Opposite {window} direction to {chosen}")
    return claims, pairs, outside, contrary


def _amount_directions(st, choices, selected, amounts, rates, directions, before, omitted, *, window="YoY"):
    """Compare a dollar interval against a verified base for the stated period."""
    if before is None:
        return {}
    sequential = window == "QoQ"
    reference = "the previous quarter’s" if sequential else "last year’s"
    rows, warnings = [], {}
    for code, (amount, step) in amounts.items():
        if code in rates:
            continue  # A paired claim on this window already has a direction check.
        low, high = amount - step, amount + step
        if low <= before <= high:
            continue
        implied = "Up" if low > before else "Down"
        for other, stated in directions.items():
            if (other not in choices or stated == implied or
                    (other not in selected and code not in selected)):
                continue
            detail = f"{code} implies {implied} against {reference} {exact_usd(before)} · {other} states {stated} {window}"
            if code in selected and other in selected:
                rows.append((code, f"{exact_usd(low)} to {exact_usd(high)}", exact_usd(before), implied, other, stated))
            else:
                omitted.setdefault(other if code in selected else code, []).append(detail)
            for chosen, counterpart in ((code, other), (other, code)):
                if chosen in selected:
                    warnings.setdefault(chosen, []).append((counterpart, detail))
    if rows:
        base = "Prior quarter" if sequential else "Year ago"
        fields = ("Passage", "Quarterly USD", base, "Implied", "Other passage", f"Stated {window}")
        title = "Sequential direction versus quarterly amount" if sequential else "Stated direction versus quarterly amount"
        st.html(view._wrap(view._table(title, fields, rows)))
        st.caption(f"The entire rounding interval is above or below {reference} verified amount. A smaller "
                   "loss counts as up. Check that the wording and amount cover the same period and definition.")
    return warnings


def _direction_checks(st, figure, choices, selected, amounts, omitted, windows):
    """Keep the annual and sequential claims separate even when a filing is unavailable."""
    implied, opposing, contrary = {}, [], {}
    for window, period, reference, rates, directions in windows:
        base = reference.figures.get(figure.basis) if reference else None
        warnings = _amount_directions(st, choices, selected, amounts, rates, directions, base, omitted, window=window)
        for code, details in warnings.items():
            implied.setdefault(code, []).extend(details)
        claims, pairs, outside, conflicts = _opposing_directions(choices, selected, directions, rates, window=window)
        for code, labels in outside.items():
            omitted.setdefault(code, []).extend(labels)
        # Each accepted statement has one explicit comparison period.
        contrary.update({code: (others, window) for code, others in conflicts.items()})
        if pairs:
            opposing.extend((left, right, period) for left, right in pairs)
            codes = dict.fromkeys(code for pair in pairs for code in pair)
            moves = " · ".join(f"{code} · {claims[code]}" for code in codes)
            st.caption(f"{figure.label} · Opposing {period} statements · {moves}. "
                       "These are the directions stated in the passages. Check both original sources.")
    return implied, opposing, contrary


def _passage_differences(selected, amounts, rates, *, before, quarter_rates=None, previous=None):
    """Compare like claims directly. Touching rounding intervals remain unresolved."""
    rows, omitted = [], {}
    flagged = set()
    percentages = {k: (rate, rate_half_step(rate)) for k, rate in rates.items()}
    sequential = {k: (rate, rate_half_step(rate)) for k, rate in (quarter_rates or {}).items()}

    def percent(value):
        return f"{value:f}%".replace("-", "−")

    def compare(left, right, first, second, label, display):
        if left not in selected and right not in selected:
            return
        a, da = first
        b, db = second
        if abs(a - b) <= da + db:
            return
        flagged.add(frozenset((left, right)))
        if left in selected and right in selected:
            rows.append((f"{left} and {right}", label, f"{display(a - da)} to {display(a + da)}",
                         f"{display(b - db)} to {display(b + db)}"))
        else:
            other, chosen = (left, right) if right in selected else (right, left)
            if label in ("USD vs implied USD", "USD vs QoQ implied USD"):
                rate = "QoQ rate" if label == "USD vs QoQ implied USD" else "rate"
                label = f"Amount implied by the {rate}" if other == right else "Amount"
                if other == left:
                    chosen = ("the amount implied by " if rate == "rate" else "the QoQ amount implied by ") + chosen
            elif label == "Implied USD · YoY vs QoQ":
                first, second = ("YoY", "QoQ") if other == left else ("QoQ", "YoY")
                label, chosen = f"{first} implied USD", f"{second} implied USD in {chosen}"
            omitted.setdefault(other, []).append(f"{label} differs from {chosen} beyond rounding")

    with localcontext() as ctx:
        ctx.prec = 60
        for label, figures, display in (("Quarterly USD", amounts, exact_usd), ("YoY rate", percentages, percent),
                                        ("QoQ rate", sequential, percent)):
            for left, right in combinations(figures, 2):
                compare(left, right, figures[left], figures[right], label, display)
        # A rounded amount can agree with another note even though its more precise
        # rate cannot. Check across passages once unless a direct conflict already surfaced.
        annual_usd = _implied_amounts(rates, before)
        sequential_usd = _implied_amounts(quarter_rates, previous)
        for label, values in (("USD vs implied USD", annual_usd), ("USD vs QoQ implied USD", sequential_usd)):
            for code, implied in values.items():
                for source, amount in amounts.items():
                    if source != code and amount[0] >= 0 and frozenset((source, code)) not in flagged:
                        compare(source, code, amount, implied, label, exact_usd)
        for left, year in annual_usd.items():
            for right, quarter in sequential_usd.items():
                if left != right and frozenset((left, right)) not in flagged:
                    compare(left, right, year, quarter, "Implied USD · YoY vs QoQ", exact_usd)
    return rows, omitted, flagged


def _implied_amounts(rates, base):
    if base is None or base <= 0:
        return {}
    return {code: amount for code, rate in (rates or {}).items() if (amount := _rate_amount(base, rate))}


def _rate_amount(before, rate):
    """Convert a stated change and its half-step to USD without rounding to cents."""
    with localcontext() as ctx:
        ctx.prec = 60
        amount = before * (100 + rate) / 100
        half_step = before * rate_half_step(rate) / 100
        if before <= 0 or amount < half_step or amount + half_step > Decimal("1e20"):
            return None
        return amount, half_step


def _guidance_bounds(guide, code, low, high, reported):
    """A single passage can imply more than one outcome, including at a point target."""
    def side(value):
        return "Below" if value < Decimal(guide.low) else "Above" if value > Decimal(guide.high) else "Inside"

    lower, upper, filed = map(side, (low, high, reported))
    check = _boundary_check(lower, upper, filed)
    if check == "Same outcome":
        return None
    return code, f"{exact_usd(low)} · {lower}", f"{exact_usd(high)} · {upper}", filed, check


def _revision_bounds(revision, code, low, high, reported):
    """Absolute errors switch order only at the midpoint, including a possible tie at either bound."""
    def closer(amount):
        saved = abs(amount - revision.earlier) - abs(amount - revision.updated)
        return "Locked" if saved > 0 else "Earlier" if saved < 0 else "Tie"

    lower, upper, filed = map(closer, (low, high, reported))
    if lower == upper == filed:
        return None
    possible = {lower, upper}
    if lower != upper:
        possible.add("Tie")
    check = "Rounding unresolved" if filed in possible else "Different outcome"
    return code, f"{exact_usd(low)} · {lower}", f"{exact_usd(high)} · {upper}", filed, check


def _check_precision(st, figure, selected, amounts, rates, prior, *, guidance=None, quarter_rates=None, previous=None,
                     revision=None):
    annual_usd = _implied_amounts(rates, _rate_base(figure, prior))
    sequential_usd = _implied_amounts(quarter_rates, _rate_base(figure, previous))
    boundaries, unresolved, guidance_rows, revision_rows = [], set(), [], []
    with localcontext() as ctx:
        ctx.prec = 60
        for code in selected:
            stated = amounts.get(code)
            sequential = code in (quarter_rates or {})
            implied = (sequential_usd if sequential else annual_usd).get(code)
            paired = (sequential or code in rates) and code in amounts
            # Only a single passage can narrow its own interval. Incompatible figures need reconciliation first.
            intervals = [pair for pair in (stated, implied) if pair]
            if not intervals:
                continue
            low = max(amount - step for amount, step in intervals)
            high = min(amount + step for amount, step in intervals)
            if low > high:
                st.caption(f"Passage {code} · The stated amount and the amount implied by the growth rate "
                           "do not overlap even after rounding. Check the comparison base, period and scope.")
            else:
                if guidance and (row := _guidance_bounds(guidance, code, low, high, figure.reported)):
                    guidance_rows.append(row)
                if revision and (row := _revision_bounds(revision, code, low, high, figure.reported)):
                    revision_rows.append(row)
            if (figure.entry.review_when and low <= figure.reported <= high
                    and figure.entry.test_result(low) != figure.entry.test_result(high)):
                unresolved.add(code)
            ambiguous = set()
            for unit, interval in (("USD", stated), ("QoQ" if sequential else "YoY", implied)):
                if not interval:
                    continue
                source = f"{code} · {unit}" if paired or unit == "QoQ" else code
                amount, half_step = interval
                for label, lower, upper, filed, check in _amount_boundaries(figure, amount, half_step):
                    if check == "Rounding unresolved":
                        ambiguous.add(label)
                    boundaries.append((source, label, f"{exact_usd(amount - half_step)} · {lower}",
                                       f"{exact_usd(amount + half_step)} · {upper}", filed, check))
            if stated and implied and low <= high and ambiguous:
                for label, lower, upper, filed, check in _forecast_outcomes(figure, low, high):
                    if label in ambiguous and check != "Rounding unresolved":
                        boundaries.append((f"{code} · Both", label, f"{exact_usd(low)} · {lower}",
                                           f"{exact_usd(high)} · {upper}", filed, check))
    if boundaries:
        fields = ("Passage", "Locked comparison", "Lower bound", "Upper bound", "Filed result", "Check")
        st.html(view._wrap(view._table("Release precision and my forecast", fields, boundaries)))
        st.caption("Bounds include half the last stated unit on each side. Rates use the matching verified "
                   "year-ago or prior-quarter amount. "
                   "The point estimate, range and review condition are checked separately. "
                   "Different outcome means the entire interval rules out the filed result for this test. "
                   "Only the filing scores the forecast. Your private thresholds stay outside the model request.")
        if any(row[0].endswith(" · Both") for row in boundaries):
            st.caption("Rows marked “Both” use the overlap of the amount and rate from one passage "
                       "when it resolves an otherwise uncertain comparison.")
    if guidance_rows:
        fields = ("Passage", "Lower bound", "Upper bound", "10-Q vs guidance", "Check")
        st.html(view._wrap(view._table("Release precision and guidance at lock", fields, guidance_rows)))
        st.caption(f"Guidance at lock · {guidance.interval} · Published {guidance.published}. Endpoints count "
                   "as inside. Each row uses only that passage’s figures. Different outcome means the entire "
                   "interval excludes the filing’s result against guidance. The saved range stays outside the model request.")
    if revision_rows:
        fields = ("Passage", "Lower bound", "Upper bound", "Closer on 10-Q", "Check")
        st.html(view._wrap(view._table("Release precision and my revision", fields, revision_rows)))
        st.caption(f"Earlier · {exact_usd(revision.earlier)} recalled at lock. Locked · {exact_usd(revision.updated)}. "
                   f"{revision.test()} Each row uses one passage. Different outcome means no amount in that "
                   "interval gives the same comparison as the filing. The lesson and amounts stay out of the model request.")
    return unresolved, {row[0]: row[-1] for row in revision_rows}


def _check_directions(st, figure, directions, prior, selected, *, sequential=False):
    """Use signed dollars, including losses and zero, without inferring growth percentages."""
    if not directions:
        return {}
    before = prior.figures.get(figure.basis) if prior else None
    if before is None:
        st.caption("No comparable prior 10-Q verified for the year-over-year direction. "
                   "A wording match alone cannot confirm the change.")
        return {}
    after = figure.reported
    actual = dollar_direction(before, after)
    rows, conflicts = [], {}
    for name, expected in directions.items():
        result = ("No change" if actual == "Flat" else
                  "Same direction" if expected == actual else "Opposite direction")
        if name not in ("Assumption", "Alternative"):
            if expected != actual:
                conflicts[name] = result
            if name not in selected:
                continue
            name = f"Passage {name}"
        rows.append((name, expected, exact_usd(before), exact_usd(after), actual, result))
    if rows:
        period, window, base = (("Quarter-over-quarter", "QoQ", "Prior quarter") if sequential
                                else ("Year-over-year", "YoY", "Year ago"))
        fields = ("Statement", f"Stated {window}", base, "Filed", f"Filed {window}", "Check")
        st.html(view._wrap(view._table(f"{period} direction versus filings", fields, rows)))
        st.caption(f"{figure.label} · Up means the dollar amount increased, including a smaller loss. "
                   "The filings can verify a change in the measure. Its cause remains open.")
    return conflicts


def _check_rates(st, figure, rates, prior, *, selected, sequential=False):
    if not rates:
        return {}
    base = "previous quarter" if sequential else "year-ago"
    before = _rate_base(figure, prior)
    if before is None:
        st.caption(f"The app cannot verify a percentage comparison. Check the {base} 10-Q, the exact measure "
                   "and whether either period contains a loss or the base was zero.")
        return {}
    rows, conflicts = [], {}
    with localcontext() as ctx:
        ctx.prec = 60
        actual = 100 * (figure.reported - before) / before
        for code, rate in rates.items():
            result = rate_check(actual, rate)
            if result in ("Opposite direction", "Different rate"):
                conflicts[code] = result
            if code not in selected:
                continue
            shown = f"{rate:+f}%".replace("-", "−")
            digits = max(2, 1 - rate.as_tuple().exponent)
            calculated = f"{actual:+,.{digits}f}%".replace("-", "−")
            rows.append((code, shown, exact_usd(before), exact_usd(figure.reported), calculated, result))
    if rows:
        title, window = ("Sequential", "QoQ") if sequential else ("Release", "YoY")
        fields = ("Passage", f"Stated {window}", "Prior quarter" if sequential else "Year ago",
                  "Filed", f"Calculated {window}", "Check")
        st.html(view._wrap(view._table(f"{title} percentages versus filings", fields, rows)))
    if rows or conflicts:
        period = "quarter-over-quarter" if sequential else "year-over-year"
        st.caption(f"{figure.label} · The app compares explicit {period} statements with direct 10-Q figures "
                   "using the precision of each statement. Check the dates, business scope and accounting definition "
                   "before treating a difference as a conflict. Calculated figures stay outside the model request.")
    return conflicts


def _paired_reading(st, original, reverse, selected, wording):
    """Summarize the two constrained picks without treating a selection as evidence of direction."""
    rows = []
    for i, (side, result) in enumerate((("Original assumption", original), ("Alternative", reverse))):
        if isinstance(result, tuple):
            code, angle = result
            rows.append((side, code, str(selected[code][0]), wording[code][i], _TESTS[angle][0]))
        else:
            rows.append((side, "Abstained" if result == "skip" else "Unavailable", "—", "—", "—"))
    fields = ("Challenged", "Pick", "Date", "Wording vs this side", "Question to check")
    st.html(view._wrap(view._table("Two readings of the same release", fields, rows)))
    if not isinstance(original, tuple) or not isinstance(reverse, tuple):
        st.caption("A missing pick leaves that explanation unresolved. It gives the other side no extra support.")
        return
    a, b = original[0], reverse[0]
    if a == b or " ".join(selected[a][1].casefold().split()) == " ".join(selected[b][1].casefold().split()):
        st.caption("Both readings chose the same wording. Count it once. What observation would distinguish "
                   "these explanations?")
    elif selected[a][2] == selected[b][2]:
        st.caption("Different passages come from the same source. Check the full context before counting them "
                   "as separate observations.")
    else:
        st.caption("Different selections can describe the same event. Verify that the sources are independent "
                   "and cover the same period before drawing a conclusion.")
    for code, i, side in ((a, 0, "original assumption"), (b, 1, "alternative")):
        if wording[code][i] == "Same":
            st.caption(f"Passage {code} points in the same direction as the {side} it was asked to challenge. "
                       "Check the stated cause separately.")


def render_passage_review(st, figure, notes, key, anchor, *, operating=None, year_ago=None,
                          prior_end=None, release_basis=None, guidance=None, previous_quarter=None, lesson_source=None):
    """The parent has verified the issuer, locked forecast, current filing and release dates."""
    if not positions_enabled("local"):
        return
    entry = figure.entry
    choices = dict(zip("ABCDEFGH", dict.fromkeys(notes)))
    with st.expander(f"Challenge my {figure.label.lower()} assumption on this Mac"):
        from src.holdings_passage_memory import render as recall_wording
        recall = recall_wording(st, entry, choices, key, lesson_source)
        st.caption(f"Choose up to four passages. Only the measure ({entry.basis}), the two explanations below, "
                   f"the quarter end ({entry.end}) and selected dated excerpts go to Apple’s on-device model "
                   "when you ask. No cloud fallback or automatic save.")
        st.text(f"Assumption · {entry.reason}\nAlternative · {entry.alternative}", width="stretch")
        picked = st.multiselect("Which release passages should I check?", list(choices),
                                format_func=lambda k: f"{k} · {choices[k][0]} · {choices[k][1]}",
                                max_selections=4, key=key + "-passages")
        selected = {k: choices[k] for k in picked if k in choices}
        state = "hp-challenge-result-" + entry.basis
        reverse_state = state + "-reverse"
        if not selected or len(selected) != len(picked):
            st.session_state.pop(state, None)
            st.session_state.pop(reverse_state, None)
            return
        receipt = operating.receipt if operating else None
        claims = _operating_claims(entry, selected, operating, prior_end, year_ago, previous_quarter)
        amounts, rates = _release_numbers(figure.basis, choices)
        directions = dict(zip(("Assumption", "Alternative"), annual_predictions(entry), strict=True))
        directions.update((k, reported_yoy_direction(figure.basis, note[1])) for k, note in choices.items())
        directions = {k: v for k, v in directions.items() if v}
        # Unselected claims can contradict the filing even when the owner only picked narrative text.
        aligned = figure.basis != "Revenues" or release_basis == "Revenue"
        prior = year_ago(entry) if aligned and year_ago and (rates or directions) else None
        quarter_amounts, quarter_rates, quarter_directions = _sequential_claims(entry, choices)
        amounts.update(quarter_amounts)
        sequential = quarter_rates or quarter_directions
        previous = previous_quarter(entry) if aligned and sequential and previous_quarter else None
        lesson = revision = None
        if (aligned and lesson_source and entry.lesson_ref and entry.before_lesson_usd
                and Decimal(entry.before_lesson_usd) != figure.target
                and any(k in amounts or k in rates or k in quarter_rates for k in selected)):
            lesson = lesson_source(entry)
            if lesson:
                revision = ForecastRevision(Decimal(entry.before_lesson_usd), figure.target)
            else:
                st.caption("The earlier lesson could not be verified. Revision comparison withheld.")
        # Retain the manual selection, but invalidate a model choice if the release comparison changes.
        scope = (key, figure, anchor, choices, selected, receipt, prior, prior_end, release_basis, guidance, previous,
                 claims, lesson, recall)
        ticket = sha256(repr(scope).encode()).hexdigest()[:24]
        previous_ticket, answer = st.session_state.get(state, (None, None))
        if previous_ticket != ticket:
            st.session_state.pop(state, None)
            st.session_state.pop(reverse_state, None)
            answer = None
        st.caption(f"Locked {figure.locked} · Expected {exact_usd(figure.target)} · "
                   f"Filed {exact_usd(figure.reported)} · Difference {exact_usd(figure.difference, signed=True)}")
        st.link_button(f"Original 10-Q · {entry.end}", anchor["source_url"], key=key + "-filing")
        for code, (day, text, source) in selected.items():
            st.text(f"{code} · Note dated {day}\n{text}", width="stretch")
            st.link_button(f"Inspect passage {code} at its source", source, key=key + "-selected-" + code)
        periods = comparison_period(entry.reason), comparison_period(entry.alternative)
        different_periods = periods if all(periods) and periods[0] != periods[1] else ()
        wording = _selected_wording(st, entry, selected, periods)
        # Direct passage comparisons can survive even when the filing cannot serve as a reference.
        if not aligned and (amounts or rates or directions or sequential):
            st.caption("The release revenue definition does not match Revenues. Check the wording and sources "
                       "before comparing these claims with the filing.")
        rate_conflicts, direction_conflicts = {}, {}
        if prior and str(prior_end) != str(prior.period.end):
            st.caption(f"The release uses {prior_end or 'an unknown date'} for the prior period. "
                       f"The year-ago 10-Q ends {prior.period.end}. Only direct amounts can be checked.")
            prior = None
        elif aligned:
            rate_conflicts = _check_rates(st, figure, rates, prior, selected=selected)
            direction_conflicts = _check_directions(st, figure, directions, prior, selected)
            if prior and (directions or _rate_base(figure, prior) is not None):
                st.link_button(f"Prior 10-Q · {prior.period.start} to {prior.period.end}", prior.period.source_url,
                               key=key + "-prior-rate")
        quarter_conflicts = {}
        if aligned and sequential:
            if previous:
                if (before := previous.figures.get(entry.basis)) is not None:
                    if check := sequential_reasoning(entry, before, reported=figure.reported):
                        st.text(check, width="stretch")
                quarter_conflicts = _check_rates(st, figure, quarter_rates, previous, selected=selected, sequential=True)
                quarter_conflicts.update(_check_directions(st, figure, quarter_directions, previous, selected,
                                                            sequential=True))
                st.link_button(f"Previous quarter · 10-Q · {previous.period.start} to {previous.period.end}",
                               previous.period.source_url, key=key + "-previous-quarter")
            else:
                st.caption("No comparable adjacent 10-Q verified. Check the release history, measure and whether "
                           "the previous quarter was filed before forecast lock. Sequential claims remain open.")
        amount_conflicts = _check_amounts(st, figure, amounts, selected) if aligned else {}
        conflicts = {code: " · ".join(group[code] for group in (amount_conflicts, rate_conflicts) if code in group)
                     for code in choices if code in amount_conflicts or code in rate_conflicts}
        conflicts.update(direction_conflicts)
        for code, issue in quarter_conflicts.items():
            conflicts[code] = (conflicts[code] + " · " if code in conflicts else "") + "QoQ · " + issue
        unresolved, revisions = set(), {}
        if aligned:
            unresolved, revisions = _check_precision(st, figure, selected, amounts, rates, prior, guidance=guidance,
                                                     quarter_rates=quarter_rates, previous=previous, revision=revision)
        if revisions:
            st.link_button(f"Earlier lesson · 10-Q ended {lesson[0].entry.end}", lesson[2], key=key + "-lesson")
        base = _rate_base(figure, prior)
        quarter_base = _rate_base(figure, previous)
        pairs, omitted, flagged = _passage_differences(selected, amounts, rates, before=base,
                                                      quarter_rates=quarter_rates, previous=quarter_base)
        windows = (("YoY", "year-over-year", prior, rates, directions),
                   ("QoQ", "quarter-over-quarter", previous, quarter_rates, quarter_directions))
        implied, opposing, contrary = _direction_checks(st, figure, choices, selected, amounts, omitted, windows)
        if pairs:
            columns = ("Passages", "Measure", "First interval", "Second interval")
            st.html(view._wrap(view._table("Selected release figures to reconcile", columns, pairs)))
            if any(row[1] == "USD vs implied USD" for row in pairs):
                st.caption(f"The first passage states a dollar amount. The second implies one by applying its "
                           f"year-over-year rate to the verified year-ago figure of {exact_usd(base)}.")
            if any(row[1] == "USD vs QoQ implied USD" for row in pairs):
                st.caption(f"The second passage implies a dollar amount from the previous quarter’s "
                           f"{exact_usd(quarter_base)} and its stated sequential rate.")
            if any(row[1] == "Implied USD · YoY vs QoQ" for row in pairs):
                st.caption(f"Both intervals describe the current quarter. The first uses last year’s "
                           f"{exact_usd(base)} and the second uses the preceding quarter’s {exact_usd(quarter_base)}.")
            st.caption(f"{figure.label} · These passages differ beyond rounding. "
                       "Check the period, scope and definitions "
                       "before deciding whether they conflict. Only verified filings score the forecast.")
        _operating_contrast(st, entry, selected, operating)
        private_conflicts = _check_operating_claims(st, operating, claims, key)
        _outside_selection(st, entry, choices, selected, key, ticket, conflicts, omitted)
        question = _manual_challenge(wording, rate_conflicts, amount_conflicts=amount_conflicts, pairs=pairs,
                                     direction_conflicts=direction_conflicts, unresolved=unresolved,
                                     different_periods=different_periods, opposing=opposing, sequential=quarter_conflicts,
                                     revisions=revisions, entry=entry, selected=selected,
                                     operating_question=_operating_question(operating, selected, claims, private_conflicts))
        st.text("Manual check · " + question, width="stretch")
        if directed := _directives(entry, selected):
            st.session_state.pop(state, None)
            st.session_state.pop(reverse_state, None)
            st.caption(f"Manual review only · {', '.join(directed)}. Possible instructions detected. "
                       "No model request was made. You can still inspect the original sources.")
            return
        held = [code for code, (_, text, _) in selected.items() if _outlook_only(text)]
        if held:
            st.caption(f"Manual review only · {', '.join(held)}. These passages appear to contain only "
                       "questions or outlook. They stay out of the model request.")
        if len(held) < len(selected) and st.button("Ask this Mac to choose a passage", key="hp-challenge-run-" + ticket):
            with st.spinner("Checking the selected wording on this Mac…"):
                answer = _choose(entry, selected)
            st.session_state[state] = ticket, answer
            st.session_state.pop(reverse_state, None)
            # A cold model start can outlast a change to the profile, notes or checked filing.
            st.rerun()
        reverse = None
        if (isinstance(answer, tuple) or answer == "skip") and entry.reason != entry.alternative:
            st.caption("Second reading · Swap the two explanations and ask the same model to challenge the "
                       "alternative using the same selected observations. Neither reading sees the other's answer.")
            if st.button("Challenge the alternative on this Mac", key="hp-reverse-" + ticket):
                with st.spinner("Checking the alternative on this Mac…"):
                    result = select_passage(entry.alternative, entry.reason, selected, forecast=entry)
                st.session_state[reverse_state] = ticket, result
                st.rerun()
            reverse_ticket, result = st.session_state.get(reverse_state, (None, None))
            if reverse_ticket == ticket:
                reverse = result
                _paired_reading(st, answer, reverse, selected, wording)
        for index, pick in enumerate((answer, reverse)):
            if pick is None:
                continue
            if isinstance(pick, str):
                side = ("Alternative · " if index else "Original · ") if reverse else ""
                st.caption(side + _HOLDS.get(pick, _HOLDS["unavailable"]) + " Continue with the manual check above.")
                continue
            code, test = pick
            question, follow_up = _TESTS[test]
            if index and isinstance(answer, tuple) and code == answer[0]:
                if pick != answer:
                    st.text(f"Alternative · {question}\nNext test · {follow_up}", width="stretch")
                continue
            heading = "Question the alternative" if index else "Passage to question"
            st.markdown(f"**{heading} · {code}**")
            st.caption(_selection_check(code, wording, different_periods=different_periods))
            if code in private_conflicts:
                st.caption(f"Passage {code} differs from the direction in your private readings. "
                           "Check the operating sources before relying on this passage.")
            for other, detail in implied.get(code, ()):
                outside_note = f" Outside your selection · {other}." if other not in selected else ""
                st.caption(f"Local check · {detail}.{outside_note} Compare both sources before relying on the wording.")
            numbers = [k for k in choices if frozenset((code, k)) in flagged]
            opposite, window = contrary.get(code, ((), ""))
            for others, issue in ((numbers, "differs from {} beyond rounding"),
                                  (opposite, f"states the opposite {window} direction to {{}}")):
                if not others:
                    continue
                note = (f"Local check · Passage {code} {issue.format(', '.join(others))}. "
                        "Compare the period, scope and units at the original sources.")
                if unseen := [k for k in others if k not in selected]:
                    note += f" Outside your selection · {', '.join(unseen)}. Only the local check used these."
                st.caption(note)
            if code in conflicts:
                stated = "amount" if code in amount_conflicts else "percentage"
                if code in quarter_conflicts:
                    stated = ("amount and " if code in amount_conflicts else "") + "quarter-over-quarter claim"
                elif code in direction_conflicts:
                    stated = "year-over-year direction"
                elif code in amount_conflicts and code in rate_conflicts:
                    stated = "amount, percentage"
                st.caption(f"Passage {code} · {conflicts[code]} vs the 10-Q. "
                           f"Reconcile the {stated} and scope before relying on this passage.")
            elif code in unresolved:
                outcome = "triggered" if entry.test_result(figure.reported) else "did not trigger"
                st.caption(f"Local check · Passage {code} allows either outcome after rounding. "
                           f"The 10-Q {outcome} your review condition. The model did not receive that condition.")
            if revisions.get(code) == "Rounding unresolved":
                st.caption(f"Local check · Passage {code} cannot settle which estimate was closer. "
                           "Use the 10-Q comparison above, including any tie.")
            elif code in revisions:
                st.caption(f"Local check · Passage {code} gives a different revision outcome from the 10-Q. "
                           "Reconcile the source before judging the revision.")
            st.text(f"Open question · {question}\nNext test · {follow_up}", width="stretch")
            st.caption("The model picked a passage and a question from a fixed list. "
                       "Whether the passage challenges the explanation remains for you to verify.")
