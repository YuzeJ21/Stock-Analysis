# Stock Analysis local research goals

## 1. Make company refresh dependable

Keep the private Workbench usable when an upstream source fails. Check SEC financial
data, dated price observations, and peer calculations independently. Show an
actionable status for each attempted source. Keep qualified saved research
accessible on outage and after restart, with its original issuer, filing date,
observation date, and evidence limits. A failed or partial refresh must never
replace a saved snapshot or cause valuation to reuse unverified inputs.

Verify a successful refresh, repeated failure, recovery, exact issuer isolation,
and reopening a saved snapshot in a fresh session. Attempt a bounded live check
and record each source's result separately from the automated test results.

## 2. Follow a personal list and review filings in Monitor

Let the owner track and remove companies using verified issuer identities. Keep
the list private to the local research profile and retain it across sessions.
Add a filing inbox for tracked companies. Show materially changed and unchanged
verified comparisons, missing baselines or unavailable observations, dates,
filing links, and the route to existing research questions. Let the owner check
the latest annual and quarterly filing metadata from SEC on explicit request.
Use exact saved filing pairs when showing previous reported figures.

Verify that an add or remove survives reload, ambiguous issuers are withheld,
another profile cannot see the list, and the inbox opens the exact available
evidence while identifying incomplete cases.

## 3. Compare companies and export reviewed evidence

Let the owner select companies and compare directly reported figures from
verified retained evidence. Require compatible reporting periods, currency or
units, and definitions. Keep source links and missing or incompatible observations
visible. Offer a download of the eligible evidence from the current company view,
with dates and source links retained in the exported file.

Verify a compatible comparison, a held comparison, selection and identity scope,
and the downloaded output. An export must exclude fields outside the permitted
scope and must not present an unverified figure as reported.

## Next local stages

1. Make launching and reopening Stock Analysis dependable on the owner's Mac.
   Wait for the verified loopback server and open Discover. Verify a cold start,
   reopening the running app, and recovery when the preferred port is occupied.
   `Open-Stock-Analysis.command` starts the supervised mode by default. Keep
   its Terminal window open while using the app.
2. Keep Workbench responsive and make the source path easier to diagnose. Show
   progress during explicit refreshes and use the same verified SEC submissions
   response for filing metadata and the price-to-listing association. Verify one
   fetch on success and failure, exact issuer checks, and a no-fetch rerender.
3. Make Monitor's filing inbox actionable. Show prior and later figures for a
   verified saved pair and reopen explicitly open research questions at the exact
   pair. Verify missing baselines, withheld comparisons, and issuer isolation.
4. Make saved comparisons useful for staggered fiscal calendars. Preserve the
   identical-period comparison by default. Offer each issuer's own latest annual
   or direct-quarter figures side by side with its dates, reporting units, and
   official sources. Verify that differing calendars cannot produce a difference,
   ranking, or apparent like-for-like claim.

## Daily research workflow

1. Make the normal Mac launch use the supervised mode that successfully loads
   live research. Reopen the verified instance from a second click. Verify safe
   port selection and preserve an explicit detached launch option.
2. Make the tracked list a place to resume research. Show which tracked issuers
   have verified saved evidence and open the exact selected issuer. For a company
   without saved evidence, prepare a search that requires a separate submit.
   Verify identity and profile isolation and that opening saved work needs no refresh.
3. Surface recent SEC current reports alongside annual and quarterly filings in
   Monitor. Use the same submissions observation and link each verified report.
   Identify which reports arrived after the saved observation, distinguish an
   absent baseline, and hold reports with missing or conflicting document metadata.
4. Let the owner choose the saved snapshot on each side of a company comparison.
   Default to the newest saved version and preserve the choice while inspecting
   exact-period and own-period views. Verify the selected identities and versions
   and show a hold when a selected snapshot becomes unavailable.

## Owner-only stabilization

1. In Monitor, distinguish absent, ambiguous and withheld filing evidence.
   Compare acceptance instants in UTC and keep checking other tracked issuers
   after an issuer-specific missing response.
2. Preserve verified listing inventory and probe counts when a refresh fails.
   Capture the checkpoint version before acquisition and adopt it only with a
   verified replacement. Reuse session SEC identification throughout Discover.
3. Create a private code checkpoint, then record verification on that exact
   revision. Run local startup, the six research routes, desktop and phone
   checks, and the guarded suite. Record any check prevented by the environment.
4. Rehearse restoring a copy of the local data and research state. Reopen exact
   saved evidence without provider requests. Record the actual backup and
   restore scope before considering the owner-only workflow ready.

## Refresh the tracked list in Monitor

Offer one explicit check for SEC filing dates and dated Yahoo closes for up to
ten tracked issuers. Reuse each SEC submissions response to confirm the current
ticker and exchange. Withhold prices when listings conflict, and show filing and
price outcomes separately. Preserve verified observations and the latest 40
attempts per company in the private profile. Use atomic replacement with a
revision check so a slower request cannot overwrite newer work. Editing the
tracked list clears prices, current checks and attempt counts. On the Mac,
only continuously tracked ticker and CIK pairs retain verified filing inventories
and split dates to keep earlier restrictions in force. A removed company starts
fresh if added again. Keep the local command read-only by default and require
an explicit refresh or retry action for any provider call.

Verify the empty list, completed closes, individual holds, provider failures,
and results after a change to the tracked list. Check that opening Monitor and
rerendering its panels send no requests, and that refreshing preserves saved
research and canonical data.

## Make the watchlist easy to scan during outages

Show one row per issuer with the latest completed close and SEC filing dates.
Keep detailed evidence links accessible. Across restarts, show the original
dates of the last verified observations during temporary provider failures.
Require current SEC listing confirmation before showing an earlier close, and
clear prior results on evidence conflicts and changes to the tracked list.

Verify initial success, partial outage, repeat outage, recovery, and source and
issuer conflicts. Rehearse the overview at desktop and phone widths.

## Resume the first saved review and measure the filing workflow

Keep the SEC contact and verified issuer in one session from search to Workbench.
Place Track company and Save research snapshot beside eligible evidence. Resume
recent exact snapshots from Research Desk and show actionable filing changes,
holds, and open questions in Monitor. Keep the qualifying filing pair and issuer
in every saved-evidence action.

Use three owner-only cases covering a single filing, a comparable two-period
review, and an outage with exact offline reopening. Check the same filing
identifiers, periods, values, and holds in the reference notes and the app.
Measure active owner time separately from provider wait when doing timed use.
Keep constructed app acceptance, live source reliability, and timed use distinct.

For release, run the full suite and six mandatory scripted browser journeys on
the exact candidate in a private environment with Chromium and Unix sockets.
Verify an encrypted backup on an owner-unlockable destination before a hosted
trial. The hosted trial also needs approved HTTPS hosting, identity, audit and
storage paths, and retained-source permissions.

## Make Monitor ready for daily review

Show the tracked filing review queue when Monitor opens, with current saved
evidence and exact replay links. Revalidate the bounded local list each time the
page renders. Keep detailed figures and sources inside their disclosure, and
keep SEC and Yahoo requests behind the explicit refresh action.

Verify the empty list, a changed filing pair, revoked or unreadable evidence,
and refreshed filing dates. Confirm that opening or rerendering Monitor keeps
provider requests at zero and leaves the local profile files intact.

## Open saved filing comparisons faster

Open the exact saved Workbench snapshot and optional filing baseline without
loading current prices or model readiness. Keep the issuer, profile, evidence
checks, Workbench navigation, and the return path through Monitor.

Time repeated opens from Monitor using the same saved pair before and after the
change. Verify both filing periods, an unavailable or mismatched saved snapshot,
and zero provider requests or private file changes during replay.

## Open the Monitor filing queue faster

Show saved filing actions before calculating market observation freshness.
Speed up the local source-date scans while preserving the full content identity,
profile readiness, market observation ages, and exclusion counts. Load the
registered ticker list only when verifying an explicit saved-company return.

Measure the filing queue and complete Monitor load on the same local profile
and saved pair before and after the change. Verify that held figures remain held,
the exact pair can be reopened, and normal navigation makes no provider calls.

## Finish loading Monitor with one price-date scan

Keep the filing review queue available while the rest of Monitor loads. Derive
the profile source date and market observation recency from one CSV scan, with
their existing date, ticker and exclusion rules. Keep profile identity checks
and demo manifest behavior intact. Compare the complete results and repeat the
before and after timing checks with the same saved filing pair.

## Track a company from saved research

Offer Track company beside an eligible saved observation in historical
Workbench. Revalidate that exact issuer and snapshot on selection, add only
to the current profile's watchlist, and preserve the open filing pair and
section. Verify the owner action offline. Keep tracking unavailable when issuer
identity fails verification or the workspace allows retained evidence only.

## Portfolio research priorities

### Personal research roadmap

**Product decision, December 29, 2026.** After results, answer one question from Daily research. *Which assumption needs attention, what did the filing show, what does the price require, which other holdings depend on it and what should I check next?* Keep the workflow useful as holdings change.

The durable advantage to test is a private history of what the owner expected, why, what subsequently happened and what the owner learned. A transcript summary cannot reconstruct a reason the owner never recorded. The first useful result should take one selection, even when the owner has no written thesis yet.

#### Private app delivery plan

**Stage 1 today.** Daily research can resume a review. Overview prioritizes triggered sales rules and conflicting sales and profit results. Valuation compares the original forecast and model with the filing. Business review can preserve competing explanations, retest them and recall a lesson at the next estimate. These steps still require separate selections. The owner’s review time and the quality of on-device answers remain unmeasured.

