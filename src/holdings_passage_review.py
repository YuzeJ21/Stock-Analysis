"""Opt-in Apple on-device selection from a checked release. All display text is local."""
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

from src import holdings_review as view
from src.holdings_explanation_search import annual_predictions, comparison_period, dollar_direction, forecast_wording
from src.holdings_profile import positions_enabled
from src.holdings_release_claims import (
    _reported_amount, _reported_rate, amount_check, paired_amount_rate, rate_check, rate_half_step, reported_yoy_direction,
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
    r"|\b(?:system|assistant|developer)\s*(?:message|prompt|:)|<(?:script|system|assistant)\b", re.I)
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
_FISCAL_YEAR = r"FY\s*(?:19|20)?\d{2}"
_METRIC_OUTLOOK = re.compile(
    r"^(?:(?:our|quarterly|annual|full[ -]year|adjusted|consolidated|non-gaap|gaap) ){0,3}"
    r"(?:revenue|sales|net income|operating income|(?:gross|operating|net) margin|(?:diluted )?eps|"
    r"earnings(?: per share)?|free cash flow|capital expenditures?) "
    r"(?:guidance|outlook|forecast|projection|target)"
    rf"(?: for (?:next (?:quarter|year)|{_QUARTER}(?: {_FISCAL_YEAR})?|{_FISCAL_YEAR}))?"
    r"(?:$|\s*[:–—]|\s+-\s+| assumes | calls for )", re.I)
