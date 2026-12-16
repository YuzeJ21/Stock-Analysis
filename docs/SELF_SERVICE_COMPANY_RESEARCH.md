# Self-service company research

The supported local application workflow is **search → Research company → trends and valuation → notes → saved research → Monitor → exact historical replay**. It fetches online observations at runtime. It requires neither an ongoing coding session nor manually prepared company CSVs.

## Use the application

1. On the Mac, open `Open-Stock-Analysis.command` and keep its Terminal window open. A second click reopens the verified local app. For live refresh, supply SEC request identification through `SEC_USER_AGENT` or the session-only **SEC access** control. **Resume research** on Research Desk opens recent exact snapshots and also gives access to saved SEC filing reviews.
2. Search a name or symbol and open the matching issuer. **Research company** loads financials and dated prices. Use **Track company** beside the evidence to add an eligible issuer to Monitor. Use **Valuation & Peers → Refresh peer valuation** to request the annual P/E comparison. Each source has a separate result.
   Overview leads with **What changed**, **Peer valuation** and the relevant **Research gaps**. Open the evidence for reporting periods, definitions, dates and exact source links.
3. Financial Trends includes **Business Trend** for compatible revenue growth, operating margins and cash generation. Exact annual, direct-quarter and cumulative periods remain distinct. Expand the definitions and source gaps.
4. In Valuation & Peers, **Scenario Lab** applies explicit hypothetical growth, FCFF margin, WACC, terminal growth and horizon to corroborated annual revenue. Changing a control requires recalculation. The result can be enterprise value alone; optional, documented user capital-structure assumptions support a hypothetical value per assumed share. This is not a target price or proof of value for a traded share class. Banks and other unsupported entity bases remain excluded.
5. Add genuine issuer-scoped research records in Research Notes using preview and confirmation. **Forward View and Decision Lab** combine observed trends, the current hypothetical scenario, user hypotheses and missing research tasks. They do not invent consensus, issuer guidance, reviewed catalysts or probabilities.
6. Choose **Save research snapshot** beside eligible evidence or from Research Notes. Use **Open historical research snapshot** to select it, or return through **Resume research**. In historical Workbench, **Track company** adds an eligible saved issuer to Monitor and keeps the current snapshot open. Both **Return to Company Workbench** and **Reopen exact saved research** restore the ticker, issuer, section and saved observation, even after reloading Monitor. A selected filing pair retains both snapshot IDs. Use **Open current research** and refresh explicitly for current observations.
7. Open **Monitor** to see the **Filing review queue** for tracked companies. It loads saved filing changes, comparable figure changes, withheld evidence, and open questions from your local profile. The queue opens the exact saved evidence or question where available. Open **Saved filing figures, sources, and questions** for the detailed comparison.
8. To check live sources, open **Latest filings and prices** and select **Refresh tracked filings and prices**. This adds qualifying newer SEC filings to the queue with their official links. Expand **Filing links and source details** to see original observations. Open **Recent refresh attempts** to inspect the last 40 checks per company, including deferred requests and the last successful observation for each source. **Retry incomplete checks** revisits only companies with an unavailable or deferred source. Each Yahoo request still requires a new SEC listing check.
9. Reopening Monitor restores the last checked filings and eligible closes from the private profile without a network request. Check the dates before using them. During a temporary outage, **Last verified** shows the original observation. A prior close requires the SEC to confirm the same listing and exchange in the latest attempt. Editing the tracked list clears this derived history. Saved research snapshots and canonical price history stay intact. Use Workbench to update reported figures or save a snapshot.

The public GitHub Pages pages remain static, labelled examples. Running the full app locally does not require a coding session, but does require a running app server. No hosting or background polling service is introduced.

## Portfolio review

Open **Monitor → Portfolio review** in Local Research. Track companies first. In **Setup**, enter the shares held and the optional USD cost per share. Check the effective date and confirm the positions. A removed or reassigned issuer requires review before it can enter the calculations again.