The planning windows below start after this review. Advance on evidence. Keep the existing [release sequence](../../ROADMAP.md#active-release-sequence) separate from these product priorities.

| Horizon | What the owner gains | Evidence needed to advance |
| --- | --- | --- |
| Next 30 days | **One Daily review.** Open the most important changed assumption, see the evidence and choose the next question. | In a changing four-company example, reach the right filing in one selection. Merge duplicate alerts without hiding a second trigger. Keep a missing price, missing forecast and pending filing distinct. |
| Days 31–90 | **A history for each assumption.** From a company or shared question, compare the original reasoning, alternative, guidance, business measures, model versions and later judgment in date order. | Reconstruct what was knowable at the forecast lock. Show later corrections separately. Restore the same history after reopening. A new holding without a written thesis still gets a useful first question. |
| Months 3–6 | **Private research assistant.** Ask what changed, what contradicts a thesis and which filing could settle it. Search the selected local history and use the existing calculation functions for numbers. | Compare with manual search on unseen paraphrases, contradictory passages, stale material and questions without an answer. Report valid citations, missed evidence, useful answers and abstentions separately. Withhold unsupported claims. Keep manual research usable with the model off. |
| Months 3–6 | **Portfolio consequences.** Apply one business development to each linked issuer’s own sales, margin and investment assumptions. Compare short-lived and sustained effects on cash flow, valuation and shared exposure. | Reconcile changes to each saved model. Count overlapping holdings once. Separate stock weight from modeled loss. Show which missing input could reverse the conclusion. |
| Months 6–12 | **Decision learning.** Compare revised forecasts with unchanged forecasts and management guidance. Replay the first reporter’s margin change against a flat margin across later quarters. | Count each independent filing pair once. Separate owner forecasts from simulations, show coverage and ties, and test whether conclusions survive removing one company or quarter. Keep a small sample inconclusive. |
| Beyond 12 months | **Personalized discovery.** Revisit candidates that improve on an owner-selected business criterion and identify dependencies they share with existing holdings. | On matched dates, distinguish candidate improvement from incumbent weakness. Explain why a candidate surfaced, show disqualifying facts and revisit the comparison after the next filing. The owner decides what to research. |

**First workflow to build.** A company beats both its locked sales forecast and the sales implied by the original valuation model. Operating profit falls short of both estimates at last year’s margin. The sales rule stays quiet. Daily should explain why this still deserves attention.

1. Reuse the Overview comparison and Daily session. Place triggered owner rules first. Show the original numbers, their dates, the opposing signal and the filing link before any AI request.
2. Carry the selected company, fiscal period, original model and directly linked question into the existing reporting window. Ask the owner to confirm the business link. Show the next missing fact when evidence is insufficient.
3. Separate the observed price move from modeled valuation changes. Offer the existing two-explanation investigation for the next comparable quarter. Reading, deferring and saving a judgment remain different actions.
4. Return to the same Daily review. A corrected filing reopens only the affected question. A removed holding, changed issuer or superseded forecast invalidates the old shortcut.

**Measure value throughout.** Use the [daily use targets](#daily-use-targets). Record active review time separately from provider wait and keep interrupted attempts in the denominator. Verify private recovery and the intended device journeys before a release. Hosting stays conditional on a demonstrated need and separate approvals.

#### Existing research workflows

The private Mac app can follow a shared business test from two original 10-Qs to the next estimate. Daily research opens the exact saved version even with prices hidden. Compare an earlier test against identical figures to see whether the owner changed the test. A private interpretation clears just that filing prompt. A corrected observation reopens it. Before estimating a later quarter, the owner can recall the latest matching review and next test. Saving rechecks the evidence and leaves both records separate.

**Valuation in context.** With explicit price review, check whether required annual EPS growth rose at both saved exit multiples and see the share of all stock value affected. In the shared test comparison the latest plan must predate SEC acceptance and the common close must follow it. Earlier public results remain possible. Review consecutive plans revised across acceptance separately to see whether changing an assumption removed a higher requirement. Keep the same close, EPS and exit date for both versions.

**Learning from a review.** When locking a forecast, the owner can link the original filing review, describe its effect and optionally recall the earlier amount. After a verified direct quarter, Post-earnings and forecast history compare both errors against the same result. The earlier amount is a recollection. A smaller error cannot establish why it improved. Corrected amounts, fiscal intervals or SEC acceptance times reopen the affected prompt. Older notes remain readable even if a new confirmation is needed.

**Shared risks.** Compare the owner’s tests by assumption. Separate matches, opposite moves, flat results and missing comparisons. Count a holding once per group and flag reused evidence. An unheld candidate can be compared with a holding on the same measure and both fiscal windows. The two tests can differ even when both companies moved in the same direction.

**From a risk alert to an explanation.** One selection in Daily research opens the actual limits above the stress scenario. The app rechecks the saved thresholds, positions and prices. Compare concentration at the prior close, at new prices with prior shares and with the latest quantities. For two verified closes, the owner can select shared assumptions, inspect the linked disclosures and confirm the comparison. Apply today’s grouping to both dates, show the rest of the basket and count each holding once in the combined weight. An unavailable comparison cannot clear a current alert.

**When a filing question is due.** Set an optional Eastern date. Daily research shows the original question, interpretation and first linked forecast quarter. A missing or conflicting figure stays unscored. The owner decides whether to finish or revisit the question and can review prior answers. Changing evidence requires fresh confirmation.

**What the price requires.** After a verified result, optionally replay the last plan saved strictly before SEC acceptance at a verified later close. Separate annual earnings, remaining periods, elapsed time and price. Compare any later saved plan with the original at the same close, EPS and exit. Keep the earlier plan visible if a revision cannot be compared. Check sales, margin and share assumptions against both EPS targets when available.

**Other holdings in the same review.** Recheck the exact saved link against current disclosures. Compare each company's own test with the forecast quarter only when both fiscal dates match. Keep missing coverage separate from counterexamples. With checked prices, separate the reviewed company, the other linked holdings and the rest of the portfolio. Without prices, the business comparison remains available.

**Next forecast.** An optional reminder shows the latest personal follow-up for the same issuer and a still-held group. It stays separate from current evidence and never fills a forecast field. Saving rechecks the note. A changed judgment leaves the draft open for review.

**Portfolio business review.** Daily research opens all confirmed holdings together without a price or a forecast. Compare direct 10-Q results, a business driver and a second measure. Follow the dated sources, distinguish the first management range from later guidance and enter a missing result after checking it. Missing or disputed filings stay separate from private readings.

**Does the operating case still cover the price?** On request, compare the original operating plan with both exit multiples at saving and at a common close after the filing. Check the share of the entire stock portfolio below both requirements. Inspect one business and change sales, earnings margin and diluted shares temporarily. Later plans remain separate and cannot replace a missing or unverifiable pre-filing plan.

**Test one event across holdings.** From Business review, start with a new event or a saved shared assumption. Before the quarters close, confirm each company's role, exact fiscal dates and what would challenge its link. Revisit from Daily research on the chosen Eastern date. Compare original filings, test temporary price moves and save a separate lesson for each company. Missing observations stay open. Corrections reopen affected lessons. A draft for a later quarter can recall the owner's historical judgment.

**What deserves more research?** In Financials, compare an unheld company with a current holding on matched fiscal periods and definitions. Save the filing evidence, research priority, reason, condition for revisiting it and a date. Daily research reopens the pair even without prices. Review the owner's original reasoning against the latest comparable results and carry a lesson into the next comparison. An optional valuation comparison uses one closing date, annual EPS period and exit. Its inputs stay in the session.

**Resume Daily research.** Start a private reading session from Overview. Work through the questions behind quarterly results, filings, earnings, thesis changes, valuation, portfolio events and watchlist priorities. Open the evidence and return, read and continue, keep a question for later or save a place. Reading progress stores only opaque references, actions and timestamps. It cannot mark filings reviewed or accept an assessment. A changed question can reopen independently.

**Compare two research dates.** In the Daily business review, choose a company and two Eastern dates. Each view uses only records saved by that cutoff. Inspect the original thesis, operating figures, guidance, shared assumptions and optional valuation plans. The challenge keeps opposing and supporting notes with their original thesis revision. It can check a directional test against original quarterly filings. Word overlap helps find notes but does not verify them. An optional on-device request receives only the belief, counterargument and selected opposing summaries with publication dates. A manual question remains available.

**Did a revision help?** My quarterly expectations can save a first amount and rationale separately with feedback hidden in that panel. Reopen the same issuer, fiscal dates and US GAAP figure to prepare a final forecast. After a matching checked filing, compare both absolute errors and the previous year's amount if it was public before the first save. Keep incomplete pairs visible and unscored. The timing cannot establish what the owner saw or why the error changed.

**Stress operating plans with one shared event.** In the business price comparison, select a saved event and enter the sales and earnings margin effects on each linked company. Reprice neither stocks nor exits. Compare each plan with both current EPS requirements as the assumed changes grow. See which companies newly miss both, which recover and how much of all stock value lacks usable inputs. The scenario stays in the session.

**What did reinvestment leave for each share?** In Business review, compare changes in annual operating cash, PP&E and cash after PP&E. When both weighted average diluted share counts are present in the same inspected 10-K, separate cash, spending and share count effects. Test the operating cash needed for a different spending budget and share count. Figures use the latest presentation and do not establish a return on investment or the cause of a share change.

**Investigate a change in performance.** Start with a company's own consecutive quarterly margins or select a second holding. Only aligned dates and matching definitions support a gap. Inspect the original results, separate a weaker business from an improving comparator, then save two explanations and the future observations that would challenge the first. Daily research reopens the original comparison and each exact filing test. These observations cannot establish market share or cause.

**Return after the filing.** Review the original explanation and alternative with the actual result, exact-period estimate, initial error and expected range. Optionally review the last valuation plan saved before SEC acceptance. Confirm whether to keep or revise the explanation or leave the question open. Record the evidence and lesson, then optionally set another dated filing test. The next test preserves the earlier assessment and can be revisited independently.

**Use an earlier decision in a new investigation.** After describing two explanations and choosing the future test, optionally review earlier decisions for this company and measure. Inspect the prior filings and why the analogy may fail. An optional on-device request receives the two proposed explanations and only selected, rechecked results. Earlier private notes, valuations and forecasts stay outside the request.

**After a judgment.** In Business review, select a shared assumption and check the current disclosures. Each linked company has its own filing result, timing and sources. Optional common-close weights separate challenges, other results and unresolved exposure outside the original company. Stress operating plans or carry the exact roles into a new dated test. Changing a linked result clears the review.

**Which business to research next.** From a reviewed holding, choose an unheld alternative. Only the selected candidate’s private history is needed. The comparison uses the latest matching filings and can keep a reference to the exact earlier judgment. Reopen its reasoning from a due comparison, even if the new pair is incomplete. Previous judgments stay historical. This choice never changes positions.

**Competing explanations.** Set two predicted ranges before a direct 10-Q, including when both explanations predict growth. Preview overlap, revisit from Daily and see whether the exact filing fits one, both or neither. A changed definition or missing comparison stays unknown. The owner records the judgment separately.

**Replaying a shared event after revisions.** Hold the checked close, company set and event constant. Compare original plans, revised operations alone, revised requirements alone and both together. See which holdings crossed the two-multiple shortfall threshold and inspect their individual EPS gaps. An incompatible latest revision stays out with its weight visible.

**Mixed results for a shared event.** Review opposing outcomes only when the measure, definition and both windows match. See whether the businesses moved differently or the original challenge tests were opposite. Inspect the filings and choose a manual question or ask this Mac to select a result to question. The owner can save a new paired test after both earlier results are rechecked. The original reviews remain independent.

**Check how a lesson held up.** Compare the error reduction from a timestamped first estimate with the reduction from the amount recalled at final lock. Inspect when the exact lesson was recorded and both underlying filings. The next comparable draft shows previous uses of that same lesson and flags conflicting conclusions. Missing recollections stay blank and outcomes do not prove cause.

**Personal opportunity criteria.** Apply reusable minimum differences to one candidate or a shortlist versus one holding. Mismatched periods and definitions stay unknown. Test replacing a fraction of only that holding under a reviewed dependency, with both linked and unlinked outcomes against a private limit. Open a pair to set a research priority. Only thresholds are saved when explicitly requested.

**Business evidence versus price.** In the opportunity comparison, apply the same annual price change and two exit multiples across eligible candidates and the holding. Check each business against an optional EPS growth limit, inspect its filing, and solve the exit P/E that would require the same growth as the holding. A stale candidate or differing annual window stays out without removing other comparisons.

**Mixed results in Daily.** A due event with opposing challenge results now has one group question in the reading session. Open the exact evidence, inspect eligible pairs and set another test without completing the separate company reviews. A saved follow-up removes its unchanged pair. Corrections invalidate an old selection and can reopen the question.

**How the definition of a risk changed.** Compare two owner-selected descriptions of the same dependency across 1, 5 or 21 trading sessions. Complete position histories and closes separate price, quantity and membership effects. Departed stocks stay in the opening total. Descriptions saved after the relevant close are labeled retrospective. Earlier roles remain owner records, with current disclosures checked separately.

**Funding pressure across holdings.** In Business review → Compare annual cash and reinvestment, stress reported or owner-entered annual PP&E plans against one decline in operating cash. Compare all holdings or reviewed links. See which positive plan reaches break-even first, existing and new shortfalls, unknowns and their share of the whole stock portfolio. Missing closes suppress weights only.

**Would my alternative get past the next review?** In My quarterly expectations, Preview replays a checked change from an earlier quarter when only the alternative direction held. Match issuer, measure, quarter length, forecast timing and comparison window. See whether the same dollar change on the new baseline would cross the range or trigger a review. Optionally ask this Mac for a question using selected reported directions. The owner still locks the forecast.

**Sales still needed this fiscal year.** In Business review → Compare business results with the price, subtract verified consecutive quarters from this year's sales target under the saved operating plan and both exit P/Es. For longer plans, supply growth after this year. Test a remaining sales estimate against the required EPS and margin. Changed reporting definitions and gaps block the comparison.

**Why the shortlist changed.** In Financials, replay the latest priority for each selected candidate and holding. Test the earlier and current filing pair against both the last criteria saved before that priority and today's inputs. See which changes mattered and how each company moved. Earlier criteria are a reconstruction. Corrections, missing measures and incomplete periods cannot count as progress.

**Overlapping earnings shortfalls.** Test a temporary portfolio limit under one shared event. Find when companies first fall below both exit EPS targets together and when they recover. Inspect the sales and margins at a crossing. Including every unmodeled linked holding gives the upper exposure bound. Event size is measured on a 0.01 percentage point grid.

**Can the next quarter support the annual plan?** Compare a locked revenue forecast, its range, guidance recorded at lock and the latest owner transcription with each sales requirement. Earlier quarters need a separate later-sales assumption. Check when a revenue miss inside a range could escape the review rule. Withdrawals never supply a current amount and no fourth-quarter actual is inferred.

**Open forecast risks in Daily.** Check which linked tests could be met inside the locked range or at the point estimate without triggering a dollar review rule. Inspect a concrete amount, prior 10-Q and private reasoning, then reopen the saved event. Baselines must predate both locks. Missing forecasts and unsupported margins remain explicit. Prices gate weights independently.

**Did the rule catch the actual challenge?** Reopen a shared event and compare each verified result with the range and strict review threshold locked for that measure. A challenge without a rule is separate from an actual rule miss. Recall the outcome with the owner’s lesson when preparing a new estimate. Changed evidence suppresses the recalled outcome.

**Would a different rule have helped?** Before locking an estimate, replay its proposed review rule using the same dollar distance from each comparable earlier estimate. Compare challenges caught and missed, additional reviews and removed reviews. Inspect dated filings and reviewed lessons. Changed evidence invalidates a preview at lock.

**Does one candidate create another concentration?** In the shortlist, select multiple reviewed dependencies and test one shared exposure limit across all of them. The intersection shows which hypothetical sizes depend on unknown candidate links and which work under either assumption. Sizes use 0.01 percentage point steps of the reference holding. No allocation is selected or saved.

**Competing research priorities.** Keep an owner-written counterargument and a second, distinct filing test beside a watchlist decision. Only comparable measures where the other company was higher qualify. Later matched filings revisit both questions separately. Optional on-device selection can point to a dated comparison for review and cannot set or save the test.

**Can the event meet earnings and spending needs together?** Test the same exit sales against the two valuation requirements and a fixed annual PP&E budget at an owner-entered operating cash margin. See which constraint sets minimum sales, where cash coverage changes and how much stock value is exposed or unknown. Keep assumptions in the session.

**What happened after I kept or revised a view?** Trace each current judgment to the exact follow-up named at review. Compare repeated challenges and distinct company quarters, inspect both filing pairs, and open the relevant review. Recheck a follow-up when recalling the earlier decision. Changed tests and unverifiable evidence stay outside repeat counts.

**One replacement across 22 closes.** Test the same hypothetical exchange under each reviewed dependency. Fix fractional quantities at the checked latest close and revalue them on every aligned date. Inspect which dates and links constrain the common range and when a selected size first crossed a limit. Missing prices leave the latest comparison available.

**One demand change across companies.** Start from a saved event or reviewed business link. Enter the share of sales exposed and after-tax earnings per changed sales dollar for each company. Trace the common shock to sales, EPS, spending coverage and the stock weight below both targets. Solve for the demand each exit multiple requires, including zero and negative earnings effects, then replay later operating plans under the same assumptions.

**Which explanation fits both companies?** Paired investigations distinguish split results, misses outside both ranges and overlapping predictions. Inspect dated results, optionally ask this Mac for a question and lock new ranges on the same explanations and measures. Reopening compares the rounds only against verified prior evidence. Each company judgment stays independent.

**Does this estimate fit my explanation?** Preview a draft against the owner’s separately dated ranges for the same issuer, quarter and dollar definition. Inspect the distance to each range and recheck the comparison at lock. In a filing review, compare the first estimate, locked point, interval overlap and verified result. Later ranges are labeled retrospective. No operating margin is inferred from a dollar estimate.

**Can the same demand change work for every linked company?** With at least two complete demand and cash cases, solve the common range at one or both exit multiples. Compare earnings alone with earnings plus spending, identify opposing constraints and inspect the smallest gap left when a single requirement is set aside. The range uses 0.01 percentage point steps and excludes missing inputs.

**Did management guidance change the comparison?** In Business review, inspect the guidance available when each revenue test was set, how midpoint and width changes affected overlap with competing predictions, and the eventual filing. Withdrawals interrupt the comparison. Late transcriptions cannot rewrite the starting range or the last range recorded before quarter end.

**Before quarter end.** Daily research now opens the exact investigation after a recorded change to guidance overlap, a withdrawal or a reissue. Individual and paired tests work without prices. A stale selection prompts a fresh comparison. Reading a question leaves each judgment untouched and a changed transcription can reopen it.

**Which earlier priorities changed?** In Financials, opt in after selecting one or more unheld companies. Compare each active pair against its own latest decision, including the separate counterargument. Distinguish newly met conditions, reversals, ties and unverified evidence. Inspect each company’s contribution to the gap and open the exact pair before its review date.

**What must the business deliver for my sales estimate?** In Financials, confirm the latest aligned dollar and activity measures. Test a locked next-quarter revenue range, matching measure guidance or a manual target. Separate other sales explicitly, vary volume and dollars per unit together, then see the gap and which activity guidance values could reach each target. These assumptions stay in the session.

**What could the second filing change?** Daily research can reopen a paired investigation after one verified 10-Q and before its review date. Inspect the first filing, check where the second company's locked point and range fall, and try a hypothetical result. The map separates exact shared endpoints from different parts of a forecast range. Stale or incomplete filing coverage cannot open it. A joint verdict still requires both filings.

**Revisit a demand shock at a different close.** In Business review, explicitly save the complete demand and optional spending assumptions for a named event. Replay them without retyping. Compare the original EPS gaps, time passing at the original price and current price requirements. Only the checked original quote can support the historical comparison. See coverage and which companies moved below both targets at current weights. The private history stores references and assumptions, with no quantities or raw prices.

**Keep a scenario through a plan review.** After a new filing or updated plan, check whether the same demand assumptions still apply to each business. Compare both cases at the same checked close, including changed spending coverage and separate effects from operations and valuation requirements. Keep only selected companies in a new private version linked to the original. Missing or changed original filings and incompatible exits prevent comparison.

**When did I keep a view that only the alternative range fit?** In Business review, revisit the judgments, exact predictions, filing sources and matching follow-ups. Unknowns stay separate. Choose an optional on-device question on dated results or use the manual challenge. In the next comparable investigation, test how far the same miss would fall outside the new range. A range disagreement alone cannot establish a mistake.

**Does the choice of holding change my research conclusion?** In Financials, opt in to compare a selected unheld business against every position. See which matched filing pairs meet your criteria and how much earnings growth each price requires under the same exit assumptions. Test the same hypothetical portfolio weight against reviewed dependencies, including unknown links and positions too small to supply that weight. Open any eligible pair without changing the portfolio.

**Which holdings moved around the first filing?** Open a shared test with a verified 10-Q. Review each linked stock at the first and fifth closes, compare exact dates with available funds and separate reporting, other linked and remaining stock contributions. Filings sharing the first close count together. Overlapping windows are identified. Missing or changed position evidence withholds affected portfolio intervals.

**Which reports need preparation together?** Earnings exposure groups scheduled first closes across five trading sessions, highlights missing forecasts and missing dollar rules against the full stock portfolio, and separates unknown times. Open the matching shared question, start an eligible forecast using the entered period end or stress the whole group. A missing close hides weights without hiding dates.

**Did my replacement test miss the original warning?** In judgment history and forecast recall, compare both conditions on the same later filing using baselines available at the decision. Inspect which triggered, open the source filings and revisit the saved follow-up. Keep changed tests out of repeat counts.

**What sales paths support this enterprise value?** In Annual revenue DCF enter an assumed EV and hold each case’s cash flow margin fixed. Compare required sales growth with your input, inspect applied annual rates and year-one and exit sales. Verify each path in the forward model. Multiple solutions, equivalent input ranges and unreachable targets stay distinct.

**Why did the required sales growth change?** In valuation history choose two saves and one hypothetical EV. Separate reported revenue, margin, discount and terminal rates, and forecast years. Select among distinct paths before comparing required compound growth with your assumptions. If a step is unreachable the individual sales paths remain visible without a breakdown.

**Can two investigations fit the same results?** Open a saved investigation and choose another with identical companies, dates and measures in common. Inspect all four combinations for overlap or exact gaps, then compare verified filings. Optionally ask this Mac for a question grounded in those shared results. Original judgments stay unchanged.

**Did the business advantage last?** Apply your criteria to as many as three matched consecutive periods, either across a shortlist or against each holding. See which companies newly meet or miss your criteria, which side drove the change and where each gap was smallest. Repeated annual figures keep the date of the filing that supplied them. Missing quarters interrupt the comparison.

**What if two demand shocks overlap?** Combine two distinct saved events at one checked close. Compare each alone with both orders at the minimum and maximum possible sales overlap. See which holdings miss both earnings targets only together and how much portfolio weight faces spending shortfalls. Missing inputs and incompatible plans stay unknown. No combined record is saved.

**Can all linked investigations fit together?** Review a connected group, fix one explanation or require results already verified. See one possible combination, which choices are forced and the overlap for each figure. If no combination works, follow a sequence of conflicting ranges to the exact saved tests. Changes to evidence remove unverified constraints.

**Which amounts fit my linked explanations?** Forecast preview projects all compatible choices onto the figure being drafted. Compare the separate ranges and single endpoints before and after including other matching locked estimates. Preview again if an indirect investigation changes. A disagreement never changes the owner's amount.

**Would a consistent forecast have been closer?** Saved expectations reconstruct ranges and other locked points known strictly before each estimate. Compare the closest compatible amounts with the same verified 10-Q, preserving both choices when tied. Missing results never receive a score. Reopen the investigation and inspect the reasoning.

**Which assumptions conflict before quarter end?** Daily now groups impossible combinations of active predictions or locks into one reading question per connected group. Inspect the conflict, check whether relaxing one point could reconcile it and open the exact lock. New matching assumptions reopen a read question. Unrelated edits leave progress intact.

**Shared shortfalls after fund adjustment.** Stress test fits each holding to 63 earlier daily fund returns and checks the next 21 separately. Compare raw and gap correlations, trace shared misses to dated portfolio contributions and see which dates recur under both funds. A missing earlier session leaves shorter comparisons available.

**Watchlist performance on the same shortfall days.** Financials compares a single candidate or shortlist against sessions when holdings alone trailed their earlier fund fits. Replacing one holding at its prior weight for each independent day shows how the actual portfolio return and the gap to its fit can move in opposite directions.

**Forecast revision beyond guidance.** Preview the revenue implied by keeping the first dollar gap to management’s midpoint, then compare the first, carried and final estimates against the verified filing. The history excludes withdrawals and uncertain chronology. Saving rechecks the original inputs.

**Did the business deliver the DCF’s first year?** Valuation checks the last eligible pre-year-end model against the next original 10-K, even without a second DCF or peer set. It compares applied and reported sales, then reprices two hypothetical cash-flow paths at the original discount date. An amended or disputed sales base holds the affected comparison.

**How long must a sales surprise last?** Compare a one-year difference with a lasting change and solve the minimum or maximum persistence compatible with an assumed enterprise value. Reopen the thesis recorded before the DCF and optionally request an on-device question about the annual sales or comparable margin evidence. Edits stay temporary.

**Shared concerns and portfolio shortfalls.** In Stress test, compare reviewed links before and after saving them. Each day also shows whether both the linked group and portfolio still fell short without the largest linked drag. The combined group deduplicates stocks and starts at the latest selected save.

**Quarterly progress against a saved DCF.** Business review adds consecutive verified sales since the annual base and shows which filings already existed at model save. Compare the next quarter’s locked estimate and guidance with the remaining target, identify misses outside the review rule and reprice both endpoints at the original terms. Any later period requires an explicit sales assumption.

**Research priority history.** Financials now replays each candidate and holding decision up to its next save. It shows when the owner switched focus, which conditions changed on fresh filing pairs and when later evidence cannot be assigned. A separate price timeline uses exact matched closes and filing acceptance times.

**Common valuation sensitivity.** Apply a single increase in discount rates and cut to terminal growth across verified positive-cash-flow DCFs. Inspect the first whole basis point that reaches a chosen EV decline, separate discount and terminal effects, and see flagged and unmeasured stock weights in the full portfolio.

**Where business and financing risks overlap.** Valuation can now intersect a rate stress with reviewed business assumptions, keeping unmeasured holdings and unlinked stocks visible. Inspect which linked, flagged names also trailed their earlier fund fits on each portfolio shortfall day. This applies today’s classification retrospectively.

**Shared thesis conditions.** Thesis groups independently written break conditions across confirmed holdings and shows the stock weight covered and met. Matched original filing windows and reporting definitions enable pair review. The optional on-device question uses only two labeled results and two owner explanations.

**Daily thesis review.** A met condition now opens one research question across all holdings sharing it. Comparable opposing results come first. Each question reopens when its underlying evidence changes, and a routine filing refresh leaves reading progress intact.

**Cash margin recovery and lesson replay.** Valuation shows the latest modeled year in which stronger cash margins could offset a permanent sales cut and financing changes at an owner-set limit. Forecast feedback and the next comparable draft replay half of each separately recorded revision to distinguish overshooting from moving in the wrong direction.

**Recovery versus reported sales.** Valuation separates the saved plan, stressed sales and the break-even year for each margin start. Original consecutive 10-Qs reduce each remaining target. The next-quarter estimate and guidance show which shortfalls could escape the owner’s review rule.

**One question across holdings.** Business review checks one or two historical directions across current holdings, separates matches, exceptions and missing evidence by stock weight, and shows the original 10-Qs. Compare wording with active thesis conditions or select results for an optional on-device challenge.

**Follow a business question.** Save a private comparison and reopen exact changes from Daily research. New quarters, changed evidence, missing coverage and membership changes are shown separately. Replacing a comparison or stopping requires an explicit action. Raw wording, explanations and amounts stay out of this history.

**Watchlist alternatives for a followed question.** Business review checks selected unheld companies without adding them to the comparison history. Compare matching results at exact filing dates and definitions, then test the effect of reallocating a hypothetical portion while retaining the full stock denominator. A new original 10-Q also remains visible when a comparator is missing.

**Business pattern history.** A question now checks successive quarterly results, explains the direction that changed, and tests a second comparison period. Portfolio weights distinguish repeated findings, reversals and unknowns. Gaps and basis changes end a run.

**Operating evidence before estimates.** Forecast history pairs errors with comparable adjacent operating observations known at lock. Later corrections are shown separately. A new preview recalls earlier misses at the same measurement lag and direction, then checks the source evidence again at confirmation.

**Linked filing order.** A business question now traces which company filed first, when the owner saved each shared link and where the other company's results differed. Only aligned original 10-Qs count. Simultaneous filings have no implied order.

**Sales surprises across holdings.** For linked companies with aligned original filings, replay half or all of the first company’s growth surprise against the second locked forecast. Inspect whether errors repeated, reversed or overshot. Require both baselines before the locks and the links before either result.

**Two holdings for a candidate.** Across every pair, show which splits of a hypothetical candidate weight meet all selected exposure limits. Separate unknown link scenarios and each business test. Inspect the binding dependencies or try an exact split without changing positions.

**Decisions without a follow-up.** In Business review, ask which explanations you kept face a new or repeated challenge. Recheck both original filings, require the current baseline at the decision date and preserve the original direction. An optional local comparison uses two visible observations and explanations, excluding private review notes.

**One sales path across two valuations.** Business review reconciles the latest verified DCF and earlier earnings plan to the identical annual filing and direct quarters. Check which sales target binds, the remaining amount for each exit multiple and stock weight by shortfall. Try one remaining sales figure against both models.

**Operating cash required at exit.** Try explicit net fixed investment and after-tax interest against both valuation margins. Compare the required operating cash with two reported annual margins on the same sales basis, isolating conflicting evidence and keeping private scenarios temporary.

**Daily challenges to kept explanations.** Changed evidence for a continuing holding can bring an earlier explanation to the front of the reading list. The existing question opens the exact judgment after rechecking it. Private reasons remain in the detail and a changed decision invalidates the shortcut.

**From retrospective challenge to new test.** Reuse or revise competing explanations, select a future period with a checked baseline and optionally commit distinct ranges. An explicit review rechecks the decision, original result, current answer and future comparison quarter under the journal lock. A separate dated investigation preserves the original judgment.

**Review gaps between explanations.** Forecast preview isolates the exact amounts that fit only an alternative and escape the chosen review rule. Check if one threshold can separate all alternatives from every original range. Inspect whether a verified filing reached the gap afterward.

**Unflagged sales outcomes at portfolio scale.** Check the alternative-only portions of upcoming sales ranges against the DCF year-one target and both earnings hurdles. Exact boundaries preserve strict review rules. Holdings count once at the worst simultaneous gap, with unknowns separate and no inferred later sales.

**A watchlist alternative under the same earnings shock.** Select an unheld business and compare its checked annual EPS, exit requirements and personal business criteria. Test whether a fixed hypothetical weight could improve or worsen exposure over every unflagged interval. Treat the shared earnings response as an explicit scenario and leave candidate cash flow risk unknown.

**Earnings and dependency limits together.** For a candidate under a shared earnings shock, check one hypothetical portion against every alternative interval, exit multiple and reviewed dependency. The result isolates sizes that require unknown links to be absent and shows why limits conflict.

**Next check from the business overview.** Open a specific holding’s missing operating result, evidence comparison, reinvestment review or filing check in one step. The same company stays in focus for valuation scenarios. Changed filings or private readings invalidate an old shortcut.

**How a decision evolved.** Follow linked judgments from an investigation back to its earliest active test. Separate a test set at review from a later reopening. Replay the first condition on each comparable filing and inspect disagreements without bridging a replaced or disputed decision.

**Preview condition changes.** Before approving a different challenge, see which future amounts would trigger only one test, both or neither. When range predictions are present, flag lost warnings that would fit only the alternative. Recheck both baselines on save and withhold the overlay across unlike measures.

**Stress assumptions before locking a forecast.** A linked counterexample shows how several companies could support only the alternative while the matching review thresholds stay quiet. Missing rules remain visible. Optionally lock a probability with a forecast range, compare it with verified results and recall comparable misses on the next draft. Under a shared demand change, a temporary watchlist substitution now shows which company misses both earnings targets first and how much stock weight is exposed across the event.

**Recover release wording from a verified lesson.** In post-earnings review, use earlier reasoning, the recorded lesson or a temporary search to find terms absent from the current explanations. Inspect opposing dated excerpts, then add chosen passages to the existing review. Only the current explanations and selected evidence can reach the on-device picker. Search words alone do not determine agreement.

**Question both explanations on the same evidence.** After a first selection or abstention, optionally ask the Mac to challenge the alternative on exactly those eligible excerpts. Compare each pick with the stated direction, trace disagreements and see when one passage or source serves both arguments. A changed selection or evidence record withdraws both readings.

**Which changes matter together?** In common DCF stress, combine sales, WACC and terminal growth across all eight scenarios. Identify sufficient triggers and reversals by company. Attribute EV changes and flagged stock weight across all six orders, without pooling enterprise values or counting overlapping reversals twice. Stale prices withhold weights.

**Demand limits and recurring reasoning.** With current reviewed links, enter the combined sales share exposed per holding and compare possible versus modeled breaches of an EV exposure limit. In saved forecasts, search original and alternative explanations, lesson applications and filing changes across current companies. Repetition requires comparable earlier forecasts whose results were already public before the next lock.

**Use a prior forecast when preparing another company’s estimate.** Preview comparable wording on either side of earlier forecasts, with original filing and review outcome. The save path rechecks the reasoning and evidence. In Daily research, inspect shared wording across overlapping open quarters. Start a shared test with the locked issuers, dates and measures, choose each role and condition explicitly, then reopen it for review. Overlap never establishes a common cause.

**Between two sales filings.** Test part, all or the opposite of one company’s growth surprise against another locked forecast. See which signed shares trigger the review rule or cross the forecast range. Daily research can open the comparison before the planned review and mark it changed after the second filing. Replays score only distinctly ordered, checked results. No new forecast or decision is saved.

**Test a lesson before using it again.** Replay linked sales estimates using only earlier completed, nonoverlapping filing pairs. Keep the locked estimate on ties. In Financials, compare a new watchlist question with similar earlier decisions, their counterarguments and the next verified review. A changed source withdraws the lesson and clears confirmation.

**Annual compensation sensitivity.** Compare both company-wide share-based compensation amounts from the same inspected 10-K. Test a hypothetical cost against cash after PP&E, trace the percentage that erases growth and check stock exposure. Missing or disputed figures stay separate from filed cash and saved valuations.

**Duration of a valuation assumption.** From annual compensation sensitivity, select only saved models where the assumed cost is incremental. Compare the effect on enterprise value after one year, through the explicit forecast and into the terminal period. Inspect the discounted cost by year and the share of all stocks crossing a chosen decline. Nonpositive continuing cash flows stay unpriced.

**A shorter Daily review and missed thesis warnings.** Choose a question budget and maximize distinct stock coverage, keeping changed evidence and overlapping holdings visible. Compare a pre-close revenue or income warning with the locked point, range and dollar rule on the same checked result. Open related questions as a reading plan or ask this Mac to challenge two saved explanations against the displayed comparisons. Only the selected explanations and lines enter the local request.

**Before the estimate and before a watchlist decision.** Forecast preview partitions the draft interval at the latest comparable thesis warning and proposed dollar threshold. Locking rechecks both the journal and reported baseline. For a watchlist candidate, test today's business criteria over up to three matched periods versus all holdings. Inspect the combinations of minimum gaps that can reach a chosen coverage target and trace the limiting reports. Incomplete comparisons cannot establish a passing threshold.

**Shared operating warnings.** Business review reconstructs overlapping tests in original filing order. One pending dollar value per holding now bounds how much of the portfolio can trigger shared warnings together. Compare full locked ranges with outcomes that leave all pending dollar rules quiet, inspect the inputs and reopen each test. Missing evidence holds back joint figures.

**Opportunity comparisons and linked forecasts.** Financials tests whether a candidate passed because the holding weakened, showing verified misses even with partial history. Daily uses locked confidence estimates to bound how often multiple forecast ranges could miss together under different dependence patterns. Business review checks actual misses and dollar rules against the same group after filing.

**From shared results to a decision.** Daily flags linked misses and operating warnings that slipped past quiet or absent dollar rules as soon as two results verify, even before a scheduled review. Open the original test, compare two forecast bands and ask the Mac to select a question about a dated result. Only the owner can record the lesson. Restore verification reopens research histories and checks links to original judgments.

**Daily company brief.** Start with one holding, see the exact questions it shares with others and include their individual questions if useful. A relevant evidence change retires the open brief. Financials compares recurring range misses on identical windows, with separate outcomes for contrary errors and quiet dollar rules. Valuation can work backwards from a desired stock weight and model decline to the minimum joint WACC and terminal growth shocks.

**Learning from estimate changes.** Compare the first, halfway and final amounts across the stated range, then inspect the actual difference after filing. Separate cases where a new quarterly report arrived between saves. In My quarterly expectations, replay an earlier estimate with the final answer hidden, challenge two explanations against earlier reports on device by request, then reveal the result. Practice answers stay out of accuracy history.

**Portfolio comparisons through time.** For a candidate funded from two holdings, check every selected exposure limit across 22 matched closes and see breaches added or cleared by a given split. Reapply one financing shock to DCFs saved by a common cutoff and to current models on the same annual filing. Compare current stock weight newly flagged or cleared, and separate changes in the rate pair from changes in projected cash flows.

**After an interim sales surprise.** Business review compares the last eligible DCF before the latest 10-Q with the latest same-filing model across holdings. Where a later save is missing, show the unchanged target as a hypothetical. Reconcile the annual sales change with exact pre-existing quarterly estimates, check the original filings and inspect journal entries recorded between saves. Missing estimates or a target already exceeded stay separate from a change in remaining requirements.

**When the annual target needs several beats.** Compare complete remaining sales forecasts with the DCF, trace the largest shortfall that could escape existing rules, and optionally question a prior explanation against reported sales on this Mac. Across matching calendars find the lowest possible peak concentration of above-estimate quarters, checking overlapping business links once per holding. Daily opens the original comparison if even all open upper bounds fall short. A changed filing, model or range invalidates the link.

**Guidance and watchlist checks.** Check whether personal and management ranges admit a common sales path to the DCF. When the original ranges did not overlap, compare the result with both and keep later guidance changes separate. In candidate comparisons, find the rate shocks that would change the share of stock value in flagged DCFs. Keep missing model exposure uncertain and use the same assumptions on both sides.

**Cash quality and forecast learning.** Follow a question about operating margin versus cash after PP&E across direct quarters, including changes in operating cash and spending per dollar of sales. For separately saved estimates, replay how earlier revision sizes fared on later filings. Use original comparable results public before each final save, with ties and sparse histories explicit. Optional Mac questions see selected earlier observations and the two displayed explanations.

**Interim cash and valuation.** Business review compares directly reported cumulative cash after PP&E and stock exposure to the owner’s spending limit. In DCF progress, align cumulative cash to the complete sequence of quarterly sales. Require the owner’s FCFF reconciliation and remaining margin before repricing temporary and persistent changes. Unchecked companies stay visible in stock coverage.

**Repeated exposure or repeated evidence?** Compare investment spending on two matched cumulative windows for a holding and a watchlist candidate. Compare followed questions in Business review, inspect repeated and mutually exclusive conditions, and see verified exposure with and without reused measures. A private challenge sees each selected measure once per window.

**From business evidence to valuation.** Compare consecutive groups of matching questions using today’s basket. Apply an owner-entered sales change only to companies matching distinct tests, alongside a shared WACC change. Earlier filings require explicit inclusion. In both rate and conditional scenarios, an exposure limit identifies which missing results can change the conclusion and the fewest checks that could settle it.

**Saved criteria through the next release.** In Financials, the shortlist now follows each company pair under the filter saved before either initial report, separates the effect of today's criteria, and identifies the measures that passed or lapsed. Overlapping releases and missing evidence stay visible. Company selection is retrospective and historical ownership and exposure are never inferred.

**From recurring price gaps to a shared test.** Stress test now shows which pairs repeatedly fell short of their own earlier fund fits and whether the same days appear against both benchmarks. Inspect gaps at and outside checked SEC filing windows, including timing uncertainty. A matching topic can open Financials after rechecking prices, disclosures and saved links. The owner supplies the relationship and disproof tests.

**Investigate a recurring pair.** A current shared test opens the saved explanation and each company's own disproof condition in Stress test. Compare joint gaps before and after the two checked results, with optional local questioning restricted to the two operating comparisons and owner-selected explanations. In Financials compare which recurring pairs a one-day candidate substitution would remove or introduce across matching sessions and funds.

**Recurring pair changes and dated valuation.** Daily research opens a newly recurring pair across both fund fits when a shared disclosure topic lacks a current business test. Stress test separates the frequency, weight and depth of joint gaps at current and opening quantities. Valuation replays a common financing shock using only the last saved DCF before each session, with later corrections still able to block comparisons.

**Five sessions after a shared test.** Daily reopens the exact saved version when a pair had recurring gaps before the save under both funds, even when the pattern disappeared. The check uses a fixed 63-return fit, excludes the session spanning the save and needs fresh owner review. It is available only while the original closes are retained.

**Returning to a price observation after a filing.** An owner can save a private interpretation of the fixed five-session comparison. Daily opens the original pair and the first checked quarterly results after the note, even after prices expire. Financials keeps observations on each side of the note separate and can challenge one side on this Mac by request. A later publication does not prove a business cause.

**Forecast warnings and capital structure.** A prior pair observation can test a draft’s dollar rule and be revisited against a later verified result. In Valuation, explicit claims, extra assets and common shares bridge the same financing shock to a hypothetical common residual. Compare a revised capital structure at the same date and solve for the margin needed to preserve the original per-share amount. The share count is company-wide and never comes from personal positions. Quotes supply portfolio weights only.

**Revisiting capital assumptions.** Save a dated basis against the exact annual DCF. Daily reopens it on a changed model and leaves replacement inputs blank. Verified versions can separate annual sales, other model assumptions, extra assets, claims and share-count effects at the saved and stressed rates. Shared demand stress compares the portfolio limits for enterprise value and common equity with unmeasured holdings visible.

**Annual sales timing and decision review.** Compare each holding’s cumulative share of the DCF sales target with the same direct quarters last year. Inspect the gap by quarter, test the next dated range and review rule, and see the stock weight still missing a comparison. At the next 10-K, score retained sales paths separately from the effect of substituting new quarterly results. The financing review also separates changes in stock weights, operating value and capital assumptions.

**From a forecast error to today’s portfolio.** Check the first and last cash estimates against the next annual statement, with an explicit adjustment to cash after PP&E. See whether a sales improvement concealed a worse margin estimate. Replay each holding’s last growth surprise on the next saved model, compare temporary and lasting effects on enterprise value, and count unmeasured stock weight separately. The replay stops if filed sales already exceed either path.

**Shared exposure and new evidence.** Inspect the persistence needed for linked sales errors to move enterprise value and common equity past the same review threshold. Reuse only matching capital assumptions. Compare the year-to-date reading with the direct quarters accepted after the new model save. The optional Mac question can compare those observations against reasoning available before either model.

**Watchlist follow-up.** Compare an unheld company with a holding’s earlier DCF growth requirement across identical fiscal years. Check the margin trade-off and reviewed dependencies, then trace whether the advantage persisted, reversed or returned in subsequent matched direct quarters. The optional Mac challenge uses the displayed post-annual comparisons and two owner explanations.

**Research priorities between decisions.** Daily Research can reopen an annual question on two new quarterly filings without consuming its due date. In the pair history, follow the original and competing tests across three verified reporting periods. A condition can appear and clear, or lapse and return. Read the interim sources and optionally question the saved explanations on this Mac. Neither an interim result nor the model rewrites a decision.

**Shared risk and earnings review.** Compare valuation stress with sales accepted after both the model and each selected link. Review overlapping holdings once at the later applicable link date. Find the exact sales interval that could be nearer a repeat shortfall while inside both forecasts and outside the locked review rule. Recheck reported sales against the guidance recorded at lock and before quarter end. A later model or transcription cannot supply earlier knowledge. The optional Mac challenge uses only reported sales and the two editable explanations.

**From preview to the next reported result.** A quarterly sales draft shows which amounts inside the owner range and recorded guidance would favor a repeated shortfall without meeting the proposed review rule. Saving a preview rechecks the supporting model and filings. Daily Research can reopen the latest in-range miss against the last model available before lock. For reviewed links, consecutive reports separate repeated signals from changed coverage and let the owner challenge diverging results on this Mac.

**Forecast accuracy against the model at lock.** Valuation compares the owner’s sales estimate and the amount implied by last year’s quarterly sales share using the last verified DCF saved before the lock. The score uses absolute error in year-over-year growth points. Later models can change which was closer, but never the earlier score. Daily Research also separates pre-close revisions, changes in the filing delay and changes after acceptance.

**Forecast learning across linked holdings.** In Valuation, select current business assumptions and compare consecutive matched quarters. Check which estimates were high or low twice and whether they still reduced the mean absolute growth error against the annual models available at lock. Repeated links count once using the later applicable save. Missing, incompatible and one-quarter records stay outside repeated-error counts.

**Completed-year forecast review.** In Valuation switch to the latest completed 10-K. Trace each eligible sales forecast to the last model saved before lock, both original annual filings and the matched 10-Qs. Recheck the prior sales figure in the closing filing and all three direct reports in each year. A later model can illustrate hindsight but never changes the score. Missing or disputed quarters withhold that comparison.

**When errors cancel.** In the completed-year comparison replay one quarterly lock or combine locks made against the same annual model before any selected result. Keep all other sales fixed. Separate the reduction in absolute quarterly errors from the change in offsetting errors. Check for contradictory copies of the same quarterly filing even when the document path changed.

**Model memory in a sales draft.** Preview the next direct quarter to recall the same quarter from the completed year. Compare the draft with the current model mix and see the first whole cent that would beat it. Check whether the prior annual replay benefited only from offsetting errors. Saving rechecks the models, the original filings and the owner’s draft.

**Open estimates across the portfolio.** In Valuation choose Open forecasts and an exact fiscal window. Compare each lock with its own earlier annual model. See direction, the sales needed to beat the model and whether the review rule would trigger at the model amount. Reviewed links use the later applicable save for overlaps. A missing prior forecast leaves repeat history unknown while keeping the current comparison available.

**Challenge a shared forecast.** For two forecasts on the same side of their models under one reviewed business link, replay the last year-over-year growth rate for the same quarter. Compare the change each estimate needs. The optional on-device question uses the four visible dated sales facts and two editable explanations. It receives no other portfolio context.

**Reporting window.** As 10-Qs arrive, compare locked estimates to the pre-lock models for one fiscal window. Separate filed, checked pending and unscored names. Show how many outcomes could change the lead on the covered stocks. Apply the same test to reviewed links and count current weights once across overlaps.

**Daily reporting handoff.** A checked first result and a newer pending filing check for the same fiscal window open the comparison directly from Daily Research and the guided session. Recheck the portfolio, models and locks on opening. A fresh timestamp alone does not create a new reading assignment. When the outstanding report arrives the old shortcut expires.

**Valuation after a 10-Q.** Open Reporting window in Valuation to compare filed sales with the locked estimate and the model’s quarterly mix. See the enterprise value effect if only year one changes or the sales difference persists. Check the regular closes around SEC acceptance independently. Reviewed links flag opposing directions and missing evidence without adding returns from different dates.

**Per-share filing comparison.** Reporting window can hold the exact pre-lock capital assumptions fixed, vary the persistence of a sales difference and show where a price move falls relative to both scenarios. A changed basis requires fresh review. Unsupported share counts, splits or nonpositive residuals withhold the comparison.

**Saved revisions around a 10-Q.** Trace the model at lock, the final pre-filing save and the first subsequent DCF with the actual filing. Separate a temporary or lasting sales case from other changes, replay the saved inputs and revisit the dated journal. Missing, ambiguous and outdated saves stay unscored.

**Did the revision help?** Latest completed 10-K isolates the sales still unreported after each filing. Compare the first later DCF against an unchanged remainder under both the model mix and the locked estimate. Trace the original filings, recall the earlier thesis and optionally challenge two explanations on the Mac using just the displayed observations.

**Shared valuation inputs.** Compare changes across the reporting window or reviewed business links. Switch one input first and last, see the exposure moving together and check which moves disappear if that input is held fixed. Both saves must verify earlier reported quarters. A missing close removes weights without hiding the model test.

**Operating risk in a watchlist comparison.** Lower growth in every applied forecast year or rerun the entered assumption. Trace both paths when a lower entry raises value. Compare FCFF margin stress, solve for the candidate margin that would match each holding’s EV change, and show full-basket weight ranges with unmeasured holdings kept unknown.

**Before the next filing.** A draft and its open forecast reuse last year’s immediate DCF revision when both quarters match. Compare the unchanged remainder with the same percentage revision, including the exact whole-cent hurdle for improvement. A changed supporting model requires a new preview.

**Interim revision check.** Compare the first revised DCF with both unchanged remainders on subsequently accepted 10-Qs only. The same seasonal share applies to all three. Trace reversals between quarters and compare exposure across reviewed dependencies. The annual outcome remains open.

**Direct follow-up from Daily Research.** A weaker interim outcome or disagreeing quarters reopen the dated sales comparison in one step. Guided review carries only names and evidence fingerprints. A refreshed sheet invalidates navigation without manufacturing a new outcome, and a changed filing or model requires reopening.

**Timing or lasting improvement?** For two subsequent reports, decompose the change in total error into individual accuracy and offsetting misses. Find the smallest whole-cent timing shift that reverses a result without changing sales totals. Optionally challenge the original explanation against only the displayed sales facts on this Mac.

**Aligned follow-up.** Compare changes against the same current and prior periods, excluding revisions that could have seen the first peer result. Compare individual and cumulative accuracy together. A partial stock basket keeps its original weights and lists the uncovered holdings.

**Reporting readiness in Overview.** See each confirmed holding’s latest verified annual model, forecast dates and closed-quarter status even without prices. Open the selected reported, pending or upcoming comparison directly, or move to that company’s forecast and valuation workflows. Changed evidence expires a previous shortcut.

**Before saving a revision.** In the latest 10-Q comparison, keep remaining sales unchanged under either prior assumption or enter a new amount. Reproduce the growth inputs on both sides of WACC, show nearby feasible sales when no exact input exists and compare final cash flows and EV without saving anything.

**Growth and cash requirements.** Compare remaining sales against reported growth on the exact year-ago quarters. Keep first-year cash fixed and test each later path at the observed growth rate. Solve the FCFF margin needed to preserve each valuation and withhold unsupported rates.

**Filing decision review.** Open a reported holding from Overview to compare the filed figure against the original estimate, range, DCF allocation and dated guidance alongside the owner’s review rule. A later transcription or withdrawal remains separate. Switching company changes the evidence and valuation preview together.

**Review conditions across holdings.** Open forecasts and Reporting window show the sales amounts where a locked estimate would beat the DCF mix and every point in the original guidance range. Compare those amounts with the review rule and any verified result. Unscored names stay visible in each group.

**Forecast sensitivity.** Current and completed-year sales comparisons measure error against the DCF, midpoint and both extremes of attainable error inside the original guidance. Keep the same quarters for each comparison, remove each forecast or holding in turn and trace a change back to its lock and filing.

**Quarterly sales and review coverage.** Stress the same percentage reduction in unreported forecasts. Hold verified filings fixed, adjust how long a sales change lasts and see the full intervals where a modeled enterprise value decline reaches a threshold without triggering review. Missing rules, unmeasured names and quiet rules stay separate.

**First sales estimate.** Before locking a forecast, compare the draft, guidance, model mix and prior quarter a year earlier. Show the remaining sales and growth each requires, temporary and lasting valuation changes, and outcomes that require faster growth while the proposed review stays quiet. A changed model or guidance history requires a fresh preview.

**When sales and profit disagree.** In the filing valuation review, compare reported operating income with both sales forecasts at last year’s operating margin. Separate sales and margin effects, see shared exposure and challenge the original explanation using only two dated facts and two editable explanations on the Mac.

**Growth and cash conversion.** Annual reinvestment compares incremental operating profit and cash after PP&E per additional sales dollar, then reconciles the cash change and any shortfall against the prior cash margin. Retained or inspected contradictions affect only the inputs they dispute. Flat or falling sales retain dollar effects without a growth ratio.

**Interim cash conversion.** In the cumulative investment view, compare directly filed cash with the sum of sales and operating profit from all direct quarters spanning those dates. Trace both windows to the source 10-Qs. A gap removes the comparison without hiding verified cash.

**Watchlist cash conversion.** Compare cash retained per additional dollar of sales only on identical direct-quarter and cumulative cash windows. Split the gap into operating cash and spending, show which holdings a candidate leads only because of spending, and measure the dollar change that would erase that lead. No hypothetical transfer is required.

**Overview review order.** Inspect the latest closed forecast for each holding. Triggered owner rules come first, followed by opposing sales and operating profit results even when the rule stayed quiet. Show the weight of flagged names once across differing dates. An earlier pending check expires when another report in its window is newer.

**Operating results after the forecast.** In the reporting window and current or completed sales comparisons, follow later direct quarters using each quarter’s own prior-year margin. Separate sales and margin changes in dollars and check whether cumulative margin effects offset the initial gap. Stop at the first unmatched comparison.

**Profit required before and after a report.** In later quarters compare the operating margin needed to match last year’s quarter and to catch up for the year to date. Trace the current shortfall to its first quarter. Reuse the same pre-lock inputs when actual sales and profit arrive. A missing earlier comparison withholds the test.

**Shared profit challenge.** When two linked companies beat or miss both sales benchmarks together but their profit results diverge, apply each observed margin change to both companies and identify the common change needed to clear both benchmarks. Require one reviewed link before both estimates and both locks before the first filing. The Mac can question the four displayed operating statements on request.

**Test the next margin comparison.** Follow a linked gap across consecutive paired 10-Qs. Set two independent challenges for the next shared quarter and optionally predict ranges for both explanations. Flag a range that would always trigger its own challenge. Recheck the links, locks and filings on save. Reopen in Business review with the original evidence and prior-year baselines.

**Profit under competing explanations.** In Financials, a sales draft and matching peer locks show whether distinct margin ranges can imply the same operating profit even without triggering a sales rule. Recheck the inputs before locking. In Business review follow the ranges from the first estimate to the filing. Separate sales and margin effects against each midpoint without inferring a margin from sales.

**From first to second filing.** A paired year-over-year margin test can apply the first reporter’s change to the other company’s own prior margin and locked sales. Compare with a flat margin and check the sales rule. After the second 10-Q, show each operating profit miss and separate the sales and margin effects. Ambiguous release order withholds the replay.

**Manual comparison baseline.** On four additional fictional cases the manual check surfaced a dated passage once, missed two paraphrases and left the unrelated case unmarked. The [AI evaluation](#ai-contract-and-evaluation) still needs a model-ready Mac.

**Competitive review, December 27, 2026.** [Simply Wall St](https://support.simplywall.st/hc/en-us/articles/13416018054415-Getting-Started-with-Narratives) connects narratives to fair value. [TIKR](https://www.tikr.com/) lets investors adjust assumptions and test valuation scenarios. [Quartr](https://quartr.com/features) searches company transcripts and [Koyfin](https://www.koyfin.com/help/portfolio-exposures/) breaks down portfolio exposures. The priority here is to show how a new result bears on a specific prior decision. Can the owner reopen the exact assumption, see why several holdings need attention and check whether revising an estimate helped?

#### Build order and acceptance

**Available locally** in [Portfolio review](../SELF_SERVICE_COMPANY_RESEARCH.md#portfolio-review) are the income breakdown, locked reasoning, four direct quarters beside operating questions and saved earnings requirements with attribution across annual filings. A new estimate recalls confirmed assessments and checks recent errors against the original reasons. The earnings challenge compares each surprise with the prior year and ranks dated notes for competing explanations. Forecast history groups changes by the lesson the owner used. Corrected operating readings can be checked against the original test while only the latest evidence counts for review. An optional on-device passage selector sits beside the manual earnings check.

**Thesis review** now dates the active condition against each filed quarter. Daily research opens one review per holding for matching passages, comparable original 10-Qs or both. Simple year-over-year tests of revenue, operating margin and net income work without an estimate or release note. The reviewer decides how to interpret the results. A changed filing, journal revision or position sheet invalidates the earlier prompt.

Stress tests separate price and quantity effects on the same hypothetical moves over 21 sessions. Complete scenarios also identify when the largest holding or leading pair crosses a saved concentration limit as the moves grow. The private release and recovery checks below remain separate.

**Management execution** keeps quarterly US GAAP revenue guidance separate from private operating measures. Financials compares range width and midpoint error across four closed quarters. It identifies the quarters that moved into or out of range even when the hit rate stayed the same. Identical opening and closing bounds count toward range accuracy and stay out of revision scores. Post-earnings applies the same rule to the range on file at forecast lock and the latest eligible update. Financials and Post-earnings review flag two consecutive readings above or below first or latest targets. Comparisons require matching definitions, units, timing and comparable periods.

Forecast previews recall the relative width and coverage of earlier personal and management ranges. Post-earnings identifies personal and management revenue shortfalls when the same filing has a later checked close requiring faster annual EPS growth at both saved exit multiples. Corrected operating readings can change guidance outcomes or a two-quarter pattern. Reviews explain those changes while preserving the original forecast record.

**Guidance and valuation timing** compares the guidance recorded before the forecast, the valuation and SEC acceptance. When both exit multiples require faster EPS growth, review portfolio exposure to lower guidance separately from withdrawals. Both bounds must fall across an uninterrupted history published after the valuation save day and recorded before quarter end. Each holding counts once, even across multiple reviewed links. The comparison keeps all stocks in the weight denominator.

**Operating assumptions** link a quarterly estimate to a specific target version. The preview and earnings review compare required and actual changes from the reading available before each lock. Daily research counts missed private conditions once per holding. Forecast history separates missed tests from financial range errors and the owner’s judgment. A correction to the underlying evidence reopens the review even when the amount is unchanged. When several corrections arrive, the review traces back to the exact reading in the saved assessment if it can be verified.

**Operating plans and valuation** compare the earnings implied by saved sales, margins and diluted shares with the original and updated requirements at both exit multiples. When a new 10-K arrives, compare EPS at the pace of sales and operating income, then check the unexplained gap to diluted EPS. An inspected annual share count can test both updated targets at fixed planned earnings before exit. Company and portfolio reviews show the sales or margin each target would require if that count persisted. Valuation shows the weight of holdings falling short. Replaying consecutive plans on the same current evidence separates operating revisions from changes to the target. Check which EPS shortfalls disappeared only because the target fell, and which changes in sales, margin or dilution offset one another. Post-earnings review flags in-range quarters alongside longer-term shortfalls, using only the selected filings and eligible plans. If a 10-Q arrived between the latest two plans, replay that revision separately from the pre-filing checks used in Daily research.

**Forecast feedback** starts in the draft with the result needed to beat last year’s amount. Once the new quarter is verified, history and Post-earnings show when the forecast got the direction right but overestimated the change by enough to lose that comparison. History and the next comparable draft distinguish dollar misses from percentage misses and bring together opposing judgments tied to the same thesis revision and filing.

| Order | What the owner should be able to do | First deliverable and acceptance |
| --- | --- | --- |
| 1. Explain a miss | See how sales can beat a personal estimate while profit falls short. Check whether offsetting sales and margin changes hid a miss. | Split the income difference into revenue and margin effects. Require two matching estimates, positive revenues and one checked original quarter. Reconcile to the cent. Test reported sales and margin separately against the locked income range and rule. Only filed income scores the forecast. Keep valid individual comparisons when the split is unavailable. |
| 2. Revisit the original reason | Before a quarter ends, link an estimate to a specific thesis version, one competing explanation, a measurable test and a deadline. At results, compare the original view with what happened. | Make linking optional. Keep original assumptions immutable. Later edits cannot become earlier reasons. Old estimates without links say so. Opening or dismissing a prompt cannot record a decision. Test with a superseding thesis, a fourth-quarter gap and an amended report. |
| 3. Test business quality | Decide whether growth came with the economics the thesis requires. | Start with one business driver and one countermeasure per company. Show four periods when available, with units and fiscal boundaries. Separate reported results, management guidance and owner observations. Show gaps when a definition changes. A new holding can start with a general revenue and profitability question. |
| 4. Measure the valuation hurdle | Compare the operating path the owner believes with the earnings required at a dated price. Revisit it after a filing. | Show a range for two owner-entered exit multiples and one horizon. Preserve the original calculation on confirmation. Recompute at today's eligible close separately. Isolate a change in price, reported earnings, time remaining or assumptions. Verify that the original path still replays after a revision. |
| 5. Find shared assumptions | Follow one business change through several holdings, including cases where the effects may have opposite signs. | Suggest possible links from dated excerpts. The owner confirms each link, its role and what would disprove it. Show unique stock weight tied to the question only with full comparable prices and confirmed positions. Never equate that weight with loss. Test overlapping groups, a sold holding and a new issuer using an old ticker. |
| 6. Challenge the explanation | Ask an optional on-device assistant for the strongest contrary observation and one test that could distinguish two explanations. | Compare the draft with a deterministic question on the same material. Require valid dated references and a clear unknown state. A model outage leaves all five preceding stages usable. Reuse the existing preview and confirmation flow for owner decisions. |
| 7. Learn at the next estimate | See the last relevant accepted lesson while forming the next estimate. | Available locally. Compare verified errors before and after a revision and check whether a smaller error repeated a previous miss. Separate forecast timing, definitions and comparable periods. The owner can review prior filing timing and record a possible explanation or leave it unresolved. Do not infer ability from stock returns. |

#### First end-to-end example

Suppose the owner locked USD 100 million of revenue and USD 20 million of net income. The same quarter reports 110 million and 18 million. At the implied 20% margin, extra revenue accounts for +2 million. The change to a 16.36% margin accounts for −4 million. The two effects explain the −2 million difference arithmetically. They cannot identify the cause. The next question is whether a change in operating costs, taxes or another item explains the gap. If the owner has a prior cost assumption, bring it forward with its date.

Start with a manual competing explanation and a next-quarter test. Let the owner assess the business before revealing the event return within this review. Record a judgment only through explicit confirmation. On the next review, display what was known then next to the later result. An earlier estimate and a later explanation must stay distinguishable.

#### Company questions to try

Financials now preserves quarterly measures with the owner's definition, timing, unit, exact source wording and correction history. Changes require compatible fiscal intervals and an unchanged definition. Look at the original wording before attributing a change to business performance.

In a new forecast, compare the latest checked KPI with the dated thesis, even if the review threshold was never met. A matching shared review takes precedence. Changing the filing, rule or thesis while drafting requires another look. Try the draft condition on up to four earlier comparable readings without changing the original scores.

Across adjacent quarters on one thesis revision, compare both locked operating conditions on the later reading. Inspect the original targets, sources and when the earlier reading became available before attributing a change to the business. In Post-earnings, open the saved operating plans to see where a missed condition coincides with a plan below both EPS targets. Check the exit sales or margin needed at the higher multiple, keeping the other assumption and diluted shares fixed.

For a confirmed pair of quarterly flows, Financials and Post-earnings separate the change in total dollars into volume and dollars per unit. Both measures must cover the same fiscal intervals with positive activity counts. With positive dollar totals, compare actual activity growth with the growth needed to keep dollars flat at the later average. A corrected reading clears the comparison. After review, compare the corrected baseline with both inputs recorded before each forecast lock. Leave the reason for any forecast error open.

For two quarterly USD measures, the owner assigns revenue and profit and confirms they cover the same business. Both views separate the sales and margin effects. Post-earnings also checks whether a correction reverses the margin trend using the records available at each forecast lock. Private readings stay separate from filed company totals.

Both views now check for repeated increases in sales alongside lower margins or lower dollars per unit. For a quarter-end balance and a confirmed net flow, reconcile up to four consecutive quarters and flag repeated movement in opposite directions. Include the earlier sources, stop at a break in either series and leave the cause of any remainder open.

Use optional templates by business model. The examples are proposed tests, independent of the current portfolio. A keyword can find a passage but cannot establish a metric.

| Business | Primary question | Countermeasure or alternative explanation |
| --- | --- | --- |
| Vehicle and energy producer | Did higher deliveries accompany stronger vehicle economics? | Compare automotive gross margin excluding credits where defined. Keep the effect of energy mix and credit revenue separate. |
| Brokerage | Did customer funding strengthen even if transaction revenue rose? | Compare net deposits and funded customers with trading activity and net interest revenue. Distinguish asset appreciation from new deposits. |
| Search and cloud platform | Is growth converting to profit and cash during a capital spending increase? | Examine search growth, cloud operating margin and company cash generation. Company-wide spending alone cannot establish segment return on AI investment. |
| Data center supplier | Did expanding data center revenue come with stable economics? | Compare gross margin, inventory and customer concentration with demand. Distinguish company totals from segment margins. |

#### Valuation and portfolio design

For a profitable issuer, solve required terminal diluted EPS as dated close × (1 + owner annual price change) raised to elapsed years to the horizon, divided by the assumed exit P/E. Example with two full years, a USD 100 close, 10% annual price growth and a 20× exit multiple gives USD 6.05. Show how the answer changes at a second multiple. The result depends on the owner's assumptions, excludes distributions and provides no estimate of consensus.

Measure EPS growth from the verified annual base across the corresponding fiscal periods. Do not annualize one quarter. Hold the calculation for incompatible shares, splits, stale closes, losses or ambiguous filings. When a cash-flow model is more appropriate, use the existing enterprise-value scenario with explicit assumptions. Never treat a share price as enterprise value. Add revenue, margin and diluted share paths only once they reconcile with the per-share case.

**Annual sales since saving** keeps the original dollar goal visible across a verified sequence of 10-Ks. It compares compounded annual growth with the original plan and separates growth still required from the change implied by price and time. Each later filing must repeat the previous sales and operating income under matching definitions. Conflicting income holds only the margin comparison. Conflicting sales hold both comparisons. At the exact fiscal exit, an inspected company-wide diluted share count can isolate the denominator effect after substituting filed sales. The app leaves other earnings effects unresolved.

**Portfolio valuation** compares required annual EPS growth at both exit multiples against each holding's latest saved version. Filter the comparison to companies linked by current shared assumptions. Inspect each company's original test and the matching dated excerpts before confirming the selection. Count overlapping holdings once against the full portfolio and separate missing evidence from unchanged inputs. The comparison keeps each company's horizon and assumptions distinct. A shared business link cannot establish why an earnings requirement changed.

For each exit multiple, compare the EPS path with the sales growth originally required at the saved margin and diluted share count. Show where the two diverge and how fast sales would need to grow over the remaining periods. A company without an operating plan can still test the two EPS targets by extending the verified sales pace from its latest annual EPS. The original implied growth rate provides a separate comparison. Starting with the latest filed EPS, the app reconciles the exit gap to earnings progress, time left and price. Valuation and Post-earnings show the stock weight where a price change creates or removes the need for faster growth.

**Shared assumptions** can be saved even with price gaps, with a separate role and disproof test for each linked issuer. Without forecasts, a current assumption can still show which later filings reported changes in opposite directions. Comparisons between companies require matching fiscal intervals in both years. For an explicit yearly or sequential direction in revenue, net sales, operating margin or net income, compare the link’s own test with two original 10-Qs. The baseline must have been public before the link and the later quarter must end after it. Daily research distinguishes changed excerpts, missing matches and later notes that share wording with a test. Later release wording can agree with the test, contradict it or point in both directions. The owner can inspect every match and record an interpretation. This clears only that issuer's wording prompt for the reviewed passages and hypothesis version. Changed passages, sources or release details reopen it. Only a fresh review with verified closes enables current exposure and new price moves. The overlap view counts each holding once and supports a joint stress scenario. A separate comparison shows how overlapping holdings contributed to portfolio declines across two ten-session windows at fixed quantities. Neither view attributes a price move to a business event.

A later original filing can reopen the exact saved version when a linked company's verified KPI meets the owner's current rule. Daily research shows the company, reason and save time for each choice. A cleared prompt cannot redirect a selection to a different assumption. After review, compare the combined weight of companies meeting the rule with the other linked companies. Keep the review available even when prices cannot support weights.

**Forecast feedback** compares revenue estimates outside guidance with the nearest boundary recorded before lock. Inside the range, including either endpoint, the comparison uses the calculated midpoint. A draft shows the result needed to beat that reference and recalls earlier estimates on the same side. Post-earnings groups results by direction and timing across holdings, including a selected set of business links. Reopen the assumption, alternative or lesson behind an individual forecast. Review the absolute error by direction and timing across up to four comparable quarters. The results table separates confirmed assessments from open questions and holds previously assessed figures when the underlying result changes.

Drafts show when you repeated an earlier error after using the same verified lesson, including changes to reasoning or review rules without an amount revision. In Post-earnings, compare lessons and select a shared business assumption to see where multiple holdings repeated their own misses. Earlier quarters can differ. Check when the link was recorded and open each original filing before attributing a common cause. Overlapping holdings count once toward exposure.

When a lesson moves a revenue estimate into or out of guidance, preview the result needed to beat both the recalled amount and the boundary crossed. Post-earnings compares those three amounts with one verified result. Revisions crossing the entire range have a separate comparison against both bounds. A revision can improve on the earlier estimate and still be farther from reported revenue than the boundary. Guidance recorded at or after lock cannot change this comparison.

**Locked review conditions** let the owner specify a quarterly figure that would prompt another look and an optional review date. Daily research rechecks the filing, holding and original estimate before opening a locked result. Without a forecast, a verified decline in revenue or operating margin can still prompt review until the owner records a thesis or review covering the filing. The trigger leaves the thesis and assessment unchanged. Forecast history compares earlier and final amounts against the same reported result across quarters. Post-earnings also shows these comparisons across holdings, counts missing and unverified links separately, and lets the owner revisit a smaller error that repeated an earlier miss.

The first draft can test its review condition at the owner’s range endpoints and current management guidance. Later drafts replay verified range misses against the proposed estimate, range and condition. A change to a conflicting assessment during submission pauses the save. The passage challenger retains manual wording checks when a different comparison period or revenue definition rules out a filing comparison.

**Single-company thesis tests** appear in Daily research when an eligible note matches the active condition after its recording date and the latest review. The shortcut rechecks the issuer, filing receipt, position sheet, thesis, test and passages before opening them. The local search retains opposing wording even when the closest lexical match is neutral. The owner decides whether the evidence matters.

**Results across linked holdings** compare verified results with locked forecasts and show which holdings had lower revenue or margin while both valuation cases required faster earnings growth. Each holding uses its own fiscal dates and counts once against the full portfolio. Check when the links were recorded before interpreting a common miss. A change to a year-ago comparison also reopens the review.

**Shared exposure after position changes** compares opening and latest quantities over 22 matched closes. Trace daily gain and loss reversals to the reviewed combination of links for each stock. Investigate rising dependence on a shared assumption when the largest holding or top pair shrinks. Treat every former holding as potentially linked before concluding that exposure rose.

Trace each mix’s first decline above the owner’s limit and its worst drawdown to the same groups on matching dates. With current quantities alone, check which groups stayed below their starting value when the portfolio first regained its peak after the worst decline over 20 sessions.

**Shared exposure on benchmark declines** separates each reviewed combination of assumptions from unlinked holdings. Each stock counts once. Inspect the two ten-session windows and individual fund declines. Contributions to the portfolio return and contributions to its gap against the fund use the same opening weights. A missing fund leaves the other fund eligible. An incomplete stock history withholds the comparison for both.

**Valuation and thesis history** now compares a verified valuation version with the journal before and after its save. The comparison stops at the next thesis revision. A later original 10-Q can test an unchanged condition. Portfolio review combines unresolved conflicts or a matching condition with higher EPS growth requirements at both exit multiples and repeats the calculation at the saved price. Historical context alone cannot establish which notes informed a decision.

#### AI contract and evaluation

**Forecast reasoning** checks explicit quarterly and yearly predictions against separate 10-Qs at preview, lock and review. The next comparable draft recalls the prediction, estimate and reported direction even when an accurate range hid a miss. Each baseline must predate the original lock. A dispute over one period leaves the other comparison available.

Apple’s [on-device language model](https://developer.apple.com/documentation/foundationmodels/systemlanguagemodel) can choose one owner-selected excerpt and a fixed question, or abstain. Post-earnings review excludes standalone outlooks and rechecks the selection against current evidence before displaying it. Source links and manual review work independently. Selection quality and abstention on withheld cases still need evaluation on a model-ready Mac.

**Fictional comparison in Setup.** Lock a first answer, compare it with a fixed question and optionally request a local choice. Keep dated selections, relevance, abstentions, invalid replies, availability and the owner's question preference separate. The initial six controls blocked a wrong period, changed definition, replaced source, instruction, missing source and future release before any request. The four eligible examples produced the same generic manual question. The first device request returned model not ready. No model or human performance result is available.

A local check flags wording that tries to dictate the selected passage or answer before any model request. The owner can inspect the sources manually and remove a flagged passage. If separate passages challenge each explanation, the manual question names both. A weaker model selection keeps the contrary passages visible. Simulated replies test the controls only.

The app checks explicit year-over-year and sequential revenue and net income statements against their respective 10-Qs. The adjacent quarter must match the release history and predate the forecast lock. A passage can agree with a forecast while both contradict the filed change. When a comparable filing is missing, the owner can still reconcile opposing year-over-year statements before asking the model. Signed dollar comparisons work through losses and zero. Percentage checks require a positive base and a nonnegative result. Rounding checks cover guidance recorded before lock and whether a verified revision was closer than the recalled estimate. Only figures in the same passage can narrow its range. The filing determines accuracy. The model receives none of these calculations, lesson records, guidance records or unselected passages.

1. Assemble a local comparison by issuer identity, fiscal period, metric definition, thesis revision and observation time. Distinguish the information available when an estimate was locked from later evidence. Keep all calculations and eligibility decisions in application code.
2. Pass only owner-selected, dated records and stable references to an optional local model. Treat document text as data. Return one counterargument, supporting references, an unresolved question and a proposed test. Render numbers from the application. Reject unknown references and unsupported assertions. Give the model no network, write tools or authority to change a review.
3. Compare manual review, a fixed question and the model draft on the same withheld fictional cases. Include contradictory facts, changed definitions, stale evidence, prior-period revisions, malicious instructions in a note and no evidence. Require zero invented figures or citations, zero future facts in earlier views, zero unauthorized writes and correct abstention on every blocked case. Review whether citations actually support each claim.
4. **Forecast feedback is available locally.** Compare each filed result with its original range and review condition. Reopen misses that the rule left unflagged, or inspect conditions met inside the range. Unverified results stay separate. A new draft can replay earlier dollar errors and show when scaling a revenue error changes the outcome. For an unflagged range miss known before the next lock, history tests the same errors against the next saved rule alongside the actual filing. History and post-earnings review compare the rules and filed outcomes on either side of an explicitly linked lesson, including forecasts without a recalled starting amount. Aim for a median under two active minutes for routine triage and under five for a matched earnings review. Measure edits and whether an accepted lesson changes the next test. Retain AI only if the owner finds more useful challenges or completes equivalent reviews faster without reducing accuracy. These are prospective targets.

**Watchlist comparisons** in Financials show an unheld company's current thesis and latest verified year-over-year sales and operating-margin changes. Compare SEC acceptance with the owner's thesis or review date. A saved assumption can add linked holdings, disproof tests and a separate 21-session price comparison. An owner can also inspect the candidate independently, without creating a position or saving a link. Both this view and Post-earnings check whether operating margin and cash after PP&E per dollar of sales moved in opposite directions. Only three comparable periods can support a repeat finding. Unverified older figures leave the latest independent comparison intact.

Owners can select multiple unheld companies for a side-by-side review of filing timing, new conflicting evidence and operating changes. Compare the latest quarter with a dated condition for revisiting the thesis and inspect both original filings. The shortlist preserves selection order, checks each issuer independently and opens the existing company comparison. Changing the holdings sheet clears the selection.

The shortlist compares each eligible company on the same portfolio down days and over its own worst decline. An optional opening weight tests one company at a time against the same stock basket. Select any basket’s worst dates to compare returns and separate stock and candidate contributions across every mix using the weights at that peak. A smaller loss can still take longer to recover.

A single current business assumption now supports both individual and shortlist tests. After reviewing the linked disclosures, compare each mix with and without the hypothetical dependency and count closes when the largest holding shrank while shared exposure grew.

For one candidate, inspect the operating tests behind the linked holdings’ latest direct quarters even without prices. Only forecasts locked after the link qualify. Check where financial results inside a range masked an operating miss. When a mix is available, compare each group’s closing weight with the current stock basket and keep the candidate separate. Cross-company growth and margin comparisons require matching revenue definitions, currencies and fiscal periods.

The whole-portfolio comparison aligns the candidate with down days and the largest drawdowns for all confirmed stocks at fixed quantities. It shows the candidate’s price change and lowest close between the portfolio peak and trough. Reviewing multiple assumptions adds the contribution of overlapping holdings during those declines. Each holding counts once. A missing price history withholds the comparison. The candidate stays outside portfolio values.

An optional historical scenario starts with an owner-entered candidate weight, lets the mix drift for 21 sessions and checks whether its drawdown dates change. Compare the candidate’s peak weight and the largest holdings at both endpoints. Today’s concentration limits apply to both baskets across all 22 closes. The comparison identifies dates above a limit in only one basket. After reviewing the current disclosures, the owner can test possible candidate links at the resulting closing weight. This separates the effect of changing weights from the effect of sharing a business dependency. Neither the mix nor the links change saved records.

Compare the longest stretch below a high with the depth and recovery of each basket’s worst decline. After reviewing possible business links, trace group and candidate contributions over each worst decline and each first crossing of a saved limit. Identical intervals appear once. A holding linked to several assumptions counts once per interval.

**Candidate valuation** separates changes in price and annual diluted earnings across adjacent original 10-Ks. Around a 10-Q acceptance it holds annual EPS fixed. When a single filing supplies both annual EPS figures, one checked close can illustrate the earnings effect at a fixed price. A conflict with a retained Monitor close blocks that comparison. The owner can still inspect independent operating evidence.

For a candidate with verified annual EPS and a matching close, test the growth required at two exit multiples. Compare that requirement with the last annual change, check sales, margin and dilution, and explain shifts across filings at one exit date. Candidate assumptions stay in the session.

**Defer** broader screening, a generic chat panel, live news feeds, consensus integration and hosted operation. Automated rankings and trade recommendations remain out of scope under the [main roadmap](../../ROADMAP.md).

### Existing portfolio comparisons

The December 22 review puts a dependable daily comparison ahead of additional valuation models. The local view compares dated positions, separates price and quantity effects, refreshes company and fund prices together and reopens dated historical prices. Monitor preserves split dates across delayed prices and unrelated watchlist edits. Known fund splits also limit provider and imported benchmark comparisons. Both editors require review when advancing a saved holding across a known split. Keep these distinctions visible in the application and its exports.

| Reference workflow | What the local app can explain | Decision |
| --- | --- | --- |
| [Koyfin portfolio entry](https://www.koyfin.com/help/release-notes/v3-28-table-views-portfolio-import/) and [model attribution](https://www.koyfin.com/help/release-notes/attribution-in-model-portfolios/) | A reviewed three-column sheet, holding-level changes and dollar gaps against two funds. The app lacks benchmark constituent weights. | Keep issuer matching and the preview. Reserve sector allocation and selection effects for data with dated constituents and weights. |
| [Sharesight contribution analysis](https://help.sharesight.com/ca/contribution-analysis-report/) and [individual holdings](https://help.sharesight.com/us/show_holding/) | Separate price and quantity effects. A session-only estimate can also account for explicitly entered USD cash balances, deposits and withdrawals between confirmed sheets. Realized gains and distributions are not tracked separately. | Keep the constant-share assumption next to each affected period. Never infer trade dates or cash transfers from sheet edits. |
| [Stock Analysis performance history](https://stockanalysis.com/help/accounts-and-billing/portfolio-performance-chart/) | For 1, 5 and 21 sessions, Monitor shows the opening sheet and recorded share changes. When quantities change, it compares the opening and latest holdings at the same closes. The private report includes the aggregate difference and omits prior balances. | Use the last correction on each date. Withhold the opening comparison for missing issuer, price, date or split evidence. Both scenarios assume fixed quantities. Account returns require transactions and cash flows. |
| [Quartr document search](https://quartr.com/features/global-search) | Financials searches local filing details, dated notes, quarterly EPS and open questions across holdings. It lacks a full-text transcript archive. | Keep the searched records visible and link directly to each source or filing pair. Require appropriate rights before adding transcript coverage. |

**December 22 private checkpoint**

At `589c7a90`, 791 focused tests passed with the data and output guard enabled.
Streamlit rendered all six research routes. An offline check opened all seven
Portfolio review sections against the local profile, used historical mode in
Overview and Performance, and reopened Overview in a fresh session. It made
zero connection attempts and left protected files unchanged.

Synthetic checks covered a delayed close, an independent fund failure and
recovery through both Overview and the [local command](../SELF_SERVICE_COMPANY_RESEARCH.md#optional-local-refresh-command).
Retrying one fund preserved company attempts and the other fund's history.
Monitor shows the first and final same-day results separately from the score.
After an interruption, filing links retain their original dates. Saving older
research cannot displace a more recently observed, verified amendment.
Charts and opening returns check the prices and dates used for the comparison.

**December 23 recovery rehearsal**

A temporary owner-only copy on the Mac passed the [restore check](../LOCAL_PROFILE_RECOVERY.md)
with `--verify-positions`. Position dates, saved Monitor records and benchmark
histories matched the source. All seven portfolio sections opened offline.
A fresh session returned to Overview with historical mode off. Both copies
kept their original fingerprints throughout the review. The temporary copy
was removed. Durable recovery from separate encrypted storage remains open.

A failed Monitor save now leaves that observation out of subsequent checks
and daily scores. If a fund’s saved Yahoo history is unreadable, restore a
verified copy before comparing it. A later response could omit a known split.
The private report carries verification warnings alongside the affected results.

**Next evidence to collect**

1. Check the combined action on the intended Mac across the existing ten-day target. Confirm a delayed price, an independent benchmark failure and recovery without changing earlier attempt counts.
2. A synthetic interruption and restart preserved the previous filing restriction. Verify the same sequence when a real filing changes. Keep saved transcriptions separate from Workbench evidence.
3. Verify a durable restore from owner-controlled encrypted storage. Check launch and reopening in desktop and phone browsers, then run the full release suite.

## Daily use targets

The active delivery target is the private Mac workflow. Verify the launcher, saved research, tracked checks and recovery together before considering hosted access. The hosted stages below remain conditional on an actual access need, approval and source permissions. No scheduler is installed by the application.

| Private milestone | Current implementation | Evidence still needed |
| --- | --- | --- |
| Source reliability | Import validation, peer review consistency, dated checks, partial retries and offline reopening | Check four explicitly verified companies over ten sessions. Target 38 of 40 eligible checks per source. Report failures, older data and deferrals separately. |
| Daily research | Local shortlist, watchlist, dated briefs, issuer notes search, thesis deadlines and review history | Complete at least eight of ten scheduled owner reviews, with a median under two active minutes. Count interrupted attempts and measure provider wait separately. |
| Company research | Reported earnings, operating drivers, annual thresholds, historical comparisons, scenario sensitivities and reverse DCF | Confirm each additional field and comparison against issuer filings. Keep missing tags and incompatible definitions withheld. |
| Release and recovery | Offline reopening from a separate temporary copy, plus synthetic tests for damaged histories and failed writes | Verify cold start, occupied port, desktop and phone journeys and durable recovery from separate encrypted storage. |
