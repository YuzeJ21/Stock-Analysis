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

**Product decision, December 27, 2026.** After results, answer one question from Daily research. *Which assumption needs attention, what did the filing show, what does the price require, which other holdings depend on it and what should I check next?* Keep the workflow useful as holdings change.

The durable advantage to test is a private history of what the owner expected, why, what subsequently happened and what the owner learned. A transcript summary cannot reconstruct a reason the owner never recorded. The first useful result should take one selection, even when the owner has no written thesis yet.

**Current stage.** The private Mac app can follow a shared business test from two original 10-Qs to the next estimate. Daily research opens the exact saved version even with prices hidden. Compare an earlier test against identical figures to see whether the owner changed the test. A private interpretation clears just that filing prompt. A corrected observation reopens it. Before estimating a later quarter, the owner can recall the latest matching review and next test. Saving rechecks the evidence and leaves both records separate.

**Valuation in context.** With explicit price review, check whether required annual EPS growth rose at both saved exit multiples and see the share of all stock value affected. The latest plan must predate SEC acceptance and the common close must follow it. Earlier public results remain possible. Review consecutive plans revised across acceptance separately to see whether changing an assumption removed a higher requirement. Keep the same close, EPS and exit date for both versions.

**Learning from a review.** When locking a forecast, the owner can link the original filing review, describe its effect and optionally recall the earlier amount. After a verified direct quarter, Post-earnings and forecast history compare both errors against the same result. The earlier amount is a recollection. A smaller error cannot establish why it improved. Corrected amounts, fiscal intervals or SEC acceptance times reopen the affected prompt. Older notes remain readable even if a new confirmation is needed.

**Shared risks.** Compare the owner’s tests by assumption. Separate matches, opposite moves, flat results and missing comparisons. Count a holding once per group and flag reused evidence. An unheld candidate can be compared with a holding on the same measure and both fiscal windows. The two tests can differ even when both companies moved in the same direction.

**Next product decisions.** Make a triggered portfolio limit open its current evidence in one selection from Daily research. Recheck the saved rule, holdings and coverage before showing the result. Separate a cleared limit from missing evidence. Then explain which positions contributed to the change, what broader dependency might matter and what remains unknown. Evaluate the on-device challenge against the manual question on withheld fictional cases before expanding its role. The daily and earnings time targets below still need owner measurements.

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