- **Overview** shows market value, weights and unrealized changes. Download a private HTML copy with price attribution, a 20% downside test and available dated company disclosures. Treat the download as sensitive. It excludes journal text and unsaved scenarios.
- **Performance** compares 1, 5 and 21 observed sessions against SPY and QQQ on matching dates. Choose the window and fund for attribution. Use **Latest filings and prices** for company closes and **Setup** for the two benchmark histories. Each comparison assumes constant shares and excludes cash, trades, dividends, fees, taxes and currency effects. It cannot reproduce a brokerage account return.
- **Stress test** changes one holding, a selected group or all holdings by the same percentage. Review concentration, drawdown and co-movement alongside the hypothetical change.
- **Financials** can refresh one or all held issuers and optionally check peers. Each company is checked independently. Existing snapshots remain historical. Private, transcribed releases appear separately with dates and links. Four-quarter earnings excluding identified items require four signed after-tax EPS effects. A new or amended filing can withhold a historical multiple. Transcriptions never qualify as verified statements or scenario inputs.
- **Valuation** compares supported annual multiples and runs explicitly entered cases for one company at a time. The filing-based cash flow calculation requires eligible annual revenue. The EPS multiple calculator works independently.
- **Thesis** opens each issuer's private notes, shows review dates and highlights new filings. Research prompts are separate from entries you actually save.

## Daily research

In **Monitor → Latest filings and prices → Recent refresh attempts**, **Daily checks** uses the first check per company on each of the latest ten dates with activity in Eastern time. Same-day retries appear in the full history and cannot erase a first failure. The read-only command `python -m src.refresh_tracked` shows the same totals without company names.

For four tracked companies, each source needs at least 38 verified results across 40 attempts. Older and unavailable results count as unsuccessful attempts. Deferred checks and missing first observations keep the assessment open. This measures source checks only. It does not establish that the owner completed a research review.

On the Mac, start in **Discover → My research list**. Use **Track company** from verified company evidence. If you have a private shortlist, **Check shortlist with SEC** previews exact issuer matches in one request. Confirm the proposed additions. Changing membership clears the list’s derived check history. Saved research, filing decisions and notes are separate.

Open **Monitor → Latest filings and prices** to check tracked issuers or retry incomplete checks. For a missing filing, choose the company in Monitor and open its search in Discover. Verify the CIK before saving a baseline. Recent refresh history separates successes, older results and failures from skipped checks. Each rate covers the retained attempts only, including retries. A change to the list clears this history.

The watchlist shows dated USD closes and changes over 1, 5 and 21 observed closes after the last disclosed split. These are price comparisons with an unverified adjustment basis. A dated valuation link reopens the latest saved scenario or peer review, including a held comparison. The brief groups saved changes, filings, notes, supported events and review deadlines over 1, 7 or 30 calendar days in UTC. When comparable hypothetical inputs changed, open either saved version to inspect the assumptions. Opening Monitor makes no automatic provider request.

Use **Financial Trends** for directly reported earnings, comparable changes in net income and eligible operating metrics. The optional SEC filing inspection shows tagged product and segment disclosures when units and dates match. The scenario comparison uses owner assumptions and stays in the session. **Research Notes** supports a cited thesis judgment, another review date, annual thresholds and a printable private notebook. Review counts use recorded UTC dates. They cannot establish the time spent reviewing a company. Search issuer notes in Monitor. **Data Health → Compare saved returns** checks matched historical observations separately from the watchlist.

## Optional local refresh command

Run `.venv/bin/python -B -m src.refresh_tracked` in the personal checkout to see counts from Local Research without contacting providers. With `SEC_USER_AGENT` configured in the command environment, append `--refresh` for one full check or `--retry-incomplete` for one retry of affected companies. The command uses the same tracked list, listing checks and private cache as Monitor.

