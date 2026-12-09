# Experiments

Each experiment below was registered in [PLAN.md](../PLAN.md) before it ran,
and every number in it is stated in [RESULTS.md](../RESULTS.md) with its
command, model, date and cost.

## The shadow round (M11)

Whether Augur's pipeline adds anything over Metaculus's template bot on the
same free model can be measured without posting anything. A shadow tick
forecasts every open question unpublished, runs the real template bot on
the same questions with the same route, and pushes the tick's ledger to
the `ledger` branch after each; the next tick skips what that branch
already holds. Since M17 this is the scheduled workflow's default: with no
repository variable set, every scheduled or chained tick on `main` is a
MiniBench shadow tick, chained every 30 minutes, decided once per run by
`scripts/run_mode.py`. A missing secret is named and stops the run and the
chain; `AUGUR_SCHEDULE=off` or `AUGUR_SHADOW=false` turns it off. With
`AUGUR_SCHEDULE=all` a tick that finds no MiniBench work shadows Fall
FutureEval instead (M22: MiniBench is always served first, and FutureEval
waits when a run would pass the day's free calls), and `make shadow-read
ROUND=fall-futureeval-2026` reads it per day from the first tick sent
there. No path in
shadow mode can pass `--submit`, and only `AUGUR_SUBMIT=true`, which must
not be set while the floor stands, makes a scheduled run post.

```sh
uv sync --extra baseline                                 # the template bot (forecasting-tools)
uv run augur forecast --tournament minibench --shadow-ledger shadow.sqlite --ledger run.sqlite
uv run augur baseline --ledger run.sqlite --shadow-ledger shadow.sqlite
uv run augur ledger import ledger-branch/shadow --out shadow.sqlite        # every tick, pooled
uv run augur resolve --ledger shadow.sqlite --manual-file round.csv --standings data/standings/ROUND.json
uv run augur floor --round ROUND --ledger shadow.sqlite  # admitted, not admitted or not yet decidable
```

`augur floor` applies the rule registered in PLAN.md before the 2026-11-30
round opened (RESULTS.md carries it verbatim): the free model may submit
to MiniBench only if the 90% interval of its head-to-head against the
shadow template, and of the peer score that implies, both sit above 0.

## A forecast with no model in it (M12)

On the questions where the free model is worst, something simpler already
knows more: a market price, or for a stock or index close, the series'
own history. The statistical arm (`augur/statarm.py`) makes no model call.
On a binary question it is the question's own price where the markets
searcher reads one, otherwise the base rate of its source. On a numeric
question about a quoted series it is the last close times the empirical
distribution of the series' past changes over the same horizon. Each close
comes from Yahoo Finance's keyless chart endpoint, is dated 00:00 UTC of the
next day and is written to the ledger as a dated source, so the leakage gate
covers it. Anywhere else the arm abstains and says why. Every shadow tick
writes the arm (`stat`) and the registered candidate (`blend`: one-third
Augur, two-thirds arm, only where the arm has a price or a series) beside
Augur's own forecast, and `augur floor --candidate blend` scores the blend.

```sh
uv run augur statarm                    # the arm and both blends on C4, no model call
uv run augur floor --round ROUND --ledger shadow.sqlite --candidate blend
```

## One pooled analysis, registered before the round (M14)

One round of about 60 questions can only tell a lead of about 10 points
from 0 at 80% power, so a single round's floor verdict says little about
whether the pipeline helps (Q1). M14 fixed, before the 2026-11-30 round
opened, the one pooled analysis the season's shadow questions will get:
Augur's head-to-head against the same-model template over both remaining
MiniBench rounds and the FutureEval shadow questions, bootstrapped by the
day questions opened, read once on 2027-01-11. `augur floor --pooled`
prints it and cannot print a floor verdict; only the one-round rule can
admit a route. A seeded synthetic table shows why: re-reading the
one-round rule after each of four rounds admits a candidate with no lead
in 11.8% of simulated seasons, not 5%.

```sh
uv run augur floor --pooled --round R1 --round R2 --round fall-futureeval-2026 --ledger shadow.sqlite
uv run augur rereads --check            # the synthetic re-read table, as make eval runs it
```

## One rate per question template, pinned before the outcomes (M21)

ForecastBench's dataset questions come in a few fixed templates per source, and
their yes shares run from 0.00 (a vaccine developed by the date) to 0.98 (a
swimming record still standing). M15's base rate pooled them per source, so it
could not tell them apart. M21 keys every question by its template, from the
question text alone, and gives each template its own walk-forward rate (T). The
composite X is M18's day-of-year arm on temperatures, T where a template has 20
known outcomes, and the source rate otherwise. On seen data, X closes most of
the gap to the no-model leaderboard entry "stat-v1": +0.0091 [−0.0029,
+0.0209] on its 492 corpus instances, against +0.031 for M18's composite.
That is a replication, not a result. The test is 1,349 instances whose
outcomes did not exist when they were pinned. The forecasts sit in a hashed
manifest that `make eval` recomputes from the committed inputs and refuses if
it was edited. They are read once, on 2027-01-11.

```sh
uv run augur composite-pin              # the pin's hash, and every forecast recomputed
make resolve-composite                  # re-cut the published outcomes and every entry's forecasts
```

## The round read from outside (M20)

A shadow round is only useful if the ticks actually reach the round's
questions, and the evidence for that lives in two public places: the
`ledger` branch and the workflow's runs list. `augur shadowread` reads
both with no token. It reports the first ticks, the chain's spacing, each
UTC day's opened questions against those holding all four rows (Augur,
template, `stat`, `blend`), why each missing question was missed, a
leakage scan, and P70 to P72, which were registered before the round
opened. It keeps a copy of what it read, so `make eval` can re-check the
committed snapshot. On 2026-11-29, before the round opened, the chain's
median gap was 30.3 minutes (70 of 79 gaps within 10 minutes of target),
and the `shadow` job had run on GitHub once, with every step green.

```sh
make shadow-read ROUND=minibench-2026-11-30   # fetch branch + runs list, keep inputs, write data/shadow/ROUND.json
uv run augur shadowread --round minibench-2026-11-30 --check   # what make eval runs
```

The same command reads a round that is not MiniBench (M22). Fall
FutureEval is shadowed only after MiniBench, so its reading starts at
*the switch*, the first export holding a FutureEval run: questions that
opened before any tick was sent there are counted on one line rather than
listed as misses. Every reading also shows each UTC day's model calls by
project, so a MiniBench question lost to the day's free calls on a
FutureEval day would be visible, and the round's public score of the
template on Augur's free model.

```sh
make shadow-read ROUND=fall-futureeval-2026   # needs AUGUR_SCHEDULE=all to have anything to read
uv run augur floor --round fall-futureeval-2026 --ledger L --by-day   # the same count from a rebuilt ledger
```

## A newer free reader on the same questions (M16)

M7 and M13 both point at the reader, not the evidence, as this pipeline's
limit, so M16 asks whether the newer free model (`nemotron-3.5-super-vl`)
reads better than the current route (`nemotron-3-ultra`) on identical
questions. Both forecast the 146 market questions of each ForecastBench
set posed after the newer model's listing (47 are posed in both), one draw, no retrieval, before
the outcomes were read, under a route rule committed before any call. A
reported live arm (`AUGUR_SHADOW_READER=true`) adds three draws on the
newer model to each shadow tick from the exact forecaster request Augur's
draws saw, served last and only within the day's free calls.

```sh
make backtest-reader                    # both routes on both sets (free, resumable, about two hours)
make resolve-reader                     # each set's resolution file as it appears, then augur readers
uv run augur readers --check            # the paired comparison and the rule, as make eval runs it
```

## ForecastBench's dataset half, with no model (M15)

Half of every ForecastBench set asks whether a series (a stock's close, a
FRED or DBnomics series, an ACLED count, a Wikipedia ranking) will be
higher on each resolution date than on the due date, and the leaderboard's
leaders pull furthest ahead there. M15 forecasts 4,398 of these instances
with no model call: the source's base rate, the series' own past outcomes,
and for stocks the share of the ticker's past same-horizon moves that were
up, from closes dated at or before each question's freeze instant and
written to a backtest ledger first. Each is scored beside ForecastBench's
own baselines and named entries on exactly the instances they forecast.
The base rate beats a coin and the Naive Forecaster; nothing beats a coin
on stocks, the leaders included; and the leaders' edge sits in Wikipedia
rankings and, for two of the three, in daily temperatures, where a
walk-forward rate built over spring points the wrong way in autumn.

```sh
uv run augur backtest dataset-closes    # the stocks' closes as of each freeze instant (Yahoo, keyless)
uv run augur fbcompare --check          # M10's, M15's, M18's and M21's same-instance rows, as make eval runs them
```

## Three forecast sets for ForecastBench's tournament (M26)

Every ForecastBench number Augur had was scored by Augur. ForecastBench
scores outside entries itself, for free, every two weeks, so the cheapest
number nobody can dispute is an upload. `augur fbsubmit` writes three
registered forecast sets for a published question set: arm 1 with no
model (the set's freeze value on market questions, M21's template rates on
dataset questions), arm 2 with one free-model draw blended in at one third,
and arm 3 with two free models pooled in log-odds. A validator checks every
file against the organiser's format and the coverage of each half before
the maintainer uploads it, and the draws run under a registered cutoff, a
one-draw cap and a check of the key's daily allowance, in a ledger of
their own. Nothing in the repository uploads.

On seen corpus sets arm 1's market half (the freeze value) is worse than
ForecastBench's own Naive and Imputed Forecasters, because they read the
price on the due date and the freeze value is ten days older. Its dataset
half is far ahead of both baselines but behind "stat-v1". On the 2026-12-06
set more than half of its dataset forecasts are 0.5: the set's stock and
search-trend templates have no history in the files M21 was pinned on. The
predictions (P93 to P99) were committed before any of this was run; the
three seen-data ones failed.

```sh
uv run augur fbsubmit --question-set data/forecastbench/m26/2026-12-06-llm.json --arm 1 --out data/forecastbench/m26/arm1 --check
uv run augur fbsubmit --seen --check
make fbsubmit-dry-run
```

## The resolution file, and the first floor verdict (M25)

The floor rule decides from resolved shadow questions, but a bot token sees
no resolution on a scored tournament, so the 2026-11-30 round's outcomes
have to be read by hand. `augur resolve --skeleton` writes the file for that:
one line per question, with the resolution text and source URL the shadow
ledger recorded while the question was open. The code fills a value only
where M24's registry reads the outcome from the page the question itself
names, and only for the day the question names; everything else is filled
from the question's page, and `--manual-file` refuses the file while any
forecast question is open. The registry reaches 3 of the round's 30 numeric
and discrete questions, and only 2 of those name its source.

On the build day (2026-12-09) none of the 60 outcomes was public, so both
candidates read "not yet decidable" with n = 0; the verdict is under To
measure with its commands. The predictions (P89 to P92) were committed first.

```sh
uv run augur resolve --skeleton --round minibench-2026-11-30 --standings data/standings/minibench-2026-11-30.json --ledger L --out data/resolutions/minibench-2026-11-30.csv
uv run augur floor --round minibench-2026-11-30 --ledger L --candidate blend
```

## A numeric anchor from the series a question resolves on (M24)

Many numeric questions resolve on a series that already exists, like a
closing price, a US statistical print, or a count a web page publishes
every day. M24 forecasts them with no model: the last value dated at or
before the question opened, plus the series' own changes over the same
horizon, as a 201-point CDF with at least 2% beyond each open bound and no
tail widening. The rule follows nostreambot's no-model band. A hashed
registry, committed with the parameters before any value was fetched,
names what may be read: Yahoo closes, thirteen US prints from ALFRED's
vintages (what FRED showed on a past day, before revisions), and two
counter pages through Wayback captures dated at or before the open.

On the 97 numeric and discrete questions of three past MiniBench rounds,
the registry reaches 22 (M12's rule reached 10) and the arm forecasts 21.
On the 18 with a published outcome, the mean baseline score is +24.44, and
16 of 18 outcomes fall inside the 10% to 90% band. Those numbers are
in-sample and descriptive, nothing more. Most of the round is out of
reach: non-US prints, other data APIs, one-offs, and all but six of the
forty page counts.
The arm now writes an `anchor` reference row as every shadow tick's last
step, never read by Augur. The 2026-12-14 round, which the frozen registry
has never seen, gives the out-of-sample reach (P85) and the comparison
with the shadow template (P88).

```sh
uv run augur anchor --check   # the in-sample reading from the committed ledger, as make eval runs it
```

## Does the two-week price order a whole leaderboard? (M27)

M23's surrogate held for one pair. If a market's price two weeks after the
freeze ordered every forecaster as the outcomes later do, a change to
Augur could be tested on a fresh ForecastBench set and read in two weeks,
with no leakage question at all. M27 scores every entrant ForecastBench
published on C4's sets (imputed forecasts dropped) on the 613 instances
still open at that point, under the outcome, the price, and a control
that knows nothing about the outcome: the median of the other entrants'
forecasts. Where two entrants differ by at least 0.02 Brier, the price
orders them as the outcome does in 98.5% to 99.9% of pairs, but the
crowd's median manages 77% to 99.8% of the same pairs. Below 0.02, where
a port's effect lives, the price agrees in only 67% to 81% of pairs. The
entrants shown the freeze value were not flattered (a median rise of 0
places), and Augur's rank moved at most 6. By the rule written before the
reading, the first port (a separate research brief for each forecaster,
nostreambot's idea, registered on the 2026-12-20 set) will be judged on
outcomes, not on the two-week price.

```sh
uv run augur surrogate --entrants --check   # no model call, about a minute
```

## A market price two weeks on as the endpoint (M23)

The problem this project exists for is that outcomes arrive months late.
For market questions there is an earlier signal: the market's own price
after the forecast was made. ForecastBench already scores unresolved
market questions against the crowd's price. M23 tests whether that keeps
a comparison between two forecasters honest. It reads the price of every
C4 Polymarket and Manifold instance 14 days after its freeze (663 prices,
keyless, each held by the leakage gate to that instant) and scores
registered pairs both ways, on the 442 instances still open at that
point. Augur against the base rate keeps its sign (+0.0219 on outcomes,
+0.0108 on the later price). The per-question spread falls to 0.678 of
the outcome's, so the n needed for a 0.01 difference falls by more than
half, and the reading comes about a month sooner. The catch is that the
surrogate halved the difference, and an agreement interval as wide as
the effect cannot rule that out. Three of four registered predictions
held. Until 2027-01-11 the command refuses the ledgers of the registered
comparisons, so none is read early.

```sh
uv run augur surrogate --check   # both endpoints for every pair, as make eval runs it
```

## What reading early costs (M19)

A forecast is scored only when its question resolves, so every reading
before a set has fully resolved sees the questions that resolved first,
and those are not a random sample: on C4 the first 10% to resolve had a
yes share of 0.469 against 0.333 overall, and Augur's Brier there was
0.277 against 0.224. M19 replays C4 as if read at 10%, 25%, 50% and 75%
resolved, against the whole set. The comparison suffers far less than the
level: Augur against the base rate, scored on the same early questions,
moves by +0.012 pooled, and its early 90% interval covered the final
value in 27 of 28 set-and-fraction cells, about as often as random
subsets of the same size. Two of three registered predictions failed (the
selection was weaker than predicted). One set shows the risk anyway: read
at half resolved it showed a clear loss to the base rate that the whole
set does not.

```sh
uv run augur earlyread --check   # the replay, as make eval runs it (no model call)
```

## A day-of-year arm, judged on outcomes that did not exist yet (M18)

The temperature questions are where M15's base rate loses to a coin. M18's
arm S asks, over each station's earlier years, how often the week around
the resolution day was warmer than the week around the due date, from
DBnomics observations each dated a day after its period, refused if dated
after the question's freeze and written to a backtest ledger first. A
control K knows only the calendar's sign. On the 799 corpus instances
already looked at, S scores 0.177 against a coin's 0.25 and is level with the
no-model entry "stat-v1" on its temperature instances; that is labelled a
replication. The test is 313 instances that resolve from 2026-11-28 to
2027-01-11, every arm's forecast pinned before the first outcome exists,
read once on 2027-01-11. M15's base rate, scored for the first time on the
two later sets, did worse than the Naive Forecaster there (a registered
prediction that failed).

```sh
uv run augur backtest dbnomics-series   # each station's earlier-year windows as of each freeze (keyless)
make resolve-seasonal                   # re-cut the published outcomes, re-score (registered on 2027-01-11)
```

Presets: `openrouter`, `groq`, `gemini`, `github` (each reads its own key
variable) and `ollama`; any other OpenAI-compatible host is
`AUGUR_ENDPOINT_<NAME>_URL` plus `_KEY_ENV`. `--submit` to MiniBench or
FutureEval refuses unless the first forecasting model is a hosted model in
the named frontier tier (`augur/llm/registry.py`), and a question whose
forecasts would have to fall back below that tier is skipped, not posted: a
weak forecast costs peer points that skipping does not.


## Results by milestone


Details, commands and raw output are in [RESULTS.md](../RESULTS.md).

| Run | Outcome |
|-----|---------|
| M27, every ForecastBench entrant under the outcome and the 14-day price (`augur surrogate --entrants`, no model, $0; P100 to P106 registered first) | 42,535 pairs over eight sets. Large pairs (outcome gap at least 0.02) ordered alike in 98.5% to 99.9% (P100 held), but a day-0 stand-in (the other entrants' median) manages 77% to 99.8% (post hoc); small pairs 67% to 81% (P101 held). Rank correlation 0.83 to 0.98 (P102 failed); day-0 0.60 to 0.90 (P104 failed); entrants shown the freeze value rose a median 0 places (P103 failed); Augur moved at most 6 (P105 held). Pairs of runs never shown the price fell to 88% in one set, so the briefings port (P106, registered on the 2026-12-20 set) is judged on outcomes |
| M26, three registered forecast sets for ForecastBench's tournament (`augur fbsubmit`; arm 1 no model, arms 2 and 3 on free routes, $0; P93 to P99 registered first) | Arm 1's file for the 2026-12-06 set is valid (1,492 forecasts, every id and date); 138 of its 250 dataset questions get 0.5 (no template history). On seen corpus sets the freeze value scores 0.1200 on C4's 920 market instances, behind the Naive (0.1067) and Imputed (0.1047) Forecasters, level with "statistical-v1" (+0.0024 [−0.0055, +0.0091]) and behind "stat-v1" (+0.0193); the dataset half beats Imputed by 0.056 and trails "stat-v1" by 0.036. P93 to P95 failed. Dry run of arms 2 and 3 on 40 market questions: 80 of 80 draws in time, 26.5 min, about 162 min projected for 245 (P99 held). P96 to P98 read from the organiser's scores after the 2026-12-20 and 2027-01-03 uploads |
| M25, the round's resolution file and the floor rule on the 2026-11-30 round (`augur resolve --skeleton`, `augur floor`, no model, $0; P89 to P92 registered first) | 60 lines: 0 filled by the code, 0 by hand, 60 open (56 forecast by both); n = 0 scored, "not yet decidable" for both candidates on 2026-12-09 (no outcome public); P90 held (only 2 of the 30 can ever be filled by the code), P89, P91 and P92 not yet readable |
| M24, a no-model numeric anchor from the series a question resolves on (`augur anchor`, keyless apart from the posts, no model, $0; P84 to P88 registered first) | In-sample on 97 titles of three rounds: 22 reached (12 quoted, 4 US prints, 6 counters), 21 forecast (P84, 15 to 20, failed); on 18 with an outcome, mean baseline score +24.44 (P86 held) and 16 of 18 inside the 10% to 90% band (P87 held); 0 leakage violations. P85 and P88 read on the 2026-12-14 round |
| M23, a market's price 14 days after the freeze as the endpoint for a comparison (`make backtest-surrogate`, keyless, no model, $0; P80 to P83 registered first) | On C4's 442 instances still open at freeze + 14 days, Augur − base rate is +0.0219 [-0.0072, +0.0519] on outcomes and +0.0108 [-0.0088, +0.0307] on the later price; gap -0.0111 [-0.0335, +0.0104]; spread ratio 0.678; P80 to P82 held, P83 failed (the head-count gap is narrower than ±0.02) |
| M22, Fall FutureEval in the shadow, read per day (`make shadow-read ROUND=fall-futureeval-2026`, no token, $0; P77 to P79 registered first) | A fake-server test of four whole ticks with both projects open: every MiniBench question served before any FutureEval one, each question and template once, nothing posted, FutureEval left unpolled when a run would pass `AUGUR_SHADOW_DAILY_CALLS`. Read 2026-11-30: no export holds a FutureEval run yet (`AUGUR_SCHEDULE=all` not in effect), so there is no switch and P77 to P79 are not yet readable; the refreshed snapshot has `opens_at` on all 203 questions, 50 opened in the 15 days from 2026-11-16 |
| M21, one base rate per question template on ForecastBench's dataset questions, and the composite X, pinned on 1,349 unresolved instances (no model, $0; registered 2026-11-30 before the pin) | Replication on seen data: the template rate scores 0.0435 on the corpus's 882 Wikipedia instances against 0.158 for the source rate; X scores 0.1643 on 4,398 instances against 0.1904 for M18's composite, and trails "stat-v1" by +0.0091 [−0.0029, +0.0209] on its 492 (was +0.031). On M18's hold-out X is still level with the Naive Forecaster (+0.0014), and on its ECB instances 0.5 beats T's fallback to the source rate by 0.112. 0 of the 1,349 pinned instances resolved yet; P73 to P76 read on 2027-01-11 |
| M20, the 2026-11-30 shadow round read from public data only (`make shadow-read`, no token, $0; P70 to P72 registered first) | Read 2026-11-29, before the round opened: chain since M17's merge 80 runs, median gap 30.3 min, 70 of 79 within 10 min of 30; one `shadow` job ran on GitHub (every step green, 0 questions listed); 0 leakage violations, 0 rows that are not dry runs; P70 to P72 not yet readable |
| M19, what a reading taken while only part of a set has resolved costs (C4's walk-forward set, 670 dated instances in 7 sets, Augur's committed raw forecasts, no model call, $0) | At 10% resolved the pooled yes share is 0.469 against 0.333 overall and Augur's Brier 0.2766 against 0.2238; Augur − base rate moves only +0.0124. The early 90% interval covered the final value in 27 of 28 cells (random order of the same size: 86.6% at 10%, 94.0% at 25%). P67 and P68 failed, P69 held. M16's progress reading was taken at 10.3% resolved, where C4's median gap is 0.055, half its own interval's width |
| M18, a day-of-year arm for ForecastBench's Meteo-France temperature questions (no model, $0; registered 2026-11-27 before any confirmatory outcome existed) | Replication on 799 seen instances: S 0.1771 against 0.25 for a coin, 0.3402 for M15's base rate and 0.2206 for the Naive Forecaster; level with "stat-v1" on its 48 temperature instances (−0.0002), behind "hybrid ensemble 1" (+0.072) and "model-4" (+0.096). Pooled over 4,398 corpus instances the base rate with S scores 0.1904 against 0.2200, but trails "stat-v1" by +0.031 on its 492, all of it on other sources. On the two later sets, never scored before, M15's base rate is worse than the Naive Forecaster (+0.0207, P66 failed). The 313 confirmatory instances: 0 resolved on 2026-11-27, read on 2027-01-11 |
| M16, the newer free reader against the current route on the same ForecastBench questions (2026-11-08 and 2026-11-22 sets, one draw, no retrieval, $0; progress reading of 2026-11-26) | On the 15 questions resolved so far the newer route is +0.033 Brier worse with an interval from −0.073 to +0.147: not decidable, and a 0.01 difference would need about 3,800 questions. It is twice as fast (median 19.3 s a call against 40.1 s). Both trail the freeze price on the same questions (0.279 against 0.431 and 0.464). The rule binds on 2027-01-11 |
| M15, ForecastBench's dataset questions with no model (4,398 instances, seven sets 2026-07-05 to 2026-09-27, $0; a backtest row in raw Brier, not a Brier Index) | The source's walk-forward base rate scores 0.2200 against 0.25 for always 50% and 0.2795 for ForecastBench's Naive Forecaster; the series arm on stocks adds nothing (+0.003), and no forecaster, the leaders included, beats 0.25 on stocks. The leaders score 0.155 and 0.129 and the no-model entry stat-v1 0.1739 on their instances, ahead of the base rate by 0.047 to 0.103: on Wikipedia rankings and, for hybrid ensemble 1 and stat-v1, above all on daily temperatures (their largest single source of gain), where a rate built over spring points the wrong way in autumn. Three of six predictions held; the base rate's gain over 50% missed its registered margin by 0.00001, so the follow-up blend does not open |
| M14, the pooled Q1 analysis, registered 2026-11-25 before the 2026-11-30 round (P47 to P51) | Nothing to pool yet: the shadow schedule has not run on GitHub (no `ledger` branch; the Tournament workflow's 35 ticks since 2026-11-19 were all cron, median gap 220.4 minutes, against a question's three-hour window). At the assumed spread of 32 points, a +5 lead needs 254 scored questions and +2 needs 1,583. Synthetic (seeded, no real data): re-reading the one-round floor rule after each of four 60-question rounds admits a no-lead candidate in 11.8% of seasons, and reading each round alone in 19.5%, against a nominal 5% (P50 and P51 held). P47 to P49 are read on 2027-01-11 |
| M13, dated news in the leak-free backtest (C2's 64 questions, the same free model, three draws, $0): arm O's sources plus at most three news sources a question (GDELT discovery bounded at the cutoff, text only from a Wayback capture at or before it) | 54 of 64 questions gained news seen in the 30 days before open (39 counting real articles only; one wire-digest page matched 26), and the judge rated none of the 99 news uses as leaking. Adding it did not help: G − O +0.006 [−0.010, +0.022] Brier, which rules out a Hindcast-sized gain (−0.055), so the registered verdict is *not the limit*. Four of six predictions failed (coverage was better than predicted, and there was no small gain). Discovery ran on a GKG title index, because GDELT's API refused this machine |
| M12, the statistical arm and the registered blend on C4 (671 walk-forward instances, $0, no model call); all four predictions held | Where the bot could read a price (480 instances), the primary candidate beats the model's raw forecast by −0.110 [−0.137, −0.084] Brier, and the price alone is still better than the blend (+0.023 [+0.008, +0.038]). On the 190 Metaculus-written instances, where there is no price, the base rate alone is worse than the raw model (+0.063 [+0.017, +0.107]), so the candidate leaves Augur's forecast unchanged there. On the 2026-11-16 round's 60 questions the series rule reaches 7 and forecasts 5; the live comparison is the 2026-11-30 round (To measure) |
| M10, the season so far (Q5): every MiniBench leaderboard read 2026-11-23, Fall FutureEval re-read 2026-11-30 | Augur has no entry in any round (0 scored forecasts; the floor refused the free models). The template on Augur's free model, `metac-nemotron-3-ultra+asknews`, averaged −7.66 [−14.51, −0.73] in MiniBench 2026-11-02, −2.55 in 2026-10-19 and −11.28 so far in Fall FutureEval, where rank 1 (Panshul42) averages 20.74 on 55 scored questions. Final ranks are re-read daily by the `Standings` workflow |
| M10, ForecastBench same-question row: Augur's backtest arms against every entrant's published forecasts on the same question instances (C1, C2, O, C4; $0, no model call) | Without retrieval the free model is an ordinary zero-shot LLM: on C2 it ranks 13 of 23 among ForecastBench's zero-shot runs shown no price (median difference +0.002 Brier), on C4 59 of 78, or 34 of 53 without ForecastBench's web-search runs (each entrant on only the sets it entered, and ForecastBench's runs renamed in July count as two entrants). Shown the price, 17 of 22 of those models beat it with an interval above 0. Researched as of open (64 questions), every one of the 16 external entries beats it, by a median of +0.083. A backtest placing, not a leaderboard rank |
| M9, does the fleet know when it does not know (Q6): draws already in the ledgers, 135 and 39 ForecastBench market questions, `nemotron-3-ultra:free` (and `nemotron-3-nano:free` for the model gap); every policy against constant shrinkage and the source-aware calibrator, fitted leave-one-out ($0) | No disagreement measure predicts a large error: draw spread AUROC 0.507 [0.405, 0.608] on 135 questions; research passes 0.53, the two-model gap 0.33 on 39. A plain constant shrink beats raw (−0.007 [−0.014, −0.000]); scaling it by disagreement adds −0.005, inside the interval. Skipping the most-disagreed quarter gains +7.3 points against forecasting everything but +0.8 [−3.0, +5.1] against skipping at random. Not resolvable at this n (an AUROC of 0.6 needs about 250 questions); the pre-registered label proved to mark hedged forecasts; the live test is registered by question-id parity and has 0 resolutions |
| M8, calibration learned from resolved history (Q4): 926 ForecastBench market questions over nine sets, `nemotron-3-ultra:free`, no retrieval; each question calibrated only on questions resolved before it opened ($0, 802 free calls) | By source first: the gain is all on Polymarket and Manifold (−0.041 and −0.051 Brier against raw); on the 190 Metaculus questions, the nearest to what the bot forecasts live, pooled Platt is 0.035 *worse* than raw [0.013, 0.054]. Source-aware maps (per-source, or partially pooled with a shrunk per-source intercept) cut that to +0.014 and +0.019 but are not shown to be no worse than raw (upper bounds +0.032, +0.043), so the live map is withheld from Metaculus questions and live forecasts go out raw. Overall, on 671 walk-forward questions, Platt is 0.022 better than raw [0.007, 0.037] and cuts calibration error 0.152 → 0.069; extremizing by 1.5 hurts (+0.015). Outcomes are dated by the markets' own APIs (ForecastBench's dates were close dates for 239 of the 536 markets) |
| M7, what carries the score (Q3): the first 40 of the same sample, `nemotron-3-ultra:free`, one factor at a time against the default, paired on the same questions ($0) | A second research pass on sub-questions: −0.0003 Brier [−0.025, +0.022] for 1.8 more calls a question. One, three, five or nine forecasters: within 0.002 of each other. Trimmed mean and mean of log-odds: within 0.0014 of the median. A smaller second model mixed in: +0.006 [−0.015, +0.026]. Extremizing by 1.5: 0.027 worse [0.009, 0.048], the only resolved effect. The live default is unchanged |
| M7, how many questions a difference needs: a planted improvement in resampled per-question differences, 1,000 studies per n | 80% power on 0.01 Brier at about 450 questions (research-change spread) to 1,340 (retrieval against none); 5 head-to-head points at about 270; FutureSearch's 0.010 lead at n = 1,810 is consistent with either. At 40 questions this backtest resolves only differences of about 0.03 Brier or more |
| M6, what leakage is worth (Q2): ForecastBench 2026-06-21, a fixed sample of 64 resolved questions, the same free model in every role, three draws, one shared query plan, Wikipedia revisions and Wayback captures ($0) | Brier: no retrieval 0.205; sources as of each question's open date 0.189, no better than none (−0.016 [−0.050, +0.017]); the same searches as of today 0.063, 0.142 better [0.074, 0.217], about the gap El Lahib et al. published (0.244 to 0.108). On the 47 priced questions, read as of open the bot trails the market price by 0.093 [0.013, 0.176]; read as of today it draws level with it (−0.046 [−0.117, +0.022]). A leaky backtest would have erased a real gap to the market |
| M6, a bounded research loop (3 searches, a written belief and open question after each) against the one-pass brief, the first 40 of the sample | 0.026 Brier worse [−0.005, +0.060], with 6 model calls a question instead of 4; not adopted (the replacement rule needs an interval below 0) |
| M5, the price alone against the bot: ForecastBench 2026-06-21, 101 resolved Polymarket and Manifold questions, the free model that answers live (`nemotron-3-ultra:free`), three draws, each price read as of the freeze ($0) | Brier: the market price alone 0.106; Augur without it 0.240; Augur shown the price 0.143, better than without by 0.097 [0.054, 0.144] but still 0.037 [0.003, 0.073] worse than the price it was shown; a fixed blend (⅓ Augur in log-odds) 0.129. On these questions the price alone beats every version of the bot, so its score is what the price gives it |
| M5, how often a live question has a market: 59 questions of the 2026-11-16 MiniBench round, judged by hand | 2 of 59 had a market about the same event; 0 showed the community prediction to the bot's token |
| M4, ForecastBench 2026-05-24, 139 resolved market questions, `qwen2.5:7b` with no retrieval, one draw, local CPU ($0) | Brier 0.2395 [0.1929, 0.2895]: no better than always 50% (0.2500) or the base rate (0.2406); the market price it never saw scores 0.1311, 0.108 better [0.058, 0.161]. Without sources a small model is a constant; not comparable to published ForecastBench systems |
| M4, scoring against Metaculus's own `score_math.py` (pinned commit) | Spot baseline and spot peer scores match to 1e-9 on 8 cases of every type, open tails included, after fixing one bug the check found (an out-of-range outcome scored 34.7 points too high) |
| M4, what a bot token sees of resolved questions | 0 of 80 resolved posts (two MiniBench rounds, Fall and Spring 2026) show a resolution, an aggregate or a score |
| M4, MiniBench 2026-11-02 standings (435 entries, 59 questions) | Rank 1 averaged 22.77 spot peer points a question, the best template bot 3.66, the community aggregates (of the bots themselves in MiniBench) 5.06 to 7.56, the median bot 50.0 summed over 19 questions; Augur has no entry (the floor has kept it out until a frontier model answers) |
| M4, shadow template on 3 bot-testing-area questions (same free model as Augur, unpublished, $0) | All three recorded; close to Augur's own forecasts on each; none resolved yet |
| M3, every question type in the bot-testing-area (free OpenRouter models, $0) | 11 of 11 forecasts accepted by the live API over two runs on the practice area's six questions (2 numeric, 2 discrete, 1 multiple choice, 1 binary; HTTP 201 each), each with a private comment |
| M3, MiniBench windows over 16 rounds | 954 questions, 47% not binary; every window since June exactly 3.00 h; median 0.67 h between opens |
| M3, GitHub's cron on 55 public bot repositories (2,813 scheduled runs) | Crons every 20 min or less ran on 5.0% of ticks (median 5.5 h between runs); the two on-time workflows: delay p50 9 min, p99 108 min |
| M3, cadence simulated on the measured windows and delays | Every 90 min catches 99.25% of 3-hour windows for about 979 billed min a month while private; throttled as most forks are, no cron catches over 43%, hence the dispatch-chain fallback |
| M2, OpenRouter's free-model limit, three burst sessions | Per key across all free models, fixed clock minutes; 24 to 25 accepted against an advertised 20 |
| Leakage and floor scan of every committed ledger | 0 violations |

Q1 (does Augur beat the same-model template?) is not yet resolvable: no
live question with both forecasts has resolved. Q5 (where it stands) has no
reading for Fall 2026: Augur has no scored forecast in any round, so it has
no rank and no prize; the [postmortem](postmortem-fall-2026.md) says
why and what the season's backtests found. The decision rule is
committed in PLAN.md; at an assumed per-question spread of 32 points (from
the Spring 2026 winner's interval, not yet measured on Augur) a 5-point
difference needs about 300 resolved questions.

