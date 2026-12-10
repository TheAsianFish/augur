# Augur

[![CI](https://github.com/TheAsianFish/augur/actions/workflows/ci.yml/badge.svg)](https://github.com/TheAsianFish/augur/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)

**A forecasting bot for Metaculus's AI tournaments, built so its backtests cannot cheat.**

Most AI forecasters that look accurate in backtests are quietly reading the
answer: their search returns pages written after the question closed. Augur
is built around stopping that, and around measuring every change before it
goes live.

- **Forecasts every question type** Metaculus asks (binary, numeric, discrete,
  multiple choice) with a fleet of research and forecaster agents on any
  OpenAI-compatible model, free models included.
- **A leakage gate** admits a source only on proof that it existed before the
  question's cutoff, enforced in code, in the database's own triggers and by a
  test over every committed run.
- **An append-only ledger** keeps every question, prompt, source, model call
  and forecast, so any forecast can be replayed and audited.
- **Shadow mode** forecasts live rounds without posting, beside Metaculus's
  own template bot on the same model, so the bot is judged before it is
  allowed to submit.

## Status

| | |
|---|---|
| Season | Fall 2026 is the shakedown. No scored forecast yet, on purpose: the bot posts only once a model clears the submit floor |
| Running now | Shadow ticks every ~30 minutes, unattended ([ledger branch](https://github.com/TheAsianFish/augur/tree/ledger)); the 2026-11-30 round closed with Augur and the template on 56 of its 60 questions, nothing posted |
| Next decision | The floor verdict on the 2026-11-30 round is not yet readable: on 2026-12-09 none of its 60 outcomes was public (they resolve 2026-12-10 to 12-12), so n = 0. 2026-12-14 is a shadow round unless a reading from a snapshot fetched by 2026-12-13 admits a candidate |
| Outside score | Three registered forecast sets for ForecastBench's own tournament (`augur fbsubmit`), validated against the organiser's format; the first upload is 2026-12-20, once the maintainer has registered |
| Target | Spring 2027 |

## What the backtests found

- **Leakage is worth more than the model.** The same free model scored a
  Brier of 0.189 with sources cut at the question's open date and 0.063 with
  today's sources: it looked 3x more accurate by reading the answer.
- **A free model alone is no forecaster.** With no retrieval, its Brier was
  0.2395, no better than always answering 50% (0.2500).
- **Scoring matches Metaculus.** Baseline and peer scores agree with
  Metaculus's own scoring code to 1e-9 on every question type.
- **The bar is high.** Rank 1 in the 2026-11-02 MiniBench round averaged
  22.77 points a question and the best template bot 3.66.

Every number has its command, model, date, cost and raw output in
[RESULTS.md](RESULTS.md). Each experiment is written up in
[docs/experiments.md](docs/experiments.md), the season in the
[postmortem](docs/postmortem-fall-2026.md), and the plan with its
pre-registered predictions in [PLAN.md](PLAN.md).

## Demo

```text
$ export AUGUR_FORECAST_MODELS=openrouter:nvidia/nemotron-3-ultra-550b-a55b:free,openrouter:inclusionai/ling-3.2-flash:free,openrouter:google/gemma-4-31b-it:free
$ export AUGUR_RESEARCH_MODELS=openrouter:inclusionai/ling-3.2-flash:free,openrouter:google/gemma-4-26b-a4b-it:free,openrouter:nvidia/nemotron-3-ultra-550b-a55b:free
$ augur forecast --tournament bot-testing-area --submit --reforecast
run run_53eeaa89f3784e2a8bbf (live) on metaculus:bot-testing-area
probe:
  openrouter:nvidia/nemotron-3-ultra-550b-a55b:free answered      939 ms  $0/$0 per M  listed 2026-06-04  below tier  [research+forecast]
  openrouter:google/gemma-4-31b-it:free             rate_limited 1524 ms  $0/$0 per M  listed 2026-04-02  below tier  [forecast]
  ...
estimated worst case $0.0000 a question, $0.0000 for 6 (caps $0.50 a question, $5.00 a run)

== What will be Donald Trump's net approval on December 31, 2026?
   https://www.metaculus.com/questions/43323/ (numeric)
   sources: 5 admitted, 0 rejected; members: median -22.0% (80% between -32.0 and -12.0) | ...
   combined: median -22.1% (80% between -32.5 and -11.7)
   submitted median -22.1% (80% between -32.5 and -11.7); posted this private comment:
   | **Forecast: median -22.1% (80% between -32.5 and -11.7)**, the average of the CDFs of 5 independent forecasts by ...

== Which party's nominee will win the 2028 US presidential election?
   https://www.metaculus.com/questions/46223/ (multiple_choice)
   combined: Democratic Party 48%, Republican Party 50%, Other 2%
   submitted Democratic Party 48%, Republican Party 50%, Other 2%; posted this private comment: ...

coverage: 6 listed; 6 forecast in time (6 submitted), 0 missed, 0 skipped, 0 failed; estimated cost $0.0000
```

A real run on free OpenRouter models (trimmed; the full output is
`data/runs/m3-live-bot-testing-area-2.txt`): one question of every type in
the practice area, soonest-closing first, each CDF and option set built to
Metaculus's validity rules and accepted. These models are below the
frontier tier, so the same command against MiniBench refuses before any
model call.

To record the demo as a GIF (no GIF is committed yet): install
[`vhs`](https://github.com/charmbracelet/vhs) and run `vhs docs/demo.tape`,
which types the quickstart's dry run below and writes `docs/demo.gif`; or
`asciinema rec docs/demo.cast -c "uv run augur forecast --tournament minibench"`.

## Quickstart

A dry run on a local model, no account and no key needed (checked from a
fresh clone with an empty environment: `data/runs/m10-fresh-clone-quickstart.txt`,
about 14 minutes on a 4-core CPU):

```sh
git clone https://github.com/TheAsianFish/augur && cd augur
uv sync                                                  # Python 3.12, from uv.lock
ollama pull qwen2.5:7b
uv run augur forecast --tournament minibench            # the committed sample question; prints what it would post
uv run augur ledger check augur.db                      # leakage and floor scan; exit 1 on a violation
```

Without the repository: `pip install augur-forecast` (once 0.1.0 is
published; RELEASE.md), or the container, which keeps its ledger on a
volume and takes secrets only at `docker run`:

```sh
make docker                                              # builds augur-forecast:0.1.0
docker run --rm --network host -v augur-data:/data augur-forecast:0.1.0 forecast --tournament minibench
```

Hosted models are configuration: an ordered chain per role, `endpoint:model`.

```sh
export OPENROUTER_API_KEY=...                            # Metaculus's sponsored key, or any key for :free models
export AUGUR_FORECAST_MODELS=openrouter:openai/gpt-5.1,openrouter:anthropic/claude-sonnet-5.5
export AUGUR_RESEARCH_MODELS=openrouter:nvidia/nemotron-3-ultra-550b-a55b:free
uv run augur models list                                 # prices, listing dates, tier; no calls
uv run augur models probe                                # one call per model: who answers right now
export METACULUS_TOKEN=...                               # the bot account's token
uv run augur forecast --tournament bot-testing-area --submit
```

After questions resolve:

```sh
uv run augur resolve --ledger augur.db                  # append resolutions; hidden ones are counted, not guessed
uv run augur score augur.db --cluster week               # scores, and paired intervals against every reference
uv run augur standings --round minibench                 # the round's leaderboard beside Augur
make eval                                                # offline: re-score the committed backtest, check RESULTS.md
```

## Architecture

```mermaid
flowchart LR
  MQ[Metaculus API<br/>or committed samples] --> RUN[runner<br/>skip, cap, budget]
  CRON[scheduled workflow<br/>stdlib poll first] --> RUN
  RUN --> PROBE[probe<br/>one call per model]
  PROBE --> ROUTER{router<br/>ordered chain per role,<br/>fallback, floor}
  CAT[OpenRouter model list<br/>prices, listing dates] --> ROUTER
  RUN --> RES[researcher<br/>plan queries]
  RES --> S[searchers as_of cutoff<br/>Wikipedia revisions, Wayback captures,<br/>GDELT news via Wayback (backtests),<br/>AskNews, market prices]
  S --> LED[(ledger<br/>SQLite, append-only)]
  LED --> GATE{leakage gate<br/>proven date <= cutoff}
  GATE -->|admitted only| BRIEF[one-pass brief, a second pass<br/>on sub-questions, or the loop]
  BRIEF --> FC[forecaster fleet<br/>5 draws by default; stances<br/>and models per member]
  FC --> MED[combine by type<br/>median by default; trimmed,<br/>log-odds, extremized]
  MED --> CAL[calibrator<br/>Platt map, only for the<br/>model it was fitted on,<br/>withheld from Metaculus questions]
  CAL --> VALID{Metaculus's<br/>validity rules}
  VALID --> CHECK{who answered<br/>in the tier?}
  CHECK -->|yes, or practice area| OUT[forecast + private comment<br/>posted or printed]
  ROUTER -.-> RES & FC
  RES & FC & PROBE & ROUTER --> LED
  OUT --> LED
  LED --> BR[ledger branch<br/>one JSONL export per run]
  BR -->|augur ledger import| LED
  TPL[shadow template bot<br/>real TemplateBot, unpublished] --> LED
  RESV[augur resolve<br/>Metaculus, ForecastBench, manual] --> LED
  LED --> SCORE[augur score<br/>Metaculus scores, paired<br/>clustered bootstrap, MDE]
  LB[leaderboard API] --> STAND[augur standings]
  BT[augur backtest<br/>clock pinned to open,<br/>or as of now: unrestricted] --> RES
  LED --> JUDGE[augur judge<br/>0-4 leakage rubric]
  JUDGE --> LED
  LED --> Q4[augur calibrate<br/>walk-forward: fit only on<br/>outcomes known at open]
  Q4 -.->|live map| CAL
  SCORE & STAND & Q4 --> REPORT[augur report<br/>RESULTS.md blocks, drift test]
```

The module map is in [docs/architecture.md](docs/architecture.md).

### The hard part

A backtest is only worth anything if no forecast could have read the answer.
In Augur a source enters a prompt only after it has been written to the
ledger and the gate has admitted it on **evidence** for its date (a wiki
revision's save time, a news provider's publish date from a query bounded at
the cutoff), never on a date the page states about itself. The rule is held
three times, so a bug in one layer is caught by the next:

1. `admit_source` in `augur/leakage.py` decides at run time.
2. SQLite triggers in `augur/migrations/0001_initial.sql` abort an admitted
   use of a source dated after its question's cutoff, an admitted undated
   source in a backtest, and a model call that cites a source the gate did
   not admit.
3. `tests/test_leakage.py` scans every ledger committed under `data/ledgers/`
   and plants one violation of each kind to prove the scan finds it.

M6 measures what the rule is worth (Q2): the same questions researched as
of their open instant and as of today, and a judge that reads every source
the forecasters saw for information from after the question opened. The
"as of today" arm is recorded in a mode of its own (`unrestricted`): its
cutoff is the moment it ran, so the gate and the triggers still hold, and
nothing in it can be scored as a backtest.

M2 adds a second rule held the same way: **a scored forecast comes only from
a frontier-tier model**, even when the models in front of it fail mid-run.
The router never walks a scored question's chain past the tier (it skips
the question and writes the refusal to the ledger); the runner checks the
routes that actually answered before posting; and `augur ledger check`
flags any submitted forecast whose members came from outside the tier.

M3 adds a third: **every posted forecast is one the server accepts, inside
its three-hour window.** A numeric answer is six percentiles; the server
wants 201 CDF points with a minimum and maximum step and exact or open
ends. `augur/distributions.py` builds to those rules, Hypothesis checks it
over arbitrary questions and answers, and the fake server re-checks every
body with its own transliteration of the server code. Each question has a
deadline from its close; work still running there is cancelled and charged,
and what finished is posted.

M8 holds the same rule for what the bot learns from its own record: **a
calibrator may only see outcomes that were known when the question it
corrects was opened.** Fitting a calibration map on all resolved questions
and scoring it on the same ones would leak the answers back in through the
map. `augur/q4.py` calibrates each question only on outcomes known before
the day it opened. An outcome is dated on evidence, as a source is: the
later of the dataset's resolution date and the market's own resolution
time, because the dataset's date proved to be the close for 239 of the 536
markets. `check_time_order` refuses
any fit that would see a later outcome (a test proves a leaky history rule
is refused), and the snapshot records the latest resolution every fit saw
so `make eval` can re-check it.

M9 turns the same suspicion on a result that would look good. The model's
log-odds are worth a third of their face value, so any rule that pulls
forecasts toward 50% beats raw. A rule that shrinks *by disagreement*
therefore counts only if it beats, on the same questions, a constant shrink
of the same strength and the source-aware calibrator; a rule that skips
disagreed questions must beat skipping as many at random. Measured that
way, every apparent gain disappeared into its control.

## Design decisions

| Decision | Chosen | Alternative | Why |
|----------|--------|-------------|-----|
| Metaculus access | Own `httpx` client | `forecasting-tools`' `ForecastBot` | Every request must land in the ledger and be explainable. |
| Model hosts | One OpenAI-compatible provider over plain `httpx`; a host is a base URL and a key variable | One class per host, or the `openai` SDK | Credits moved from a Metaculus proxy to an OpenRouter key in a week; the next move is a config change. One HTTP stack to mock and record. |
| Fallback | Ordered chain per role; rate limit cools a route, a spent key or dead model disables it for the run, an empty answer moves only that call | Retry the same model; a single model | Free tiers fail often (Google's free Gemma models answered upstream 429s through most of M2's and M3's runs, RESULTS.md M2); a question is open for 3 hours. |
| Prices | OpenRouter's model list; a billed model with no price is not called | M1's rule: unknown models priced above frontier rates | M1's rule would have charged every free OpenRouter model at $15/$75 per million, so the caps could stop a run that cost nothing; refusing an unpriced model is safe both ways. |
| Model dates | OpenRouter's listing date as the release date | Hand-written dates for every hosted model | A model cannot be listed before it exists, so the listing date only excludes more backtest questions. |
| Limits | Measured by `augur models probe --burst`, recorded in the ledger | Documented numbers | The free limit turned out to be per key across models, enforced loosely above the advertised 20 a minute, plus a separate upstream limit with no headers. |
| Ollama | Its native API | Its OpenAI-compatible `/v1` | `/v1` cannot set the context window per request and silently drops the start of long prompts (M1). |
| Source dates | Evidence only (revision, capture, bounded publish date) | Page metadata | Audits show self-reported dates leak. |
| Ledger | SQLite, append-only by trigger | DuckDB, PostgreSQL | Tens of thousands of rows, one writer, ships with Python. |
| Aggregation | Binary: median of 5 draws. Multiple choice: per-option median, renormalised. Numeric and discrete: the mean of the members' CDFs | Mean; median of each percentile | The median is robust to one wild draw. A mixture of valid CDFs is valid by construction and keeps the members' disagreement as spread instead of inventing a confident consensus. M7 measured the alternatives on nine draws: trimmed mean and mean of log-odds tie with the median, extremizing loses 0.027 Brier, so the median stays. |
| Percentiles to a CDF | Linear between six stated percentiles in Metaculus's unscaled space, exponential tails, isotonic repair of a non-monotone answer, then the least uniform mixing that clears the server's minimum step | Asking the model for 201 numbers; a parametric fit | The server's rules are hard constraints (minimum and maximum step, exact or open ends); building to them, and checking against an independent transliteration in the fake server, means no live forecast is rejected. |
| Deadlines | Each question stops at its close less 5 minutes (never past the run's own deadline); draws still running are cancelled and charged the worst case; the finished ones are posted | One timeout for the whole run | A MiniBench question is open for 3 hours; a forecast posted after close scores nothing, and a cancelled request may still be billed. |
| Schedule | Cron every 90 min on two offset lines, plus a self-dispatch chain (30 minutes by default in shadow mode, `AUGUR_CHAIN_MINUTES` to change it) on a public repository | Cron every 20 to 30 min, as many bots use | Measured: GitHub dropped about 95% of short-interval ticks on public bot repositories, and every 30 min would bill more than the shared allowance while private. A `workflow_dispatch` from the job's own token is not subject to the scheduler. |
| Market prices | The market's own API as of the cutoff (Manifold's last bet, Polymarket's last history point, Kalshi's last candle), filtered client-side too; dated by that trade or point | ForecastBench's published freeze value; today's price | A price is a source like any other and must pass the leakage gate. ForecastBench's own value sometimes matches a price from hours after the freeze (M5). |
| Using a price | Shown to the model as a source; blended (⅓ Augur, ⅔ price in log-odds, a weight fixed in advance) only with the question's own community prediction | Blending any similar market; fitting the weight | A searched market may ask something different. A fitted weight on 101 questions would be tuned to them. Both turned on only because rules stated before the run held. |
| Live record | Each scheduled run pushes its ledger as JSONL to a `ledger` branch, one new file per run | Actions artifacts | Artifacts expire; M5's replay evaluation needs every live source forever. |
| Submit floor | Live tournaments need a frontier-tier hosted model | Submit whatever model answers | An expired key must never post small-model forecasts. |
| Comments | Private, rendered from the members' own reasoning | Boilerplate | Prize rules require the reasoning that produced the forecast. |
| Template baseline | Metaculus's real `TemplateBot` (optional `baseline` extra), unpublished, every role on Augur's model | Reimplementing its prompt | "Beats the template" must not mean "beats my copy of it", and the model must be the same so the difference is the pipeline. |
| Comparisons | Paired per question, bootstrap over clusters (question, opening week), 10,000 resamples, seeded; the detectable effect printed beside every interval | Unpaired means, or a t-test | Pairing removes question difficulty; questions that move together are not independent; the detectable effect keeps "no difference" apart from "could not tell". |
| Checking the scores | Against Metaculus's own `score_math.py` run on fixed cases (outputs committed) | Against the API's per-question scores | The API hides resolutions and scores from a bot token (0 of 80 resolved posts). The code check found an open-tail bug that hand-computed cases had not. |
| Judging a disagreement policy | Against constant shrinkage, the source-aware map and (for skip) random skipping, all fitted leave-one-out on the same questions | Against raw | Raw is overconfident everywhere, so any shrink beats it: a constant shrink did (−0.007 [−0.014, −0.000]), and skipping the most-disagreed quarter gained +7.3 points against raw scoring but +0.8 [−3.0, +5.1] against random skips. |
| Calibration | A Platt map fitted on the free model's resolved backtest history, applied only when every member answered from that model, before the exact-price blend, and withheld from Metaculus questions until a map is shown to be no worse than raw there | One map for every model; isotonic; no calibration; a per-source map | Calibration belongs to a forecaster: the free model's log-odds are worth about a third of what it states (slope 0.32), which says nothing about a frontier model. Platt and isotonic both passed the rule on 671 walk-forward questions; Platt by more, with two parameters instead of a step per block. |
| Changing a default | Only if the paired interval against the default lies below 0, or a cheaper variant's upper bound is under +0.01 Brier (fixed before M7's run) | Adopting whatever scores best on the backtest | At 40 questions most differences are noise; a rule written first keeps a lucky draw out of the live bot. |
| Release | PyPI by trusted publishing from a `v*` tag, behind a `pypi` environment; the publish job is the only one with `id-token: write` and never runs on a manual dispatch | An API token in a repository secret | No long-lived credential to leak; a dry run (`workflow_dispatch`) exercises every step but the upload. |
| README numbers | A test fails if the README or the postmortem states a number RESULTS.md does not | Trusting the copy | The README is what an interviewer reads; six of its numbers had drifted from RESULTS.md before the test existed. |
| RESULTS.md | Prose plus blocks rendered from the committed ledgers; a test fails if the file differs from a fresh render | Hand-copied tables | A number in the report cannot drift from the data it came from. |

## Results

The headline findings are [above](#what-the-backtests-found); the full table,
one row per experiment, is in [docs/experiments.md](docs/experiments.md#results-by-milestone)
and every number's command and raw output in [RESULTS.md](RESULTS.md).

## Known limits

- Wikipedia's search ranks today's index, so *which* pages are chosen can
  reflect later events even though each page's *text* is the revision as of
  the cutoff. Old revisions are also rendered with today's templates. M6's
  judge audits what the forecasters were shown for the residual.
- M6 is one free model on one ForecastBench set. The Wayback archive refused
  or timed out on many connections from the build machine, so most backtest
  sources are Wikipedia revisions. Past Metaculus tournaments cannot be a
  backtest corpus with a bot token (it sees no resolutions).
- No frontier model has answered yet: the only key here has a $1 limit that
  may not be the sponsorship, so only free models were called. Until a
  frontier model answers, the floor keeps the bot out of scored
  tournaments, so no MiniBench forecast has been posted. The tier was
  reviewed in M3 (GPT-5.4 and Claude Opus 5 admitted on cited results).
- Groq, Gemini and GitHub Models are configured but not exercised (no keys).
  AskNews is wired but unverified without keys.
- Date questions are listed and skipped (MiniBench had none in 16 rounds).
- The scheduled workflow runs on GitHub in shadow mode only (it posts
  nothing). The submitting path has run by hand against the practice area
  and under `act`, never from a scheduled run; the anchor step (M24) has
  not yet run on GitHub.
- A bot token sees no resolution on scored tournaments, so live questions
  are resolved by hand (`augur resolve --manual ... --evidence URL`) until
  Metaculus shows them; scoring itself is checked against Metaculus's code.
- The ForecastBench number uses one forecaster draw (CPU time), market
  questions only, and no retrieval; it is not comparable to published
  ForecastBench results with search and frontier models.
- The M5 replay is one free model on ForecastBench market questions, where
  every question is itself a market: the best case for prices. Live, most
  MiniBench questions have no market (2 of 59), and a bot token sees no
  community prediction, so the blend will rarely fire. Research depth waits
  on resolved live questions (none yet).

- The calibrator is fitted on one free model with no retrieval. Live
  forecasts are researched, and scored ones come from a frontier model
  under the floor, so the live map applies only where its own model
  answers, and not on Metaculus questions, where no map has yet been shown
  to be no worse than raw; a frontier model's forecasts stay raw until it
  has resolved history (the release gate keeps it off C4's earlier sets).
- Spring 2027's FutureEval project id is not known yet; the schedule polls
  Fall 2026 (`33121`) until `AUGUR_FUTUREEVAL` is set. That variable steers
  the scheduled poll and dispatches only: `augur forecast --tournament
  futureeval` and Q6's live count still mean `33121`, so pass the Spring id
  itself (`--tournament <id>`) and add it to `q6.LIVE_PROJECT_IDS`.
- The ForecastBench same-question row compares a backtest with live
  entries: the entrants forecast in real time with their own tools, so it
  places the model and harness, it does not rank Augur on ForecastBench.
- No demo GIF is committed; `docs/demo.tape` records one with `vhs`.
- Q6's backtest is 39 to 135 questions of one free model on market
  questions; an AUROC of 0.6 needs about 250 questions to clear 0.5. Its live half waits on resolved shadow-round or
  scored questions.

## Roadmap

Spring 2027: the maintainer approves a floor route (the proposed rule and
the cost of a round on each admitted model are in RESULTS.md), sets
`AUGUR_FUTUREEVAL` to the Spring project; the shadow template runs beside every round, and
Q1, Q5 and Q6's live half are read from the ledger branch as rounds resolve.
The first experiment on a frontier model is the agentic research loop,
the largest outside effect Augur has not shown on its own questions.

Milestones: M1 (done) one question end to end; M2 (done) one OpenAI-compatible provider with probed model chains, and the
repository public at its merge; M3 (done) every question type, a deadline
per question, the scheduled workflow and the durable ledger; M4 (done) scoring checked against Metaculus's code, the shadow template, standings and the
first scored number; M5 (done) market
prices as of the cutoff and the replay evaluation against the price; M6 (done) the leakage-proof
backtest, what leakage is worth, and a first research loop; M7 (done) the fleet and its ablation, with the power curve; M8 (done) calibration from resolved history; M9 (done)
"does it know when it does not know", against controls for overconfidence; M10 (done) release (package, container, release workflow), the
season's standing, the ForecastBench same-question row and the postmortem; M11 (done) an unattended
shadow round against the same-model template, and the rule that decides whether the free model may
be submitted; M12 (done) a forecast with no model in it and one registered blend; M13 (done) dated news in the
backtest, and the same-model agent-against-template pairs in FutureEval; M14 (done) a pooled analysis of the shadow
rounds, registered before the first one opens; M15 (done) ForecastBench's dataset questions with no model, against the
leaderboard's own baselines on the same instances; M16 (done) a newer free model on the same questions, under a rule
for choosing the default route (its registered reading is 2027-01-11); M17 (done) the shadow round on by
default, with no repository variable to set; M18 (done) a day-of-year arm for temperature series, judged on
outcomes that do not exist yet (its registered reading is 2027-01-11); M19 (done) what a reading taken from the first questions to resolve costs; M20 (done) the 2026-11-30 shadow round read from
outside by one command (ticks, spacing, coverage by day, the cause of each miss); M21 (done) one base rate per question
template on ForecastBench's dataset questions, pinned before the outcomes exist (its registered reading is 2027-01-11); M22 (done) Fall
FutureEval in the shadow schedule's reading, per day; M23 (done) whether a market's price two weeks after the freeze can
stand in for the outcome when two forecasters are compared; M24 (done) a no-model numeric anchor from the series a
question resolves on, as a reference row in every shadow tick; M25 (done; the verdict waits on the round's outcomes) the resolution file's skeleton and the
first floor verdict; M26 (done; the uploads are the maintainer's) three registered arms for ForecastBench's own tournament, scored by its organiser; M27 (done; the port's reading waits on its set's outcomes) whether
the two-week price orders a whole leaderboard the way outcomes do (it does for large differences, not reliably for the small ones a port makes), and the first port registered on an open question set.
Details in [PLAN.md](PLAN.md).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

MIT. The numeric anchor (M24) follows the no-model band described in
nostreambot's `docs/numeric_pipeline.md`
([No-Stream/metaculus-bot](https://github.com/No-Stream/metaculus-bot), MIT),
re-implemented from the description; see [NOTICE](NOTICE).