A Mac scheduler can invoke the full check using the checkout as its working directory and the absolute path to its Python interpreter. Pass SEC identification through the environment and keep it out of command arguments. No schedule is installed automatically. A sleeping or offline Mac can miss a check. Review the actual attempt dates in Monitor. Exit code 0 means success or no work, 1 means a saved check included older, unavailable or deferred observations, and 2 indicates a configuration, access or storage issue.

## Optional cross-industry study

In **Discover → Coverage studies → Self-service**, use **Inspect next company** to inspect the next member of the fixed twelve-company sample. **Recheck company** explicitly replaces that company's observation; **Restart study** clears session progress without fetching sources. Changing tabs, selecting company evidence and ordinary rerenders revalidate retained observations without new requests.

The four declared groups contain AMD/NVDA/QCOM, JPM/BAC/C, DUK/SO/NEE and TSM/SAP/IBN. They are study groups, not a market, industry or domicile census. Ten capabilities have separate available, partial, held, excluded, failed or unattempted states. A bank's excluded FCFF scenario does not erase useful financial observations, and a dated close does not establish P/E eligibility. The exact-replay check uses disposable private storage without reading user notes or writing user evidence stores. [Capabilities, measured results and source boundaries](CROSS_INDUSTRY_SELF_SERVICE.md)

Large normalized contexts can use lossless compression within a 512 KiB stored snapshot limit and a 1 MiB decoded limit. Existing plain JSON snapshots remain readable. The original issuer scope, evidence, checksums and historical status are validated on replay. [TSM replay evidence](TSM_SNAPSHOT_REPLAY_RELEASE.md)

## What happens when a filing arrives

Every financial refresh checks the issuer's SEC submissions metadata as well as Companyfacts. The inventory retains the current version for each annual/quarterly reporting period, accession, form, document, filing date, acceptance time and observation receipt. It validates issuer identity and exact SEC paths. Acceptance time and official filing date remain separate; neither is invented from the other.

The shared filing catalog now handles large bank submissions catalogs by bounding the raw input and selecting relevant report forms before validating the reduced inventory. Event report dates remain separate from financial periods. Valid legacy document metadata is retained; an absent document stays an explicit gap, and missing current-document metadata cannot revive an older filing. Validated native-currency 6-K facts require an exact source accession, filing date and structured duration before a quarter or interim period can be corroborated. A 6-K event date alone remains insufficient, and known newer reporting periods retain current-data holds.

When the latest filing and its structured facts align, normal supported annual/quarterly periods feed the same tools without new company-specific code. A filing can arrive before Companyfacts has updated. That state is **facts pending**. An unresolved amendment remains a version gap. Prior observations stay available as dated history, while current financial/scenario/peer claims affected by the gap are withheld. An older-period amendment is evaluated for that period rather than automatically blocking an unrelated newer period. Comparative facts in a later known filing remain comparative history.

A current unresolved 10-Q also has a separate exact-primary-document path. Reused original identity receipts bind its issuer, latest accession and publication; every cached read revalidates literal numbers, contexts, units and permissions. Supported quarter facts join the same research workflow while Companyfacts pending evidence stays separate. Cumulative cash is retained with its full duration, never turned into a quarter. Snapshots preserve typed normalized proofs without filing bodies; replay remains historical. The C/DUK/SO/NEE verification supports seven standard quarterly fields and retains nine gaps. [Exact-quarter scope and results](EXACT_QUARTERLY_EVIDENCE_RELEASE.md)

NEE's September 2026 10-Q also shows its issuer-defined nine-month capital-investment total and underlying cash outlay lines. Workbench keeps those facts separate from standard consolidated PP&E purchases. The direct-quarter cash-flow gap and year-to-date PP&E gap remain visible. [NEE capital-investment review](EXACT_QUARTERLY_EVIDENCE_RELEASE.md#nee-capital-investment-review)

