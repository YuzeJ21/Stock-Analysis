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

**Product decision, December 26, 2026.** Make it easy to answer one question after results. *Which of my assumptions got harder to defend, what does the current price require, and which other holdings depend on the same thing?* Start with the current holdings and keep the workflow useful when the owner adds or removes a company.

The durable advantage to test is a private history of what the owner expected, why, what subsequently happened and what the owner learned. A transcript summary cannot reconstruct a reason the owner never recorded. The first useful result should take one selection, even when the owner has no written thesis yet.

**What to reuse.** Monitor already groups prompts by issuer. Post-earnings review compares locked estimates with direct quarters. Notes keeps thesis revisions, conflicts, invalidation conditions and outcomes. Valuation separates price and EPS effects. Workbench can solve for a margin from an assumed enterprise value. Stress test explains past drawdowns and beta. The missing connection is the specific assumption behind a result, its consequences for valuation and its relevance to the rest of the portfolio.

**Where it lives.** Daily research opens a matched estimate in Post-earnings review for the exact holding and quarter. A change to the position sheet or evidence cancels the handoff. From a saved release, the owner can open the same company's timing review without accepting a publication time. Keep the original question, contrary evidence and next test together before expanding price reaction, valuation and related holdings.

**Competitive review, December 26, 2026.** [Simply Wall St](https://support.simplywall.st/hc/en-us/articles/13416018054415-Getting-Started-with-Narratives) connects investment narratives to fair value. [Fiscal.ai](https://fiscal.ai/pricing/) covers company KPIs and segments. [Quartr](https://quartr.com/features) searches issuer material and [Koyfin](https://www.koyfin.com/help/portfolio-exposures/) explains portfolio exposures. Focus the next comparisons on the owner's own record. Can a reported sales base support the growth required by two exit multiples? When stocks linked by the owner fell together, did the rest of the portfolio offset the decline? Can a contrary passage change the next test without rewriting what the owner knew?

#### Build order and acceptance

**Available locally** in [Portfolio review](../SELF_SERVICE_COMPANY_RESEARCH.md#portfolio-review) are the income breakdown, locked reasoning, confirmed assessments recalled at the next comparable estimate, four direct quarters beside operating questions, saved earnings requirements with attribution across annual filings and session-only stress tests of owner-confirmed links between companies. The earnings challenge compares each surprise with the prior year, shows errors before and after a lesson and ranks dated notes for competing explanations. These checks form the baseline for a future optional local model. The private release and recovery checks below remain separate.

**Management execution** starts with owner-transcribed guidance for quarterly US GAAP revenue. The review keeps original ranges, later revisions and withdrawals separate from the owner's forecast. Only guidance recorded before the estimate lock can be used to compare the owner's expectations. Check reported results independently against each version. Coverage of other KPIs and adjusted measures remains open.

| Order | What the owner should be able to do | First deliverable and acceptance |
| --- | --- | --- |
| 1. Explain a miss | See how sales can beat a personal estimate while profit falls short. | Split the income difference into a revenue effect at the implied estimated margin and the remainder from margin. Require two matching estimates, positive revenues and one checked original quarter. Reconcile to the cent. Keep valid individual comparisons when the split is unavailable. |
| 2. Revisit the original reason | Before a quarter ends, link an estimate to a specific thesis version, one competing explanation, a measurable test and a deadline. At results, compare the original view with what happened. | Make linking optional. Keep original assumptions immutable. Later edits cannot become earlier reasons. Old estimates without links say so. Opening or dismissing a prompt cannot record a decision. Test with a superseding thesis, a fourth-quarter gap and an amended report. |
| 3. Test business quality | Decide whether growth came with the economics the thesis requires. | Start with one business driver and one countermeasure per company. Show four periods when available, with units and fiscal boundaries. Separate reported results, management guidance and owner observations. Show gaps when a definition changes. A new holding can start with a general revenue and profitability question. |
| 4. Measure the valuation hurdle | Compare the operating path the owner believes with the earnings required at a dated price. Revisit it after a filing. | Show a range for two owner-entered exit multiples and one horizon. Preserve the original calculation on confirmation. Recompute at today's eligible close separately. Isolate a change in price, reported earnings, time remaining or assumptions. Verify that the original path still replays after a revision. |
| 5. Find shared assumptions | Follow one business change through several holdings, including cases where the effects may have opposite signs. | Suggest possible links from dated excerpts. The owner confirms each link, its role and what would disprove it. Show unique stock weight tied to the question only with full comparable prices and confirmed positions. Never equate that weight with loss. Test overlapping groups, a sold holding and a new issuer using an old ticker. |
| 6. Challenge the explanation | Ask an optional on-device assistant for the strongest contrary observation and one test that could distinguish two explanations. | Compare the draft with a deterministic question on the same material. Require valid dated references and a clear unknown state. A model outage leaves all five preceding stages usable. Reuse the existing preview and confirmation flow for owner decisions. |
| 7. Learn at the next estimate | See the last relevant accepted lesson while forming the next estimate. | Retrieve only comparable periods, concepts and estimate timing. Show sample size, unmatched periods, signed errors and absolute errors alongside the original reasons. Let the owner distinguish a mistaken assumption from a timing issue or an unresolved explanation. Do not infer ability from stock returns. |

#### First end-to-end example

Suppose the owner locked USD 100 million of revenue and USD 20 million of net income. The same quarter reports 110 million and 18 million. At the implied 20% margin, extra revenue accounts for +2 million. The change to a 16.36% margin accounts for −4 million. The two effects explain the −2 million difference arithmetically. They cannot identify the cause. The next question is whether a change in operating costs, taxes or another item explains the gap. If the owner has a prior cost assumption, bring it forward with its date.

Start with a manual competing explanation and a next-quarter test. Let the owner assess the business before revealing the event return within this review. Record a judgment only through explicit confirmation. On the next review, display what was known then next to the later result. An earlier estimate and a later explanation must stay distinguishable.

#### Company questions to try

Financials now preserves quarterly measures with the owner's definition, timing, unit, exact source wording and correction history. Changes require compatible fiscal intervals and an unchanged definition. Look at the original wording before attributing a change to business performance.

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

**Annual sales since saving** keeps the original dollar goal visible across adjacent 10-Ks. It separates growth still required to reach that goal from the change implied by the latest close and time left. The later filing must repeat the original sales and operating income under matching definitions. Conflicting income holds only the operating margin comparison. Conflicting sales hold both comparisons. The saved plan remains available. A diluted share comparison still needs direct, compatible share counts.

**Shared assumptions** can be saved with a separate role and disproof test for each linked issuer. Daily research distinguishes changed excerpts, missing matches and later notes that share wording with a test. The owner can inspect every match and record an interpretation even with price gaps. This clears only that issuer's wording prompt for the reviewed passages and hypothesis version. Changed passages, sources or release details reopen it. Only a fresh review enables current exposure and new price moves. The overlap view counts each holding once across selected assumptions.

**Forecast feedback** compares estimates outside guidance with the nearest boundary on record at lock. Review the absolute error by direction and timing across up to four comparable quarters. The results table separates confirmed assessments from open questions and holds previously assessed figures when the underlying result changes.

**Locked review conditions** let the owner specify a quarterly figure that would prompt another look and an optional review date. Daily research opens the checked result only if the filing, holding and original estimate still match. The trigger leaves the thesis and assessment unchanged. Forecast history compares earlier and final amounts against the same reported result across quarters, keeping unverified links and missing earlier amounts out of the averages.

**Single-company thesis tests** appear in Daily research when an eligible note matches the active condition after its recording date and the latest review. The shortcut rechecks the issuer, filing receipt, position sheet, thesis, test and passages before opening them. The local search retains opposing wording even when the closest lexical match is neutral. The owner decides whether the evidence matters.

#### AI contract and evaluation

1. Assemble a local comparison by issuer identity, fiscal period, metric definition, thesis revision and observation time. Distinguish the information available when an estimate was locked from later evidence. Keep all calculations and eligibility decisions in application code.
2. Pass only owner-selected, dated records and stable references to an optional local model. Treat document text as data. Return one counterargument, supporting references, an unresolved question and a proposed test. Render numbers from the application. Reject unknown references and unsupported assertions. Give the model no network, write tools or authority to change a review.
3. Compare manual review, a fixed question and the model draft on the same withheld fictional cases. Include contradictory facts, changed definitions, stale evidence, prior-period revisions, malicious instructions in a note and no evidence. Require zero invented figures or citations, zero future facts in earlier views, zero unauthorized writes and correct abstention on every blocked case. Review whether citations actually support each claim.
4. Track the fraction of eligible closed questions with an original assumption, matched outcome and owner decision. Display unanswered and ineligible counts. Aim for a median under two active minutes for routine triage and under five for a matched earnings review. Measure edits and whether an accepted lesson changes the next test. Retain AI only if the owner finds more useful challenges or completes equivalent reviews faster without reducing accuracy. These are prospective targets.

**Watchlist comparisons** in Financials show an unheld company's current thesis and latest verified year-over-year sales and operating-margin changes. Compare SEC acceptance with the owner's thesis or review date. A saved assumption can add linked holdings, disproof tests and a separate 21-session price comparison. An owner can also inspect the candidate independently, without creating a position or saving a link. Both this view and Post-earnings check whether operating margin and cash after PP&E per dollar of sales moved in opposite directions. Only three comparable periods can support a repeat finding. Unverified older figures leave the latest independent comparison intact.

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