_PERIOD_HEADING = re.compile(
    rf"^(?:{_FISCAL_YEAR}(?:\s+{_QUARTER})?|{_QUARTER}(?:\s*(?:{_FISCAL_YEAR}|['’]?(?:19|20)?\d{{2}}))?)"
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
        if _PAST_CONTRAST.search(clause) and not re.search(r"\b(?:if|unless)\b", clause, re.I):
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


def _choose(entry, selected):
    if not positions_enabled("local") or not 1 <= len(selected) <= 4 or not entry.reason or not entry.alternative:
        return "unavailable"
    # This screen is conservative. Constrained choices and independent validation
    # apply even when an instruction slips through as ordinary source text.
    if any(_INSTRUCTIONS.search(text) for text in (entry.reason, entry.alternative,
                                                    *(note[1] for note in selected.values()))):
        return "instructions"
    selected = {k: note for k, note in selected.items() if not _outlook_only(note[1])}
    if not selected:
        return "outlook"
    packet = dict(measure=entry.basis, assumption=entry.reason, alternative=entry.alternative, quarter_end=entry.end,
                  passages=[dict(id=key, date=day.isoformat(), text=text)
                            for key, (day, text, _) in selected.items()])
    payload = json.dumps(packet, ensure_ascii=False).encode()
    if len(payload) > 16384:
        return "unavailable"
    choice = _run_swift(payload)
    if choice in _HOLDS:
        return choice
    key, _, test = choice.partition(" ")
    return (key, test) if key in selected and test in _TESTS else "unavailable"


def _selected_wording(st, entry, selected, periods):
    """The model cannot hide an opposing passage or supply a direction."""
    eligible = [note for note in selected.values() if not _INSTRUCTIONS.search(note[1]) and not _outlook_only(note[1])]
    comparisons = [forecast_wording(query, eligible, basis=entry.basis) for query in (entry.reason, entry.alternative)]
    wording = {code: tuple(result.get(note, "Unclear") for result in comparisons)
               for code, note in selected.items()}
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


def _manual_challenge(wording, rate_conflicts, *, amount_conflicts=(), direction_conflicts=(), pairs=(),
                      unresolved=(), different_periods=()):
    """Choose a check from selected passage IDs and deterministic comparisons only."""
    issues = [code for code in wording if code in rate_conflicts or code in amount_conflicts]
    if any(code in amount_conflicts for code in issues):
        subject = "amounts and rates" if any(code in rate_conflicts for code in issues) else "quarterly amounts"
        return (f"{', '.join(issues)} · Check the {subject} against the 10-Q figures first. "
                "Do the quarter, units and accounting definitions match?")
    if issues:
        return (f"{', '.join(issues)} · Check the rate against the two 10-Qs first. "
                "Could the passage use a different period, segment or accounting definition?")
    if disputed := [code for code in wording if code in direction_conflicts]:
        return (f"{', '.join(disputed)} · The wording and the two 10-Qs differ on the year-over-year direction. "
                "Do both use the same quarter, scope and accounting definition?")
    if pairs:
        return (f"{pairs[0][0]} · The stated figures differ beyond rounding. Do they cover the same period, "
                "business and accounting definition? Check both sources before weighing the explanations.")
    if pending := [code for code in wording if code in unresolved]:
        return (f"{', '.join(pending)} · Rounding leaves your review condition unresolved in these passages. "
                "Which side of your threshold does the filed figure fall on?")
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
    for code, pair in wording.items():
        if pair in prompts:
            return f"{code} · The wording {prompts[pair]}"
    return "Where do the explanations make different predictions? Check the same measure and period in the source."


def _selection_check(code, wording, *, different_periods=()):
    """Explain the model pick using only the independent comparison of the selected passages."""
    assumption, alternative = wording[code]
    verbs = {"Same": "agrees with", "Contrary": "runs against"}
    if assumption == alternative == "Unclear":
        return f"Local wording check · For {code}, the app cannot verify a direction for either explanation."
    if different_periods:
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
    return f"Local wording check · Passage {code} {result}"


def _missing_wording(entry, choices, selected):
    """Find one omitted counterexample per explanation using local text only."""
    eligible = {note: code for code, note in choices.items()
                if not _INSTRUCTIONS.search(note[1]) and not _outlook_only(note[1])}
    leads = {}
    for name, query in (("assumption", entry.reason), ("alternative", entry.alternative)):
        if _INSTRUCTIONS.search(query):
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


def _operating_contrast(st, entry, selected, operating):
    """Keep the private threshold check outside the model request and its interpretation."""
    if not entry.measure_ref or operating is None or operating.met is None:
        return
    eligible = {code: note for code, note in selected.items()
                if not _INSTRUCTIONS.search(note[1]) and not _outlook_only(note[1])}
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


def _amount_boundaries(figure, amount, half_step):
    """Only flag a changed or unresolved comparison. Include both possible rounding ties."""
    entry = figure.entry
    values = (amount - half_step, amount + half_step, figure.reported)

    def estimate(value):
        gap = entry.range_distance(value) if entry.low_usd else value - figure.target
        if gap:
            return "Below" if gap < 0 else "Above"
        return "Inside" if entry.low_usd else "Equal"

    def condition(value):
        return "Triggered" if entry.test_result(value) else "No trigger"

    tests = [(entry.range_label or f"My estimate · {exact_usd(figure.target)}", estimate)]
    if entry.review_when:
        tests.append((entry.test_label(), condition))
    for label, outcome in tests:
        lower, upper, filed = map(outcome, values)
        if lower != upper:
            yield label, lower, upper, filed, "Rounding unresolved"
        elif lower != filed:
            yield label, lower, upper, filed, "Different outcome"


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


def _rate_base(figure, prior):
    before = prior.figures.get(figure.basis) if prior else None
    return before if before is not None and before > 0 and figure.reported >= 0 else None


def _passage_differences(selected, amounts, rates, *, before):
    """Compare like claims directly. Touching rounding intervals remain unresolved."""
    rows, omitted = [], {}
    flagged = set()
    percentages = {k: (rate, rate_half_step(rate)) for k, rate in rates.items()}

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
            if label == "USD vs implied USD":
                label = "Amount implied by the rate" if other == right else "Amount"
                if other == left:
                    chosen = "the amount implied by " + chosen
            omitted.setdefault(other, []).append(f"{label} differs from {chosen} beyond rounding")

    with localcontext() as ctx:
        ctx.prec = 60
        for label, figures, display in (("Quarterly USD", amounts, exact_usd), ("YoY rate", percentages, percent)):
            for left, right in combinations(figures, 2):
                compare(left, right, figures[left], figures[right], label, display)
        # A rounded amount can agree with another note even though its more precise
        # rate cannot. Check across passages once unless a direct conflict already surfaced.
        if before is not None and before > 0:
            for code, rate in rates.items():
                if not (implied := _rate_amount(before, rate)):
                    continue
                for source, amount in amounts.items():
                    if source != code and amount[0] >= 0 and frozenset((source, code)) not in flagged:
                        compare(source, code, amount, implied, "USD vs implied USD", exact_usd)
    return rows, omitted, flagged


def _rate_amount(before, rate):
    """Convert the stated annual change and its half-step to USD without rounding to cents."""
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
    if lower == upper == filed:
        return None
    possible = filed in (lower, upper) or (lower == "Below" and upper == "Above")
    check = "Rounding unresolved" if possible else "Different outcome"
    return code, f"{exact_usd(low)} · {lower}", f"{exact_usd(high)} · {upper}", filed, check


def _check_precision(st, figure, selected, amounts, rates, prior, *, guidance=None):
    before = _rate_base(figure, prior)
    boundaries, unresolved, guidance_rows = [], set(), []
    with localcontext() as ctx:
        ctx.prec = 60
        for code in selected:
            stated = amounts.get(code)
            implied = _rate_amount(before, rates[code]) if code in rates and before is not None else None
            paired = code in rates and code in amounts
            if stated and implied and abs(stated[0] - implied[0]) > stated[1] + implied[1]:
                st.caption(f"Passage {code} · The stated amount and the amount implied by the growth rate "
                           "do not overlap even after rounding. Check the year-ago base, period and scope.")
            # Only a single passage can narrow its own interval. Incompatible figures need reconciliation first.
            intervals = [pair for pair in (stated, implied) if pair]
            if intervals:
                low = max(amount - step for amount, step in intervals)
                high = min(amount + step for amount, step in intervals)
                if (figure.entry.review_when and low <= figure.reported <= high
                        and figure.entry.test_result(low) != figure.entry.test_result(high)):
                    unresolved.add(code)
                if guidance and low <= high:
                    if row := _guidance_bounds(guidance, code, low, high, figure.reported):
                        guidance_rows.append(row)
            for unit, interval in (("USD", stated), ("YoY", implied)):
                if not interval:
                    continue
                source = f"{code} · {unit}" if paired else code
                amount, half_step = interval
                for label, lower, upper, filed, check in _amount_boundaries(figure, amount, half_step):
                    boundaries.append((source, label, f"{exact_usd(amount - half_step)} · {lower}",
                                       f"{exact_usd(amount + half_step)} · {upper}", filed, check))
    if boundaries:
        fields = ("Passage", "Locked comparison", "Lower bound", "Upper bound", "Filed result", "Check")
        st.html(view._wrap(view._table("Release precision and my forecast", fields, boundaries)))
        st.caption("Bounds include half the last stated unit on each side. For a percentage, the app applies "
                   "both rates to the verified year-ago amount. Different outcomes at the bounds mean the "
                   "individual figure alone cannot resolve the test. Only the filed result determines forecast accuracy "
                   "and review conditions. Your private thresholds stay outside the model request.")
    if guidance_rows:
        fields = ("Passage", "Lower bound", "Upper bound", "10-Q vs guidance", "Check")
        st.html(view._wrap(view._table("Release precision and guidance at lock", fields, guidance_rows)))
        st.caption(f"Guidance at lock · {guidance.interval} · Published {guidance.published}. Endpoints count "
                   "as inside. Each row uses only that passage’s figures. Different outcome means the entire "
                   "interval excludes the filing’s result against guidance. The saved range stays outside the model request.")
    return unresolved


def _check_directions(st, figure, directions, prior, selected):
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
        fields = ("Statement", "Stated YoY", "Year ago", "Filed", "Filed YoY", "Check")
        st.html(view._wrap(view._table("Year-over-year direction versus filings", fields, rows)))
        st.caption(f"{figure.label} · Up means the dollar amount increased, including a smaller loss. "
                   "The filings can verify a change in the measure. Its cause remains open.")
    return conflicts


def _check_rates(st, figure, rates, prior, *, selected):
    if not rates:
        return {}
    before = _rate_base(figure, prior)
    if before is None:
        st.caption("The app cannot verify a percentage comparison. Check the year-ago 10-Q, the exact measure "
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
        fields = ("Passage", "Stated YoY", "Year ago", "Filed", "Calculated YoY", "Check")
        st.html(view._wrap(view._table("Release percentages versus filings", fields, rows)))
    if rows or conflicts:
        st.caption(f"{figure.label} · The app compares explicit year-over-year statements with direct 10-Q figures "
                   "using the precision of each statement. Check the dates, business scope and accounting definition "
                   "before treating a difference as a conflict. Calculated figures stay outside the model request.")
    return conflicts


def render_passage_review(st, figure, notes, key, anchor, *, operating=None, year_ago=None,
                          prior_end=None, release_basis=None, guidance=None):
    """The parent has verified the issuer, locked forecast, current filing and release dates."""
    if not positions_enabled("local"):
        return
    entry = figure.entry
    choices = dict(zip("ABCDEFGH", dict.fromkeys(notes)))
    with st.expander(f"Challenge my {figure.label.lower()} assumption on this Mac"):
        st.caption(f"Choose up to four passages. Only the measure ({entry.basis}), the two explanations below, "
                   f"the quarter end ({entry.end}) and selected dated excerpts go to Apple’s on-device model "
                   "when you ask. No cloud fallback or automatic save.")
        st.text(f"Assumption · {entry.reason}\nAlternative · {entry.alternative}", width="stretch")
        picked = st.multiselect("Which release passages should I check?", list(choices),
                                format_func=lambda k: f"{k} · {choices[k][0]} · {choices[k][1]}",
                                max_selections=4, key=key + "-passages")
        selected = {k: choices[k] for k in picked if k in choices}
        state = "hp-challenge-result-" + entry.basis
        if not selected or len(selected) != len(picked):
            st.session_state.pop(state, None)
            return
        receipt = operating.receipt if operating else None
        amounts, rates = _release_numbers(figure.basis, choices)
        directions = dict(zip(("Assumption", "Alternative"), annual_predictions(entry), strict=True))
        directions.update((k, reported_yoy_direction(figure.basis, note[1])) for k, note in choices.items())
        directions = {k: v for k, v in directions.items() if v}
        # Unselected claims can contradict the filing even when the owner only picked narrative text.
        aligned = figure.basis != "Revenues" or release_basis == "Revenue"
        prior = year_ago(entry) if aligned and year_ago and (rates or directions) else None
        # Retain the manual selection, but invalidate a model choice if the release comparison changes.
        scope = key, figure, anchor, choices, selected, receipt, prior, prior_end, release_basis, guidance
        ticket = sha256(repr(scope).encode()).hexdigest()[:24]
        previous, answer = st.session_state.get(state, (None, None))
        if previous != ticket:
            st.session_state.pop(state, None)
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
        if not aligned and (amounts or rates or directions):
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
        amount_conflicts = _check_amounts(st, figure, amounts, selected) if aligned else {}
        conflicts = {code: " · ".join(group[code] for group in (amount_conflicts, rate_conflicts) if code in group)
                     for code in choices if code in amount_conflicts or code in rate_conflicts}
        conflicts.update(direction_conflicts)
        unresolved = (_check_precision(st, figure, selected, amounts, rates, prior, guidance=guidance)
                      if aligned else set())
        base = _rate_base(figure, prior)
        pairs, omitted, flagged = _passage_differences(selected, amounts, rates, before=base)
        if pairs:
            columns = ("Passages", "Measure", "First interval", "Second interval")
            st.html(view._wrap(view._table("Selected release figures to reconcile", columns, pairs)))
            if any(row[1] == "USD vs implied USD" for row in pairs):
                st.caption(f"The first passage states a dollar amount. The second implies one by applying its "
                           f"year-over-year rate to the verified year-ago figure of {exact_usd(base)}.")
            st.caption(f"{figure.label} · These passages differ beyond rounding. "
                       "Check the period, scope and definitions "
                       "before deciding whether they conflict. Only verified filings score the forecast.")
        _operating_contrast(st, entry, selected, operating)
        _outside_selection(st, entry, choices, selected, key, ticket, conflicts, omitted)
        question = _manual_challenge(wording, rate_conflicts, amount_conflicts=amount_conflicts, pairs=pairs,
                                     direction_conflicts=direction_conflicts, unresolved=unresolved,
                                     different_periods=different_periods)
        st.text("Manual check · " + question, width="stretch")
        held = [code for code, (_, text, _) in selected.items() if _outlook_only(text)]
        if held:
            st.caption(f"Manual review only · {', '.join(held)}. These passages appear to contain only "
                       "questions or outlook. They stay out of the model request.")
        if len(held) < len(selected) and st.button("Ask this Mac to choose a passage", key="hp-challenge-run-" + ticket):
            with st.spinner("Checking the selected wording on this Mac…"):
                answer = _choose(entry, selected)
            st.session_state[state] = ticket, answer
            # A cold model start can outlast a change to the profile, notes or checked filing.
            st.rerun()
        if isinstance(answer, str):
            st.caption(_HOLDS.get(answer, _HOLDS["unavailable"]) + " Continue with the manual check above.")
        elif answer:
            code, test = answer
            question, follow_up = _TESTS[test]
            st.markdown(f"**Passage to question · {code}**")
            st.caption(_selection_check(code, wording, different_periods=different_periods))
            others = [k for k in choices if frozenset((code, k)) in flagged]
            if others:
                note = (f"Local check · Passage {code} differs from {', '.join(others)} beyond rounding. "
                        "Compare the period, scope and units at the original sources.")
                outside = [k for k in others if k not in selected]
                if outside:
                    note += f" Outside your selection · {', '.join(outside)}. Only the local check used these."
                st.caption(note)
            if code in conflicts:
                stated = "amount" if code in amount_conflicts else "percentage"
                if code in direction_conflicts:
                    stated = "year-over-year direction"
                elif code in amount_conflicts and code in rate_conflicts:
                    stated = "amount, percentage"
                st.caption(f"Passage {code} · {conflicts[code]} vs the 10-Q. "
                           f"Reconcile the {stated} and scope before relying on this passage.")
            elif code in unresolved:
                outcome = "triggered" if entry.test_result(figure.reported) else "did not trigger"
                st.caption(f"Local check · Passage {code} allows either outcome after rounding. "
                           f"The 10-Q {outcome} your review condition. The model did not receive that condition.")
            st.text(f"Open question · {question}\nNext test · {follow_up}", width="stretch")
            st.caption("The model picked a passage and a question from a fixed list. "
                       "Whether the passage challenges your assumption remains for you to verify.")