An eligible current IFRS 20-F can supply native-currency annual fields when the structured annual observation is unresolved. The refresh reuses the exact issuer and submissions receipts and reads one primary document. A historical comparison requires corroborated consecutive years, the same reporting currency and the same field concept. Operating income can provide the headline where the revenue definition differs. Companyfacts coverage, peer earnings and scenario eligibility are tracked separately. [Native annual scope and results](NATIVE_ANNUAL_OVERVIEW_RELEASE.md)

An eligible IFRS issuer with a verified native currency can supply directly reported quarter and year-to-date fields from consolidated HTML tables in a SEC 6-K or its linked results exhibit. The printed table duration and period end govern each observation. Direct-quarter changes use matching current and prior amount columns from the same consolidated row. Workbench shows each baseline date, its retrospective adjustment label when present, and any field or percentage gap. Snapshot replay retains both durations, the comparison basis and exact source links. [Native quarterly scope and results](NATIVE_QUARTER_RELEASE.md)

8-K and 6-K observations also serve as research review triggers. Event dates are tracked separately from financial period ends. Other non-XBRL layouts, issuer extensions, segment interpretation, source-specific tax bridges and unsupported units require qualified definitions.

ICICI Bank's online research uses the SEC ticker map, submissions and eligible non-XBRL filings when the structured source is unavailable. Workbench separates audited annual bank statements from the consolidated AS 25 interim results. Three-month and fiscal year-to-date amounts retain distinct periods and sources, with quarterly cash flow withheld when only cumulative cash flow is reported. Gross total income and the as-filed ADS disclosure retain their original definitions. [IBN scope and evidence](IBN_NON_XBRL_RESEARCH.md)

## Calculation and source boundaries

- Existing annual, quarterly and foreign-financial validators feed a separate observed-data context. No canonical row, approved source field, saved model readiness or commercial eligibility is promoted.
- Growth requires matching definitions, currency and compatible periods. Missing or conflicting facts stay gaps. No Q4 subtraction, FX/ADS conversion or split-comparable EPS growth is inferred.
- Operating cash flow less positive PP&E spending requires identical periods, units and filing context. It is neither issuer-defined free cash flow nor FCFF. Scenario Lab uses an explicitly hypothetical FCFF margin instead.
- Online P/E retains same-day completed closes, annual diluted EPS, issuer/security identity, split checks, the 35-day fiscal window and at least three qualifying references. Industry references are not automatically reviewed economic peers. A new annual version or price date cannot silently preserve an old current verdict.
- Personal inspection rights remain personal inspection rights. Archive evidence and prices do not inherit Companyfacts field permissions. Commercial operation, redistribution, independent accessibility and market validation remain separate gates.

## Private persistence

Normalized context snapshots live under ignored `outputs/local/online-research-contexts/`, separated by profile, SEC CIK and ticker. Content IDs and envelope checksums protect immutable replay; bounded reads reject tampering, unsupported schemas, oversized files, raw archive bodies and unsafe paths. Exact identical contexts save idempotently. Comparison distinguishes fact/filing changes, transport metadata, scenario assumptions and notes.

These snapshots do not replace the existing four-field SEC receipt schema or the NEM/AMD/DUK exact-pair review dispositions. Monitor presents each lane separately. User-authored notes retain their existing append-only storage and review controls.

[Online source methods](ONLINE_COMPANY_RESEARCH.md) · [Capability study](CROSS_INDUSTRY_SELF_SERVICE.md) · [Peer method](ONLINE_PEER_VALUATION.md) · [Roadmap](../ROADMAP.md) · [Release evidence](SELF_SERVICE_RESEARCH_RELEASE.md)

Complete bank peer-source retention is now lossless and bounded, with the original documents restored before unchanged identity/EPS/price checks. JPM/BAC/C normalized cover evidence now saves/replays through the existing snapshot and Monitor workflow; bank operating-company DCF remains excluded. [Snapshot evidence](BANK_RESEARCH_SNAPSHOT_RELEASE.md). See [bank evidence and remaining gaps](BANK_PEER_EVIDENCE_RELEASE.md).
