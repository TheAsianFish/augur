# Augur: plan

## Goal

**The problem.** A forecast about a real event is scored only after the event
happens, often months later, so a team building an AI forecaster cannot tell in
time whether a change helped, and most forecasters that look accurate in
backtests quietly read the answer in news written after the question closed.

Both halves are measured facts, not worries:

- **Slow, noisy feedback.** In Metaculus's Spring 2026 bot tournament the ten
  best bots averaged 13.2 to 18.9 spot peer points per question with intervals
  about 8.5 points wide (the winner covered 288 questions): after three months, no bot was
  clearly separated from the next
  ([results](https://www.lesswrong.com/posts/wZBbDqzfBjYG58CxK)).
- **Leaky backtests.** An audit of Google's `before:` filter on 393 resolved
  Metaculus questions found a page with major post-cutoff information for 71%
  of questions and a direct answer for 41%; feeding those pages to a
  forecaster moved its Brier score from 0.242 to 0.108
  ([El Lahib et al., ACL 2026](https://arxiv.org/abs/2602.00758)). The paper
  recommends frozen, time-stamped snapshots. FutureSearch's closed
  "pastcasting" environment does that (a frozen crawl per question,
  [Bench to the Future](https://arxiv.org/abs/2506.21558)); no open-source
  bot I found does.

**What Augur is.** A fleet of research, forecasting and calibration agents
that enters Metaculus's FutureEval bot tournament ($50k per season) and the
two-week MiniBench rounds, where it is scored on the same questions as about
110 other bots and Metaculus's own template bots. Around the fleet sits the
part I think is the actual contribution: a **ledger** that stores every
question, prompt, source (with the evidence for its date), forecast and
resolution, and a **backtest that cannot leak by construction**: every source
must prove it existed before the question opened, every model must have been
released before the question opened, and a test fails the build otherwise.
Each change is judged on that backtest first and live second.

**Why it is interesting.**

1. The score is an outside result: a public leaderboard I do not control.
2. The backtest's honesty is itself measured (Q2): the same forecaster, the
   same pages, once as they were when the question opened and once as they
   are today.
3. The live ledger doubles as a frozen corpus. Research captured while a
   question was open is leak-free forever, so a new prompt or aggregation rule
   can be replayed against it the day the question resolves.
4. The statistics are the hard part and are stated up front: with 60
   questions per MiniBench round, what difference between two bot versions is
   detectable at all?

**What already exists, and what is different.** Metaculus ships a
[template bot](https://github.com/Metaculus/metac-bot-template) on
[`forecasting-tools`](https://github.com/Metaculus/forecasting-tools) (0.3.7,
2026-11-14): one research call, five forecasts, median. Open-source entrants
(nostreambot, Panshul42's Q2 2025 winner) add model ensembles and more search.
`forecasting-tools` has a benchmarker, but it scores against the community
prediction on open questions, not resolutions. The closest prior work is
FutureSearch's: pastcasting on frozen web snapshots and paired bootstrapped
comparisons, with a lead it reports as real at about 1,800 questions (0.010
Brier, plus or minus 0.003, n = 1,810)
([Iterating on a forecaster](https://futuresearch.ai/iterating-on-a-forecaster),
2026-07-10). It is closed: the corpus, harness and bot are not public. I did
not find an open-source bot whose backtest enforces source dates as a
failing test, measures its own leakage on the same questions, or reports the
smallest improvement its question count can detect. Augur is not a better
prompt; it is an open version of that measurement apparatus plus a bot that
is developed with it.

## Questions

Each question has a prediction written here before any run, the milestone
that answers it and the number it produces. A prediction that fails is
reported as failed.

| # | Question | Prediction (fixed now) | Milestone | Number |
|---|----------|------------------------|-----------|--------|
| Q1 | Does the bot beat the Metaculus template bot on the same questions? | Yes, but not resolvably in one MiniBench round: the interval on about 60 questions will include 0. | M3 (live), M4 (first scored report) | Mean head-to-head score (100 × ln(p_augur / p_template) on the outcome) against a shadow run of the real template on the same live questions, with a paired bootstrap interval; and the leaderboard peer score beside the `metac-*` bot using the same model. |
| Q2 | How much of a backtest's accuracy is leakage? | Unrestricted retrieval improves Brier by at least 0.05 on the same questions; the date-cut arm is no better than "no retrieval" by more than 0.02. | M6 | Brier and log score for three arms (no retrieval, sources as of the open date, sources as of today) on the same resolved questions, paired intervals, and the share of admitted sources a judge still flags. |
| Q3 | Which part carries the score: research depth, number of forecasters, model mix or the aggregation rule? | No single factor is resolvable at the table's n. Research depth has the largest point estimate of the four, but on leak-free sources it stays inside Q2's bound (under 0.02 Brier against no research); forecasters beyond 5 add less than the noise; extremizing by a fixed factor hurts. | M5 (replay, hosted models), M7 (backtest) | An ablation table on the leakage-proof backtest (one factor changed at a time, paired bootstrap intervals), with the minimum detectable effect at the table's n printed beside it. |
| Q4 | Can calibration be learned from the bot's own resolved history? | Not with fewer than about 200 resolutions: Platt and isotonic fitted on past questions will not beat raw on later ones (interval includes 0), and isotonic will be worse than Platt. | M8 | Reliability diagram, expected calibration error, Brier and log score, raw against each calibrator, fitted only on questions that resolved before each test question opened. |
| Q5 | Where does the fleet stand against the frontier? | Above the median bot and above the best same-model template bot; below the top 10. | M4 (first standing), M10 (final) | Rank and average spot peer score with interval in each MiniBench round and in FutureEval, the gap to the best template bot, the best open-source bot and rank 1, the gap to the pro baseline where Metaculus publishes it, and prize money if any. |
| Q6 | Open: does the bot know when it does not know? | Disagreement among forecasters predicts the final forecast's error with AUROC above 0.6, and shrinking high-disagreement forecasts toward the prior improves the backtest score by less than the detectable effect. | M9 | AUROC of disagreement against error (Brier above the median), and the change in score from shrink and from skip policies on the backtest, then live on a pre-registered half of questions split by question id. |

**Q1's decision rule, committed 2026-11-19 before any live round resolves.**
The comparison is `augur score` on every resolved live question that has
both Augur's posted forecast and a shadow template forecast from the same
model (`augur baseline`): the mean head-to-head score, Augur minus the
template, with its paired bootstrap interval clustered by opening week.

- **Target:** +5 points per question, the smallest gain over its own
  baseline among Fall 2025's top five scaffolds (Metaculus notebook 43337).
- **Held:** the interval's lower bound is above 0.
- **Failed:** the interval's upper bound is below 0, or, after both
  remaining Fall MiniBench rounds have resolved, the point estimate is
  negative even though the interval includes 0. A negative estimate after
  both rounds means the pipeline subtracts value, and the next milestone
  diagnoses why before any fleet work (M7).
- **Not yet resolvable:** anything else, reported with the interval and
  the detectable effect at that n.

The same rule and report apply against the community prediction where the
API shows it (it does not to a bot token on scored tournaments; M4).

**M5's predictions and decision rules, committed 2026-11-19 before any
replay run.** The replay evaluation compares arms on the same resolved
binary questions. The arms:

- **(a) price-only:** the market's price as of the cutoff, no model;
- **(b) Augur without prices:** the forecaster draws on the recorded
  research (none for ForecastBench), median;
- **(c) blend:** a fixed log-odds blend, one third Augur (b) and two
  thirds the price (a), both clipped to [0.01, 0.99]. The weight is
  AIA Forecaster's, fixed now and never fitted;
- **(d) Augur with prices:** the same forecaster, with the market source
  shown to it as the first source of the brief, median.

The settings arms come from (b)'s own draws, with no new calls: 1 draw
against 3, and the median against the mean, the mean of log-odds and
extremized log-odds (factor 1.5, fixed now).

The corpora:

- **C1:** ForecastBench 2026-05-24, 139 market questions. Arm (b) is
  M4's `qwen2.5:7b` run (1 draw, no retrieval); arms (a) and (c) only.
- **C2:** ForecastBench 2026-06-21, market questions resolved to 0 or 1
  (frozen 2026-06-11). Arms (a) to (d), 3 draws, on
  `nvidia/nemotron-3-ultra-550b-a55b:free`. That model answered most of
  the bot's live forecasts in M3, and it was listed on 2026-06-04, before
  the freeze, so the release gate admits it.
- **C3:** live questions in the committed ledgers that have resolved. On
  2026-11-19 that is none, so C3 is the harness plus a count of 0.

The price comes from the market's own API as of the freeze instant (a
Manifold bet, a Polymarket price-history point). The Metaculus community
prediction is hidden from the bot's token, and INFER has no public price
API, so those questions have no usable price.

Predictions:

| # | Prediction | Corpus |
|---|------------|--------|
| P1 | The price alone beats Augur without prices: the interval of Brier(b) − Brier(a) is above 0. | C1, C2 |
| P2 | The blend beats Augur without prices: the interval of Brier(c) − Brier(b) is below 0. | C1, C2 |
| P3 | Against the price alone, the blend is worse on C1 (point estimate; a near-constant model only pulls the price toward 50%), and within ±0.01 Brier on C2 (the interval includes 0). | C1, C2 |
| P4 | Showing the price to the model (the market searcher's effect, which the survey scores at r = +0.34) improves Brier by at least 0.03, with an interval of Brier(d) − Brier(b) below 0. The model still under-uses the price: the point estimate of Brier(d) − Brier(a) is above 0. | C2 |
| P5 | The as-of price matches ForecastBench's recorded freeze value within 0.01 on at least 90% of priced questions. A usable exact price is found for at least 90% of Polymarket and Manifold questions, 0% of Metaculus and INFER questions. On live MiniBench questions (search, not an exact match), a similar market about the same event is the top hit for under 25% of a round's questions, judged by hand. | C2, MiniBench 2026-11-16 |
| P6 | Three draws against one: \|ΔBrier\| < 0.01, interval includes 0. Mean of log-odds against the median: \|ΔBrier\| < 0.005. Extremizing at 1.5 is worse than the median (point estimate), with an interval that includes 0. | C2 |

Research depth cannot be varied on C1 or C2, which have no retrieval. It
runs on C3 once live questions resolve.

**Decision rules** (M7's replacement rule: a variant replaces the default
only if its paired interval against the default excludes 0 in its favour,
or it is no worse and cheaper; neither variant here is cheaper):

- **Markets searcher:** it becomes the live default only if the interval of
  Brier(d) − Brier(b) on C2 lies below 0. Until then it is behind
  `--markets`.
- **Blend:** it enters the live default only if (c) is not worse than (b) on
  C2, with the interval of Brier(c) − Brier(b) lying below 0. Live, it
  applies only to an *exact* price of the same question. On Metaculus that
  is the question's own community prediction, where the API shows it to the
  bot. A similar market found by search is shown to the model and never
  blended.

**What these corpora can and cannot say.** On C1 and C2 every question is
itself a market, so the exact price exists by construction. That is the
best case for prices; most MiniBench questions are not markets (P5), so
C2's price-only score is an upper bound on what prices bring live. A
finding on C2 is a finding about one free model on one question set.

**M5's results (2026-11-19; RESULTS.md, the predictions above unedited).**
P1 held on C1 and C2: the price alone (C2 0.106) beats Augur without it
(0.240). P2 held on both: the blend is 0.111 better than Augur on C2. P3
held on C1 and failed on C2 (the blend is 0.023 worse than the price, the
interval [−0.001, +0.047] includes 0 but the point is outside ±0.01). P4
held: shown the price, Augur improves by 0.097 [0.054, 0.144] and still
trails the price by 0.037 [0.003, 0.073]. P5's first two parts failed as first
measured (a seven-day staleness cut priced 85 of 101 Polymarket and
Manifold questions, 75 of those 85 within 0.01 of ForecastBench's value)
and held only after a change made once the data were seen (Manifold
exempted from the cut: 101 of 101 priced, 91 of 101 within 0.01); 0 of 37
Metaculus and INFER priced, and its third part held (a same-event market
for 2 of 59 MiniBench questions). P6: one
draw against three failed (the first draw, 0.022 worse [0.004, 0.044]); the log-odds mean
and extremizing parts held. Under the decision rules both the markets
searcher and the exact-price blend became the live default (`--no-markets`,
`--no-blend`). C3 still has no resolved question, so research depth is not
yet measured on live research.

**M6's predictions and decision rules, committed 2026-11-20 before any
M6 run.** Q2's prediction above stands unedited; this fixes how it is
tested, and adds the judge, the research loop and the edge over the price.

The design:

- **Corpus:** C2 again (ForecastBench 2026-06-21, market questions resolved
  to 0 or 1, frozen 2026-06-11 00:00 UTC, 138 eligible), so the
  no-retrieval arm already exists. The sample is fixed now: the first 64
  eligible questions in question-id order (`--sample 64`; the id is a hash
  of source and id, so the order is unrelated to topic or outcome). The
  loop runs on the first 40 of those 64.
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b:free` (listed 2026-06-04,
  before the freeze) for every role, 3 draws, median, as in C2. The
  release gate now checks every route and role at call time, not only the
  first answering model.
- **Searchers:** Wikipedia (the revision current at the cutoff) and
  Wayback (the newest capture at or before the cutoff of each non-market
  URL the question names; market pages are left out, since the price is
  M5's arm). AskNews is not available here.
- **Queries:** planned once per question, as of its open instant, and
  shared by every arm (`--plan-out`, then `--queries`), so the arms differ
  only in the instant the searches read (or in the loop).
- **Arms:** N, no retrieval (M5's C2 arm (b)); O, one pass as of open;
  T, one pass as of the moment the run reaches the question (an
  `unrestricted` run, never scored as a backtest); L, the research loop as
  of open, at most 3 searches, each followed by a written belief, what is
  still unknown and the next query.
- **Judge:** the same free model with El Lahib et al.'s 0 to 4 rubric,
  given the question, the cutoff, the resolution and every source the
  forecasters were shown; "major leakage" is a score of 3 or 4, as in
  the paper.
- **Hand labels:** 40 sources, 20 from O and 20 from T, drawn by a hash of
  the source id before any judge score is read, labelled from the source
  text against the question and its outcome.

Predictions:

| # | Prediction |
|---|------------|
| P7 | Q2 as written, tested on the 64: Brier(N) − Brier(T) is at least 0.05 with the interval of Brier(T) − Brier(N) below 0 (held if both); Brier(N) − Brier(O) is at most 0.02 (held if the point estimate is). |
| P8 | The judge flags major leakage (a source at 3 or 4) for at least 30% of T's questions and fewer than 10% of O's (the residual leak rate). |
| P9 | The judge agrees with the hand labels at a quadratic weighted kappa of at least 0.6 and on "3 or 4" against "0 to 2" for at least 85% of the 40. |
| P10 | The loop is within ±0.02 Brier of the one pass on the 40 (interval of Brier(L) − Brier(O) includes 0), and costs more model calls a question. |
| P11 | Edge over the price, on priced questions: N, O and L are all worse than the price as of the freeze (interval of arm − price above 0); T's point estimate is above 0 too. |

**Decision rules.** The loop becomes the live default only under M7's
replacement rule (interval of Brier(L) − Brier(O) below 0). Every priced
table headlines the edge over the price, with priced and unpriced
questions reported apart. What these numbers cannot say: they are one
free model on one question set; El Lahib et al.'s leaky arm keeps only
documents their judge rated 3 or 4, while T is naive retrieval as of
today, so T's gap is expected to be smaller than their 0.244 to 0.108.

**M6's results (2026-11-20; RESULTS.md, the predictions above unedited).**
P7 held both ways: researched as of today the bot scores 0.063 against
0.205 with no retrieval (0.142 better [0.074, 0.217], about El Lahib et
al.'s 0.136), and as of open 0.189, no better than none by more than 0.02
(−0.016 [−0.050, +0.017]). P8 held: the judge found a source at 3 or 4
for 40 of 64 questions in T and 1 of 64 in O (a June Wikipedia revision
rendered with a November "as of" count). P9 is not yet tested: it is
stated against hand labels, and the 40 labels are a provisional rating by
a second model (against it, kappa 0.90 and 39 of 40 on "3 or 4"); the
hand labels are under To measure. P10 failed: the loop was 0.026
worse than the one pass [−0.005, +0.060] for 6 calls a question instead
of 4, so the one pass stays the default. P11 held for N, O and L (each
worse than the as-of price) and failed for T, whose point estimate is
below the price (−0.046 [−0.117, +0.022]): the leak alone makes the bot
look level with the market. Past Metaculus tournaments could not be a
corpus (a bot token sees no resolutions; 0 of 269 resolved posts kept).

**M7's predictions and decision rules, committed 2026-11-21 before any
M7 run.** Q3's reconciled prediction above stands unedited; this fixes how
it is tested.

The design:

- **Corpus:** the first 40 questions of M6's fixed C2 sample (the loop's
  40), so every M7 arm sits beside M6's N, O and L on the same questions.
  Binary market questions only: aggregation rules for multiple choice,
  numeric and discrete questions are built and unit-tested, but this
  corpus cannot score them.
- **Model:** `nvidia/nemotron-3-ultra-550b-a55b:free` (listed 2026-06-04)
  in every role unless a row names another; $0.
- **Research depth:** D0 is N (no retrieval), D1 is O (one pass as of
  open), and D2 is two passes: the one pass on the shared query plan, then
  a second pass in which the model reads the first brief, writes up to
  three sub-questions whose answers would most change the forecast, each
  with a search query; those queries run as of open, pass the gate, and a
  final brief is written from every admitted source. 3 draws, median.
- **Head count:** O's three recorded draws (members 0 to 2) plus six new
  draws on the identical recorded request, seeds 3 to 8. k forecasters is
  the median of members 0 to k−1, for k = 1, 3, 5, 9. The live default is
  5.
- **Aggregation**, on the same nine draws, no new calls: median (the
  default), trimmed mean (drop the lowest and highest 20%, rounded down:
  one of nine), mean of log-odds, and extremized log-odds at the fixed
  factor 1.5 (M5's).
- **Model mix:** three draws of `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`
  (listed 2026-04-28, the only other free model that answered the probe
  on 2026-11-21) on the same recorded requests. Mixed fleet: the median
  of ultra's members 0 to 2 and nano's 0 to 2, against ultra's members 0
  to 5 (the same head count).

Predictions:

| # | Prediction |
|---|------------|
| P12 | Two passes against one: \|Brier(D2) − Brier(D1)\| < 0.02 with an interval that includes 0, for at least two more model calls a question. |
| P13 | Head count: one forecaster is worse than five (point estimate at least +0.01); nine against five is within ±0.005 with an interval including 0; three against five has an interval including 0. |
| P14 | Aggregation against the median of nine: mean of log-odds and trimmed mean within ±0.005; extremizing at 1.5 worse (point estimate above 0) with an interval that includes 0. |
| P15 | Model mix: the mixed fleet against six ultra draws has an interval including 0; three nano draws are worse than three ultra draws (point estimate). |
| P16 | Power, from a simulation that plants a known improvement in this sample's resampled per-question scores: 80% detection of a 0.01 Brier difference needs more than 1,000 questions; of 10 head-to-head points, fewer than 300; of 2 points, more than 2,000. |
| P17 | Q3 as written: no factor's interval against its default excludes 0. |

**Decision rule.** The replacement rule, made exact before the run: a
variant replaces the live default only if (a) its paired interval of
Brier(variant) − Brier(default) lies wholly below 0, or (b) it makes fewer
model calls a question and is no worse, meaning that interval's upper
bound is below +0.01 Brier (a non-inferiority margin fixed now). Same-cost
variants (the aggregation rules, the mixed fleet) can only win by (a).

**M7's results (2026-11-21; RESULTS.md, the predictions above unedited).**
On the 40 questions with `nemotron-3-ultra:free`: P12's size part held
(two passes against one −0.0003 [−0.025, +0.022]) and its cost part
failed (1.8 more calls a question, not 2: the brief is not rewritten when
the second pass finds nothing new). P13: one forecaster was not worse than
five (−0.002 [−0.024, +0.017], failed); nine against five (+0.0007) and
three against five held. P14: the trimmed mean (+0.0008) and the log-odds
mean (+0.0014) held; extremizing at 1.5 was worse with an interval that
excludes 0 (+0.027 [+0.009, +0.048]), so its "interval includes 0" part
failed. P15 held (mixed fleet +0.006 [−0.015, +0.026] against six draws;
the second model 0.014 worse than the first). P16: 80% power on 0.01
Brier needs about 450 questions on a research change's spread, not over
1,000 (failed); 10 points about 70 (held); 2 points about 1,650, not over
2,000 (failed). P16 did not name the spread it is judged on, and the
research spread was chosen after the runs began; on the noisier retrieval
spread all three parts hold, so its verdict is reported with every reading
beside it. P17 failed on extremizing alone, a loss. No variant passed
the replacement rule, so the live default is unchanged: one pass, five
forecasters, the median, one model.

**M8's predictions and decision rule, committed 2026-11-22 before any
M8 run.** Q4's prediction above stands unedited; this fixes how it is
tested. It was written before M5 measured this model; C2 since showed the
free model near always-50% without retrieval (Brier 0.240 against 0.250),
so I now expect a fitted line to help, and say so as P19 beside it.

The design:

- **Corpus C4:** nine ForecastBench sets, 2026-06-21 to 2026-10-11
  (freezes 2026-06-11 to 2026-10-09), every market question the loader
  keeps for a model listed 2026-06-04 (resolved to 0 or 1 in the
  resolution sets as fetched 2026-11-22): 930 question instances. A
  market posed in several sets is one instance per set; the bootstrap
  resamples markets, so its instances move together.
- **Forecaster:** `nvidia/nemotron-3-ultra-550b-a55b:free`, no retrieval,
  one draw per instance. 2026-06-21 reuses member 0 of M5's C2 arm (b)
  (the first draw, as C2 already reports it); the eight later sets are
  new runs (792 free calls, inside one day's 1,000). Calibration is a
  property of one forecaster, so every instance comes from the same model
  and arm.
- **Time order:** a test instance may be calibrated only with instances
  whose resolution date is before the day it opened (resolution date <
  freeze date). The harness enforces it and a test fails if any fit
  sees a later resolution.
- **Calibrators**, all on the aggregate, outputs clipped to [0.01, 0.99]
  as the aggregator clips: raw (identity); fixed extremizing (log-odds ×
  1.5, M5's factor, not fitted); Platt (a logistic regression of the
  outcome on the log-odds, maximum likelihood with Platt's smoothed
  targets); isotonic (pool adjacent violators, a step function); and, as
  the reference any calibrator must beat to show the forecasts carry
  information, the history's base rate ((yes + 1) / (n + 2)), which
  ignores the forecast.
- **Walk-forward test (W):** every instance with at least 50 resolutions
  before it opened (sets 2026-07-19 to 2026-10-11, 673 instances), each
  calibrated on all resolutions before it opened (68 to 670).
- **Learning curve (L):** the instances with at least 400 resolutions
  before they opened (sets 2026-09-13 to 2026-10-11, 206 instances), each
  calibrated on the k most recent resolutions before it opened, k = 25,
  50, 100, 200, 400; the same 206 at every k.
- **Metrics:** Brier and log score; paired differences against raw with
  a bootstrap over markets (10,000 resamples, fixed seed); expected
  calibration error on 10 equal-mass bins; sharpness (the standard
  deviation of the forecasts) beside it; the reliability diagram; and the
  edge over ForecastBench's recorded freeze-time price, reported apart for
  Polymarket and Manifold (prices the bot can read) and for Metaculus and
  INFER (hidden from it live).
- **Live:** the same harness on the committed ledgers' resolved live
  binary questions; on 2026-11-22 a bot token sees no resolution (M4), so
  this is expected to be a count of 0.

Predictions:

| # | Prediction |
|---|------------|
| P18 | Q4 as written, on L: with fewer than 200 resolutions (k = 25, 50, 100) neither Platt nor isotonic has an interval of Brier(cal) − Brier(raw) wholly below 0, and isotonic's point estimate is worse than Platt's at each k. |
| P19 | On W, Platt improves Brier over raw by at least 0.02 with an interval wholly below 0, and at least halves raw's calibration error; isotonic's interval is also below 0. |
| P20 | Fixed extremizing at 1.5 is worse than raw on W, with an interval wholly above 0. |
| P21 | On L, Platt's gain at k = 50 is at least half its gain at k = 400. |
| P22 | On W, Platt beats the history's base rate (point estimate), with an interval that includes 0. |

**Decision rule.** M7's replacement rule: a calibrator replaces raw as the
live default only if its paired interval of Brier(cal) − Brier(raw) on W
lies wholly below 0 (no calibrator makes a model call, so none wins on
cost). If more than one passes, the lower point estimate wins. A
calibrator is a property of the model that was fitted: the live default
is then that calibrator fitted on all of C4, applied only to binary
aggregates whose forecast came from that model, before the exact-price
blend; forecasts from any other model (every scored-tournament forecast,
under the floor) stay raw until that model has its own resolved history.
What W cannot say: it is one free model with no retrieval; live
forecasts have research and, where a price exists, the blend.

**M8's results (2026-11-22; RESULTS.md, the predictions above unedited).**
C4 holds 926 instances, not 930 (three questions never gave a parseable
answer, one 2026-06-21 question has no member 0), so W is 671, not 673.
The rule "resolution date < freeze date" was first applied to
ForecastBench's resolution date. Review found that date is often only the
market's close: 239 of 536 markets became public later, by their own APIs.
The harness now takes the later of the two (INFER, with no API, is never
trained on), and the corrected reading is the reported one. It leaves W
as it was and shrinks L from 206 to 130 instances. Verdicts on the
corrected reading: P18 failed on both parts (isotonic's interval clears 0
at k = 100, [−0.077, −0.006], and isotonic beats Platt at k = 25 and 50).
As first read, its first part had held. P19 held (Platt −0.022 [−0.037,
−0.007]; calibration error 0.152 → 0.069; isotonic −0.018 [−0.030,
−0.007]). P20 held (extremizing +0.015 [+0.010, +0.020]). P21 failed
(Platt's gain 0.018 at k = 50 against 0.057 at 400). P22 failed the other
way: Platt beats the history's base rate with an interval that excludes 0
(−0.024 [−0.038, −0.009]), so the forecasts carry information once
rescaled. Q4 as written: about 200 resolutions is right for Platt (first
interval clear of 0 at 200) and too pessimistic for isotonic (100), and
isotonic is not worse than Platt at small k. Under the decision rule
Platt replaces raw for this model's binary forecasts: slope 0.32 and
intercept −0.18 in log-odds, fitted on all 926 (`augur/live_calibrator.json`).
Under the floor no scored forecast comes from this model, so the change
reaches dry runs and the bot-testing-area only. The live arm has 3 posted
binary forecasts and 0 resolved: nothing to fit. Found in review, after the
verdicts: split by source, the whole gain is on Polymarket and Manifold
(Platt −0.044 [−0.063, −0.026], 480 instances); on the 191 Metaculus
questions, the nearest to MiniBench, Platt is worse than raw (+0.035
[+0.013, +0.054]), because the pooled map pulls a 17% base-rate group
toward 35%. The rule was on W as a whole, so the decision stands; a
source-conditioned map is a candidate for a later milestone, prediction
first.

**The source-aware calibrator: prediction and decision rule, committed
2026-11-22 before any run.** M8's pooled Platt map is 0.035 Brier worse
than raw on the hidden-price group of W (Metaculus and INFER), the group
nearest to what MiniBench asks. Two maps that know a question's source
join M8's walk-forward harness, on the same 671 instances and the same
fits (each instance calibrated only on outcomes known before it opened):

- **Per-source Platt (`platt-by-source`):** a separate Platt map for each
  source, fitted on that source's history alone; a source with fewer than
  30 known outcomes in the history (INFER always: it is never trained on)
  gets the pooled map.
- **Partially pooled Platt (`platt-partial`):** one shared slope and a
  per-source intercept, `q = sigmoid(a · logit(p) + b + u_s)`, fitted by
  penalised maximum likelihood on Platt's smoothed targets with the
  penalty `u_s² / (2 · 0.5²)` on each source's offset (a normal prior of
  standard deviation 0.5 log-odds around the shared intercept, fixed now
  and never tuned). A source the history has not seen gets `u_s = 0`.

Both are compared with raw and with pooled Platt overall and by source
(Polymarket, Manifold, Metaculus, INFER), paired bootstrap over markets as
in M8, by `augur calibrate` and checked by `make eval`. For reading beside
it: AIA Forecaster's calibration step is a fixed, unfitted extremizer
(log-odds × √3) on a frontier model, the opposite direction to this free
model's fitted slope of 0.32, so no map transfers across models.

| # | Prediction |
|---|------------|
| P23 | On W's Metaculus instances the partially pooled map is still worse than raw: point estimate above 0 and the interval's upper bound above +0.01. It cuts pooled Platt's Metaculus loss by at least half (point estimates). |
| P24 | Per-source Platt on W's Metaculus instances: the interval of Brier − raw has its upper bound below +0.01. Overall (all of W) both source-aware maps are within ±0.01 of pooled Platt (point estimates). |

**Decision rule.** A source-aware map replaces pooled Platt as the live map
only if (i) on W's Metaculus instances the upper bound of Brier(map) −
Brier(raw) is below +0.01 (M7's non-inferiority margin), and (ii) on all of
W the upper bound of Brier(map) − Brier(pooled Platt) is below +0.01. If
both maps pass, the lower overall point estimate wins. Until some map
passes (i), the live calibrator is not applied to forecasts on Metaculus
questions; every live and bot-testing-area question is a Metaculus
question, so until then live binary forecasts go out raw.

**M9's design, predictions and decision rules (Q6), committed 2026-11-22
before any M9 run.** Q6's prediction above stands unedited. The risk this
design guards against: this model's log-odds are worth about a third of
their face value (M8's slope 0.32), so *any* rule that shrinks forecasts
will look good against raw, whether or not disagreement carries
information. A disagreement-conditioned policy therefore counts only if it
beats two controls on the same questions: **(A) constant shrinkage**, a
Platt map on the final forecast (one slope for every question), and **(B)
the source-aware calibrator**, the partially pooled map above. BLF's
attempt at the same thing, a shrink of the mean logit scaled by the
disagreement of five draws, was a null: leave-one-out tuning chose no
shrinkage (arXiv 2604.18576v5). Everything runs on draws already in the
ledgers, $0, no new model call.

- **Samples.** S138: C2's 138 questions (ForecastBench 2026-06-21), no
  retrieval, `nemotron-3-ultra:free`, three draws each (M5's arm (b));
  final forecast the median of the three. S40: M7's 40 questions, one
  research pass as of open, final forecast the median of draws 0 to 4 of
  the same model (the live default's shape); for it also three draws of
  `nemotron-3-nano:free` on the same briefs, and the loop (L) and
  two-pass (D2) briefs.
- **Disagreement measures**, all on log-odds of forecasts clipped to
  [0.01, 0.99]: *draws*, the standard deviation of the draws' log-odds
  (S138: three, S40: five); *models*, the absolute log-odds gap between
  the median of three ultra draws and the median of three nano draws (S40);
  *passes*, the standard deviation of the three researched briefs' medians
  (one pass, loop, two passes; S40). Beside them, as a reference and not a
  disagreement measure, *confidence*, |logit p| of the final forecast.
- **Error.** A large error is a Brier score of the final forecast strictly
  above the sample's median Brier. AUROC of each measure for large errors
  (ties count a half), with a percentile bootstrap interval over questions
  (10,000 resamples, seeded).
- **What the n can resolve, stated before running.** With half the
  questions in each class, the AUROC's interval half-width is about 0.18
  at n = 40 and 0.10 at n = 138 (Hanley and McNeil), so at n = 40 only an
  AUROC above about 0.68 can clear 0.5, and at 138 above about 0.60. For a
  policy's paired Brier difference, M7's measured per-question spreads
  (0.028 for 9 against 5 draws to 0.077 for two passes against one) put
  the detectable effect at n = 40 between 0.012 and 0.034 Brier, and at
  n = 138 between 0.007 and 0.018.
- **Policies.** Every fitted map (A, B and the fitted policy) is fitted
  leave-one-out within the sample: the question being forecast never
  enters its own fit. These are one ForecastBench set, so the history is
  not time-ordered as M8's is; the procedure is the same for controls and
  policies, and the absolute gains are optimistic for all of them alike.
  (1) *Fitted slope*: B plus a disagreement term in the slope,
  `q = sigmoid((a + c · z) · logit(p) + b + u_s)`, z the measure
  standardised on the training questions, one policy per measure.
  (2) *Fixed spread shrink*, no parameter fitted:
  `q = sigmoid(logit(p) / (1 + d))`, d the draws measure, with its own
  third control, the *matched constant shrink*
  `q = sigmoid(k · logit(p))`, k the sample mean of `1 / (1 + d)`
  (forecasts only, no outcome). (3) *Skip*: forecast the control's value
  except on the quarter of questions with the largest disagreement
  (rounded down; ties by question id), scored in tournament units against
  ForecastBench's recorded freeze-time value as the stand-in for the
  field (a skipped question scores 0), against the same control
  forecasting every question and against skipping the same number at
  random (its expectation).
- **Tournament units.** For a forecast-changing policy, the mean
  head-to-head score against the control, 100 × ln(q(outcome) /
  control(outcome)): the change in peer score from submitting q instead,
  whatever the field. Beside it the paired Brier difference.

| # | Prediction |
|---|------------|
| P25 | Draws: the AUROC of the draws' spread has a point estimate below 0.6 and an interval that includes 0.5, on S138 and on S40 (same-model draws carry little independent signal: M7 found one to nine draws within 0.002 Brier). |
| P26 | Models: on S40 the gap between the two models has the highest AUROC point estimate of the three measures, above 0.6, with an interval that includes 0.5. Passes: its interval includes 0.5. |
| P27 | The trap is real: control A (leave-one-out Platt) beats raw on S138 with the interval of Brier(A) − Brier(raw) below 0, and the matched constant shrink beats raw on S138 (point estimate). |
| P28 | No disagreement-conditioned policy (fitted slope, fixed spread shrink, skip) beats both controls with an interval excluding 0, on either sample; every policy's point estimate against B is within ±0.01 Brier. |
| P29 | Verdict: not resolvable at this n, for every measure; the count needed for an AUROC of 0.6 to clear 0.5 with 80% power is more than 300 questions. |

**Decision rule.** A policy is adopted only if, on the same questions, its
paired interval of Brier(policy) − Brier(control) lies wholly below 0
against both A and B (and, for the fixed spread shrink, against the
matched constant too; for skip, its tournament-unit gain has an interval
above 0 against the control forecasting everything and against random
skipping, on top of A and of B). A policy whose interval against either
control lies wholly above 0 is rejected. Anything else is *not resolvable
at this n*, reported with the count of questions that would detect 0.01
Brier at 80% power on the measured per-question spread.

<!-- q6-preregistration:begin -->
**Q6's live test, pre-registered 2026-11-22 before it starts.**

1. *Policy:* the fixed spread shrink, `q = sigmoid(logit(p) / (1 + d))`,
   p the median of the question's draws and d the standard deviation of
   their log-odds (forecasts clipped to [0.01, 0.99]). Nothing is fitted.
2. *Unit:* a binary question in MiniBench, FutureEval or a shadow round
   (dry run) whose forecast in the committed ledgers has at least three
   member draws, all from one model. The first such forecast per question
   counts; backtests and the bot-testing-area do not.
3. *Split:* the question's Metaculus id. Odd ids are the policy half;
   even ids are the control half.
4. *What is recorded:* nothing new. Every member draw is already in the
   ledger, so the policy, the default (the median, raw) and the controls
   are recomputed from the member rows on every question.
5. *What is submitted:* on odd ids the policy's forecast, only if the
   backtest verdict above adopts the fixed spread shrink; otherwise the
   default everywhere, and the policy is never posted.
6. *Controls:* the default, and the matched constant shrink
   `q = sigmoid(k · logit(p))` with k frozen at the value S40 gives.
7. *Analysis, fixed now:* when the odd half has 60 resolved binary
   questions, or on 2027-03-31, whichever is first, the mean paired
   Brier(policy) − Brier(control) and the head-to-head score on the odd
   half, for each control, with a bootstrap interval clustered by the
   week the question opened (10,000 resamples, seeded). The even half is
   analysed the same way and reported beside it, as a replication.
8. *Verdict:* adopted if both intervals on the odd half lie wholly below
   0 (Brier); rejected if either lies wholly above 0; otherwise not
   resolvable at that n, with the count needed.
<!-- q6-preregistration:end -->

**Q6's live test, two clarifications (2026-11-22, before any unit
exists; the registered block above is unedited).** "Before it starts"
is read as: only runs that start at or after the registration commit
(`ca3aaa9`, 2026-11-22 15:09:51 UTC) are units, so the two earlier dry
runs in the ledgers do not count. "The question's Metaculus id" is the
question id inside the post (the ledger's `question_id`), not the post
id. FutureEval runs are recorded by project id (`33121`) and count.

**The source-aware calibrator's result (2026-11-22; RESULTS.md, P23 and
P24 above unedited).** P23 held in its first part (partially pooled on
Metaculus +0.019 [−0.008, +0.043] against raw) and failed in its second
(it cut pooled Platt's +0.035 loss by 47%, not half). P24 failed in its
first part (per-source Platt +0.014 [−0.008, +0.032], upper bound above
+0.01) and held in its second (both maps within 0.01 of pooled Platt
overall; per-source is 0.007 better [0.003, 0.011]). No map passes the
rule's part (i), so the live map stays pooled Platt with `withheld_from:
["metaculus"]`: live binary forecasts go out raw. M8's "191 Metaculus
questions" were 190 Metaculus and one INFER question.

**M9's results (2026-11-22; RESULTS.md, P25 to P29 above unedited).** The
samples are 135 and 39 questions (three of C2's lack a third draw, one of
M7's 40 a fifth). P25 held (draw spread AUROC 0.507 [0.405, 0.608] on
S138, 0.563 [0.372, 0.743] on S40). P26 failed: the two-model gap scored
lowest, 0.325 [0.164, 0.505]; the passes' interval includes 0.5 (held).
P27 failed in its first part (control A against raw on S138 −0.009
[−0.034, +0.016]) and held in its second (the matched constant shrink
−0.007 [−0.014, −0.000]). P28 failed in its first part, read as
written: skipping by the draws' spread beats A and B forecasting every
question on both samples (+7.3 [+2.9, +12.2] points on S138), only
because the model trails the price almost everywhere; against skipping
at random it gains +0.8 [−3.0, +5.1], so it is not adopted. No shrink
policy beat A and B, and every one is within 0.01 of B (held). P29 held in its first
part (not resolvable at this n for every policy) and failed in its second
(an AUROC of 0.6 needs about 250 questions, not more than 300). Q6 as
written: its first half failed (no measure above 0.6), its second held
(the fixed shrink improves on its matched constant by 0.005, below the
detectable effect). Verdict: **not resolvable at this n**, with 95 to
1,063 questions needed per policy for 0.01 Brier; the fixed spread shrink
is not posted live. Found after the run: the pre-registered label (Brier
above the median) marks hedged forecasts more than wrong ones (confidence
predicts it at AUROC 0.17 and 0.01), so a future registration should use
the wrong-side label; on that label, reported as exploratory, the draw
spread scores 0.60 [0.49, 0.70] and the research passes 0.68 [0.47, 0.88].

**M10's same-question row: predictions and reading rule, committed
2026-11-23 before any comparison is computed.** ForecastBench publishes
every entrant's forecasts for each question set (its processed forecast
sets, `forecastbench.org/datasets`, file last modified 2026-11-17). On
exactly the question instances Augur's committed backtests forecast, each
entrant's Brier is set beside Augur's, paired per question.

- **Augur's arms:** C1 (2026-05-24, 139 questions, `qwen2.5:7b`, no
  retrieval, one draw; M4); C2 (2026-06-21, `nemotron-3-ultra:free`, no
  retrieval, median of three draws; M5's arm (b)); O (the same model, one
  research pass as of open, 64 of C2's questions; M6); C4 (nine sets,
  `nemotron-3-ultra:free`, no retrieval, one draw; M8).
- **Entrants:** every forecast file in the set: ForecastBench's own
  zero-shot LLM runs (with and without the market's freeze value in the
  prompt), the external entries (teams that forecast live with their own
  tools), and ForecastBench's baselines (always 0.5, the naive
  forecaster). An entrant is compared only on questions where its own
  forecast is not imputed, and that n is printed. The freeze value (the
  market price ForecastBench recorded) is a row of its own.
- **Statistic:** Brier(Augur) − Brier(entrant), paired, bootstrap over
  markets (10,000 resamples, seeded), and Augur's rank among each group.

| # | Prediction |
|---|------------|
| P30 | On C2 and on C4, Augur's no-retrieval arm is worse than the median zero-shot LLM entrant shown no freeze value (point estimate), and ranks in that group's bottom quarter. |
| P31 | On C2, at least 90% of the zero-shot entrants shown the freeze value beat Augur's no-retrieval arm with an interval of Augur − entrant wholly above 0. |
| P32 | Researched as of open (O, 64 questions), Augur is still worse than the median external entry on the same questions (point estimate). |
| P33 | No Augur arm beats any external entry with an interval wholly below 0. |

**Reading rule.** This is a placing, not a decision: nothing in the live
bot changes with it. The entrants forecast live with their own tools and
models; Augur's arms are backtests of one free (or small local) model,
mostly without retrieval, so a gap measures tools and model together. The
row is labelled a backtest and never ranked on ForecastBench's own
leaderboard.

**M10's same-question results (2026-11-23; RESULTS.md, P30 to P33 above
unedited).** Augur's arms reproduce their committed Brier exactly, and
ForecastBench's files resolve every instance as Augur was scored. P30
failed: on C2 the no-retrieval arm is level with the median zero-shot LLM
shown no freeze value (+0.002) and ranks 13 of 23, not in the bottom
quarter; on C4 it is worse (+0.017) and in the bottom quarter (59 of 78), but only
because the group includes ForecastBench's web-search runs (34 of 53
without them; noted at review, RESULTS.md).
P31 failed: 17 of 22 entrants shown the freeze value (77%, not 90%) beat it
with an interval above 0. P32 held: researched as of open, all 16 external
entries beat it, by a median of +0.083 Brier. P33 failed: on C4 it beats two
blind entries of one anonymous team (−0.035 [−0.067, −0.004] and −0.038
[−0.071, −0.004]). Readings fixed while building and stated in RESULTS.md:
"median" is the median of the paired differences; an entrant compared on
one market has no interval. Found while building: the files'
`market_value_on_due_date` is a price about ten days after the freeze, not
the freeze value, so both appear as rows. The placing in one line: without
retrieval the free model is an ordinary zero-shot LLM; every external entry
on C1, C2 and O, and most models shown the price, beat it.

**Proposed submit floor, re-based on the latest round (2026-11-20; for
the maintainer to approve, not applied in code).** The tier
`frontier-2026-11b` is argued from the Spring 2026 survey, and the
November leaderboard has overtaken it: in the finalized MiniBench
2026-11-02 round only 4 of 54 plain template bots averaged at or above 0,
and the templates on last year's flagships sit well below it
(`augur standings`, RESULTS.md "Template bots by model"). The proposal:

- **Rule:** a model is admitted only if its Metaculus template bot's
  average spot peer score in the latest finalized MiniBench round is at
  or above 0. The tier is renamed at each review and the ledger records
  the name, as now.
- **Admitted on 2026-11-02's evidence:** `claude-opus-5-5` (+3.66),
  `gemini-3-8-flash` (+2.76), `claude-sonnet-5-5` (+2.39),
  `claude-haiku-5-5` (+0.87). Every interval includes 0, so this is the
  weakest rule the evidence supports, not proof any of them adds value.
- **Dropped for want of current evidence:** `gpt-5`, `gpt-5-1`,
  `gemini-2-5-pro`, `claude-opus-4-1`, `claude-sonnet-4-5` (no template
  in the round), and the "GPT-5.4, r = +0.42" justification for
  `gpt-5-4`, which also has no template there.
- **Cost:** the worst case of one 60-question round on each admitted
  route is printed beside the table (from the agents' token ceilings and
  OpenRouter's list prices): about $37 on Opus 5.5, $18 on Sonnet 5.5,
  $7.6 on Gemini 3.8 Flash and $0.9 on Haiku 5.5, against a key that
  reports a $1 limit. Nothing is spent until the maintainer approves a
  route and the key covers it; the scored round with `augur baseline`
  beside it stays under To measure until then.

**Status after M4 (2026-11-19).** Q1: *not yet resolvable*; no live
question with both an Augur and a shadow-template forecast has resolved,
and the floor has kept Augur out of scored rounds until a frontier model
answers. Q5: *no reading*; Augur has no leaderboard entry. What M4 did
measure for both: the median bot's line and the best template bot's average
in the 2026-11-02 round (RESULTS.md), and the sample each needs: at a
per-question spread of 32 points, 60 resolved questions detect a
difference of 11.6 points and 300 detect 5.2, so Q1's +5 target is a
Spring 2027 measurement and Fall 2026 can place Augur only above or below
the median bot. Q5's secondary row, ForecastBench without retrieval on
`qwen2.5:7b` (139 market questions): Brier 0.2395, indistinguishable from
always 50% and the base rate, 0.108 behind the market price; a floor, not a
placing.

**Reconciled before any run (2026-11-18).** The first version of Q3 said
research depth would be the largest effect, while Q2 says leak-free
retrieval is worth at most 0.02 Brier over none. Both cannot hold on the
same backtest unless every other factor is smaller still, so Q3 now says
exactly that, and adds that nothing in its table is expected to be
resolvable. A finding from either is labelled with the model that produced
it; a backtest on `qwen2.5:7b` says nothing yet about the hosted model the
bot ships with, which is why the replay evaluation (M5) comes before the
backtest (M6).

**What this season's sample can resolve.** In Spring 2026 the winning bot's
average spot peer score was 18.90 with interval [15.18, 22.61] over 288
questions, which puts the spread of one bot's per-question peer score near
32 points (derived: half-width / 1.96 × √288). With the floor below, Augur
forecasts live only once a frontier model is available (M2); the Fall
MiniBench rounds that remain (from about 2026-11-30 and 2026-12-14, about
60 questions each) give at most about 120 live forecasts, so an interval of
roughly ±5.8 points on an average peer score, ±8.1 for one round. That
resolves nothing a season's leaders are separated by. Concretely: Q1 is not
resolvable in Fall unless the gap to the template exceeds about 6 points
(a paired difference may have a smaller spread; M4 reports the measured
one); Q5 places the bot only coarsely (above or below the median bot);
Q4's live arm and Q6's live arm need more resolutions than Fall gives and
are Spring 2027 measurements. Q2, Q3 and the backtest arms of Q4 and Q6 run
on resolved questions, so their n is set by the backtest corpus, not the
season. Fall 2026 is the shakedown; Spring 2027 is the season to place in.

## Architecture

```mermaid
flowchart LR
  subgraph Sources of questions
    MQ[Metaculus API<br/>open questions]
    RQ[Resolved questions<br/>past tournaments, ForecastBench sets]
  end
  MQ --> ORC
  RQ --> BT[Backtest runner<br/>clock pinned to open date]
  BT --> ORC
  subgraph Fleet
    ORC[Orchestrator<br/>asyncio, rate limits, budget]
    ORC --> RES[Research agents<br/>plan queries, read, write dated brief]
    RES --> GATE{Leakage gate<br/>source date <= cutoff<br/>model release < open}
    GATE --> FC[Forecaster agents<br/>prompt variants x models]
    FC --> AGG[Aggregator<br/>median, trimmed, log-odds, extremized]
    AGG --> CAL[Calibrator<br/>raw, Platt, isotonic]
  end
  SRCH[AskNews, Wikipedia revisions,<br/>Wayback snapshots, market prices] --> RES
  LLM[OpenAI-compatible hosts<br/>sponsored OpenRouter key, free tiers,<br/>Ollama, or replay] --> RES
  LLM --> FC
  CAL --> SUB[Submitter<br/>forecast + reasoning comment]
  SUB --> MQ
  ORC --> LED[(Ledger: SQLite<br/>questions, calls, sources,<br/>forecasts, resolutions)]
  GATE --> LED
  CAL --> LED
  LED --> SCORE[Scoring and reports<br/>Brier, log, peer, bootstrap]
  SCORE --> RESULTS[RESULTS.md]
  LED --> BT
```

### Components

| Module | Job |
|--------|-----|
| `augur/metaculus.py` | Typed `httpx` client for the five calls the bot needs: list a tournament's posts, post details, submit a forecast, create a comment, read my scores. Token from the environment only. Client-side rate limit, `Retry-After` honoured. |
| `augur/questions.py` | `Question` models for binary, multiple choice, numeric and discrete, with open, close and resolve times. Converts percentiles to the 201-point CDF Metaculus accepts (fewer points for discrete) and enforces its validity rules. |
| `augur/llm/` | `Provider` protocol over plain `httpx` (one HTTP stack, mocked and recorded): from M2 one generic OpenAI-compatible provider (base URL, the name of the environment variable holding its key, model; Bearer auth), so OpenRouter, Groq, Gemini's OpenAI endpoint, GitHub Models and Ollama are configuration, not code; `replay` (serves recorded calls by request hash). An ordered model list per role (a cheap model for planning and the brief, the best answering model for the forecasts), probed at run start, falling to the next model on rate-limit or out-of-credit errors. Prices and listing dates come from OpenRouter's model list (the listing date stands in for the release date where none is known, which is conservative for the gate); a few local models keep hand-written release dates. The **submit floor**: a named frontier tier, outside of which `--submit` refuses every tournament but the bot-testing-area. Token-bucket and semaphore limits per provider. |
| `augur/research/` | Searchers that all take an `as_of` instant: `asknews` (news, with `end_timestamp`), `wikipedia` (the revision current at `as_of`), `wayback` (latest capture at or before `as_of`). Each returns `Source` records with `published_at`, `retrieved_at` and `date_evidence` (which field or capture timestamp proves the date). From M5, `markets`: the Metaculus community prediction where the API exposes it, and similar questions on Polymarket, Manifold and Kalshi through their public APIs, each with its price **as of the cutoff** (the trade or candle timestamp is the date evidence), so the leakage gate holds for prices too. |
| `augur/leakage.py` | The gate. Admits a source only if its date evidence is at or before the cutoff; refuses undated sources in backtests; refuses a model whose release date is not before the question's open date. Everything it rejects is logged with the reason. |
| `augur/agents/` | `researcher` (plans queries, reads, writes a brief that cites source ids), `forecaster` (prompt variants: outside view, inside view, sceptic), `parser` (structured output into a typed forecast). |
| `augur/aggregate.py` | Median, trimmed mean, mean of log-odds, extremized log-odds; for numeric questions, a mixture of CDFs; for multiple choice, normalised per-option aggregates. |
| `augur/calibrate.py`, `augur/q4.py`, `augur/livecal.py` | Calibrators fitted on resolved history: identity, fixed extremizing, the history's base rate, Platt (a line in log-odds), isotonic (pool adjacent violators); the time-ordered harness (walk-forward and learning curve) that fits each question only on outcomes resolved before it opened; the live map, keyed by the model it was fitted on. |
| `augur/score.py` | Brier, log score, Metaculus baseline score, head-to-head and peer score for all question types; paired, question-clustered bootstrap; minimum detectable effect. |
| `augur/ledger.py` | Append-only SQLite store and its JSONL export. Nothing is updated in place; a resolution is a new row. |
| `augur/backtest.py` | Runs the same orchestrator with the clock pinned to each question's open date and submission disabled. |
| `augur/cli.py` | `augur forecast`, `augur backtest`, `augur resolve`, `augur score`, `augur report`, `augur ledger export|import`, `augur models probe`, `augur standings`. |

### Data flow for one live question

1. `augur forecast --tournament minibench` lists open questions and drops the
   ones the account has already forecast (`my_forecasts` in the API payload),
   then takes at most `AUGUR_MAX_QUESTIONS_PER_RUN`.
2. The researcher plans queries and each searcher runs with `as_of = now`.
   Every source is written to the ledger before any model sees it.
3. The gate checks each source against the cutoff (live: now; backtest: the
   open date) and the brief is built from admitted sources only.
4. N forecasters run in parallel within the provider's limits; each returns a
   typed forecast and its reasoning. The aggregator combines them and the
   calibrator maps the result.
5. With `--submit` and a token, the submitter posts the forecast and a private
   comment built from the members' actual reasoning and the sources cited.
   Without either, it prints what it would have posted (dry run). Outside the
   bot-testing-area, `--submit` refuses before any model call unless the
   answering model is in the frontier tier (the submit floor).
6. Later, `augur resolve` appends resolutions and `augur score` reports.

### Design decisions

| Decision | Chosen | Alternative considered | Which part of the problem needs it |
|----------|--------|------------------------|-------------------------------------|
| Language and runtime | Python 3.12, `asyncio`, `uv` | 3.14 (the runner's default): `forecasting-tools` does not support it yet, and the shadow baseline needs that package | A question is open for about 1.5 hours; research and several forecasters must run concurrently within rate limits. |
| Metaculus access | Own `httpx` client, about 200 lines, strict types | Build on `forecasting-tools`' `ForecastBot`: it brings LiteLLM, `nest_asyncio` and its own report types, and hides the calls I need to record | Every request and response has to land in the ledger, and I have to be able to explain each call. |
| Template baseline | The real `TemplateBot` from `forecasting-tools`, run unpublished in an optional `baseline` extra | Reimplementing the template's prompt: then "beats the template" would mean "beats my copy of it" | Q1 must be like for like. |
| Models | Metaculus's sponsored credits, now delivered as an OpenRouter key, plus OpenRouter `:free` models and other free OpenAI-compatible tiers, all through one generic provider (M2); Ollama with small open models for development; `replay` for tests | A paid balance on any provider: never added. (The first plan ruled out OpenRouter as paid; that was wrong once the sponsored credits arrived as an OpenRouter key, and the proxy at `llm-proxy.metaculus.com` no longer resolves.) | The tournament provides credits; development and CI must cost nothing and be deterministic. |
| Submit floor | `--submit` to any tournament other than the bot-testing-area needs a hosted model in a named frontier tier; it refuses otherwise, before any model call (built in M1) | Submitting whatever model answers: an expired key would then post small-model forecasts, and a weak forecast loses peer points that skipping does not | A score is only worth having if every forecast behind it came from the bot as designed. |
| News | AskNews through the tournament's sponsorship, Wikipedia revisions, Wayback captures | Google or DuckDuckGo date filters: measured to leak on 71% and 81% of questions; Perplexity or Exa: paid | Backtests need a date that can be proven, not a date filter that is hoped to work. |
| Source dating | A source is admitted on **evidence**: an archive capture timestamp, a revision timestamp, or the news provider's publish date bounded by the query's `end_timestamp`; otherwise rejected in backtests | Trusting the page's own date metadata: the cited audits show it is often wrong | "Leakage is a build failure" needs a rule a test can check on every row. |
| Model memory | A model may forecast a backtest question only if it was released before the question opened | Trusting stated training cutoffs: they are not guarantees, and a release date is a hard upper bound | Otherwise the model can simply remember the answer and the backtest measures recall. |
| Store | SQLite, append-only, one file, plus JSONL export | DuckDB: columnar speed is not needed at tens of thousands of rows, and SQLite's single-writer transactions suit an append-only ledger and ship with Python. PostgreSQL: a server for a bot that runs in a CI job is the wrong shape | Replay and audits need every prompt and source exactly as used. |
| Ledger across scheduled runs | Skip logic reads `my_forecasts` from Metaculus, so a run needs no earlier state; each scheduled run then pushes its JSONL export to a `ledger` branch automatically (one file per run, so runs never edit the same file, and the concurrency group serialises pushes); `augur ledger import` rebuilds the SQLite ledger from that branch | Artifacts only (the first plan): they expire, and a forgotten manual commit would lose the live record that M5's replay evaluation depends on | The live record must survive a runner and stay reproducible from the repo. |
| Scheduling | GitHub Actions `schedule` with a concurrency group, a first job that polls with the standard library only and exits when nothing is open, and caps per run | A server or a cloud function: something to pay for and operate | The bot has to run unattended through a season at no cost. |
| Statistics | Paired comparisons on the same questions, bootstrap resampled by question cluster (same post group or same opening week), intervals on everything, minimum detectable effect printed with each table | Unpaired means: the Spring results show they cannot separate even the top ten | The whole point is knowing whether a change helped. |
| Comments | Generated from the members' recorded reasoning and the cited sources, posted privately as the template does | A fixed boilerplate comment: against the prize rule that comments "accurately represent the reasoning process and final decision" | Prize eligibility. |

### The hard part

Making a backtest whose result I would bet on. Three things have to hold at
once and each is tested:

1. **No source from the future.** Enforced by the gate, by a schema
   constraint in the ledger (a `source_use` row cannot reference a source
   dated after its run's cutoff), and by `tests/test_leakage.py`, which scans
   every committed backtest ledger and fails on any violation. Then measured:
   Q2 runs the unrestricted arm on purpose and a judge audits the admitted
   sources for residual leaks (a page captured before the cutoff can still
   embed a widget; a revision cannot).
2. **No answer from memory.** The model registry's release dates gate which
   questions each model may be scored on. This shrinks the usable backtest
   for new models to almost nothing, which is the honest state of affairs and
   the reason the live ledger matters: research captured live stays valid.
3. **Enough questions to see the effect.** Every comparison is paired and
   reports its minimum detectable effect, so "no difference" and "could not
   tell" are never confused.

## Evaluation

### Data

| Set | What | Access | Used for |
|-----|------|--------|----------|
| Live | MiniBench rounds (about 60 questions per two weeks) and Fall 2026 FutureEval (id 33121) while it still opens questions, then Spring 2027 | `METACULUS_TOKEN` | Q1, Q5, Q6 live arm |
| Past tournaments | Resolved questions from earlier bot tournaments (`spring-aib-2026`, Summer 2026 id 33022, earlier seasons) with open time and resolution | `METACULUS_TOKEN` (the API returns 403 without one; checked 2026-11-17) | Q2, Q3, Q4, Q6 backtests |
| ForecastBench | Biweekly question sets and resolution sets, 2024-07 onward, CC BY-SA 4.0 ([datasets repo](https://github.com/forecastingresearch/forecastbench-datasets)) | Public, no key | M4's first measured number, a backtest corpus that needs no token, and the same-question comparison in the Frontier table |
| Replay corpus | The bot's own live research, frozen in the ledger and pushed to the `ledger` branch | Grows with every run | M5's replay evaluation: re-forecasting resolved live questions from the recorded sources under alternative settings, on the hosted models used live |

A question enters a backtest only if: it resolved (not annulled); it opened
after the release date of every model in the variant; and it was not resolved
before it opened. The filters and the counts they remove are printed with
every result.

### Metrics

- **Brier** and **log score** on binary questions; log score of the
  probability placed on the outcome for multiple choice; the Metaculus log
  score on the submitted CDF for numeric.
- **Metaculus baseline score**, `100 × (log2(p_outcome) + 1)` for binary, so
  backtest numbers are in the tournament's units.
- **Against the community prediction.** Every variant is judged against
  the Metaculus community prediction as well as the template bot: the peer
  (head-to-head) score against the community aggregate on resolved
  questions, wherever the API exposes it for the question; the count of
  questions without one is reported beside the score.
- **Head-to-head score** between two forecasters on the same question,
  `100 × ln(p_a / p_b)` on the outcome, as Metaculus uses for pros against
  bots. A **peer score** is its mean against all others.
- **Calibration**: reliability diagram, expected calibration error with
  equal-mass bins, and the sharpness beside it (calibration alone rewards
  guessing the base rate).
- **Uncertainty**: paired bootstrap over question clusters, 10,000 resamples,
  seed recorded; the minimum detectable effect at 80% power for each table.
- **Cost and latency**: tokens, sponsored-credit cost estimate and wall time
  per question, from the ledger.

### Baselines

1. Always 50%, and the tournament base rate (binary questions resolved Yes
   33% of the time in Spring 2026).
2. One model call with no research.
3. The real Metaculus template bot (shadow run, same questions, same model).
4. Live: the `metac-*` template bots on the same leaderboard.

### Frontier

The strongest outside results on this problem, re-read at their sources on
2026-11-17 and corrected on 2026-11-18 (M3): the survey's r = 0.42 belongs to
GPT-5.4 as the final model, not to frontier models in general; FutureSearch
never reported 0.01 Brier gaps as ties; its self-reported final Summer 2026
standing is #2 of 284. Every row was re-verified at its source on
2026-11-23 (M10), which corrected four details (Spring's question count, the
template count, AIA's Table 4 n, and where the "8 of 8" figure comes from)
and added the Summer 2026 final board, the live Fall 2026 board, the Fall
2025 payouts and the bots in the Summer Metaculus Cup. No organiser results
post for Summer 2026 was found as of 2026-11-23. Corrected again at the
sources on 2026-11-25 (M13): the Fall FutureEval row from a fresh read of
the leaderboard API; the agent-against-template row no longer generalises
from one MiniBench round, now that FutureEval's same-model pairs are
printed by `augur standings`; BLF's 73.3 is on two ForecastBench tranches,
not the whole benchmark; Hindcast and Zhang and Stadie are added; the
Copier Line, refused with HTTP 429 on 2026-11-22 and 2026-11-23, was
re-read and its figures confirmed.

| Result | Number | Protocol | Source, date |
|--------|--------|----------|--------------|
| Best bot, FutureEval Spring 2026 | GreeneiBot2: average spot peer score 18.90 [15.18, 22.61] on 288 questions, 1st of 173 bots (111 outside Metaculus). Closed source; parallel AskNews, Perplexity and GPT-5 search pipelines. | Spot peer score at question close | [LessWrong results post](https://www.lesswrong.com/posts/wZBbDqzfBjYG58CxK), 2026 |
| Best template bot, same tournament | `metac-gpt-5-1-high+asknews`: 11.32 [7.18, 15.45], 18th of 173 | Same | Same |
| Best open-source bot, same tournament | nostreambot, 10th or 11th (the post gives both), MIT licence, model ensemble with median | Same | Same |
| Professional forecasters | Top-10 bot team minus pro team: −1.25 head-to-head points per question, 95% CI [−4.87, 2.37], 99 shared questions (not significant) | Head-to-head on shared questions | Same |
| Professional forecasters, Summer 2026 | Bots minus pros: −0.26 [−6.47, 5.96] on 97 questions, p = 0.94, 282 bots (pros won 60 of 97); Metaculus's own chart (PR #5292, merged 2026-11-09) shows the same as a pro lead of 0.26 [−5.96, 6.47], and 1.20 [−6.19, 8.59] on the 46 binary questions; no results post found as of 2026-11-23 | Head-to-head on shared questions | [Metaculus aib-analysis PR #33](https://github.com/Metaculus/aib-analysis/pull/33), 2026-10-15; [metaculus PR #5292](https://github.com/Metaculus/metaculus/pull/5292), 2026-11-09 |
| MiniBench 2026-11-02 (finalized), rank 1 and the template | takeoff.watch 22.77 [17.36, 29.05], 1st of 435 on 59 questions; best template bot `metac-claude-opus-5-5-high+asknews` 3.66 [−0.97, 7.94], rank 107; only 4 of 57 template bots averaged above 0; the template on Augur's free model (`metac-nemotron-3-ultra+asknews`) −7.66 [−14.5, −0.7] | Average spot peer score | [Leaderboard API, project 33135](https://www.metaculus.com/api/leaderboards/project/33135/), fetched 2026-11-20, re-read 2026-11-23 (finalized, unchanged); snapshot `data/standings/minibench-2026-11-02.json` |
| Agentic harness against the template, same model | In MiniBench 2026-11-02 Metaculus's `metac-agent-*` bots beat `metac-*+asknews` on the same model in 10 of 10 pairs where both covered all 59 questions (12 of 12 counting two agents with 17), by 7.7 to 16.2 points a question (Opus 5.5 11.34 against 3.66; Gemini 3.8 Flash 10.78 against 2.76); 10 of 10 again in MiniBench 2026-10-19. It does not generalise cleanly: in Fall FutureEval (51 questions scored, read 2026-11-25) the agent is ahead in only 7 of 9 pairs with at least 30 questions on each side (behind on Kimi K3 −0.42 against 1.27 and GLM 5.3 −0.57 against 4.16; Opus 5.5 12.81 [1.33, 24.06] against 10.34 [3.46, 18.42]), and the two entries' intervals overlap in all 9 (in 8 of 10 and 9 of 10 in the two MiniBench rounds). Differences of averages, no paired interval | Same rounds; Fall FutureEval | Same, and [project 33121](https://www.metaculus.com/api/leaderboards/project/33121/), read 2026-11-25; `augur standings`, RESULTS.md's `agent-pairs` block |
| Prize money, Q2 2025 | 1st Panshul42 (open source) $7,550; 2nd pgodzinai $4,563; 3rd CumulativeBot $3,270 | Tournament payout | [Metaculus notebook 39140](https://www.metaculus.com/notebooks/39140/), 2025 (re-read 2026-11-17) |
| Prize money, Fall 2025 | Preseen-Atlas $6,859, manticAI $6,009, GreeneiBot2 $5,793; no Spring, Summer or Fall 2026 payout announcement found as of 2026-11-23 | Tournament payout | [Metaculus notebook 43469](https://www.metaculus.com/notebooks/43469/), 2026-05-08 |
| Best bots, FutureEval Summer 2026 (finalized) | laertes 17.91 [14.63, 21.17] on 324 questions, futuresearch 17.80, preseen 17.13; best template `metac-claude-opus-4-8-high+asknews` 9.39 [5.53, 13.16], rank 21; reputation-weighted community 13.65 (rank 13); 282 bots | Average spot peer score | [Leaderboard API, project 33022](https://www.metaculus.com/api/leaderboards/project/33022/), read 2026-11-23; organiser |
| FutureEval Fall 2026 (live, not finalized) | Rank 1 Panshul42 20.91 [11.89, 30.53] on 51 scored questions (by summed score; laertes, rank 2, has the higher average, 21.12 [12.13, 30.00] on 50), 610 entries; best template `metac-claude-fable-5-1-high+asknews` 12.59 [5.39, 20.36] (rank 50); best agent house bot `metac-agent-claude-opus-5-5` 12.81 [1.33, 24.06] (rank 47); unweighted community 13.48 [10.67, 16.52] (rank 43); the template on Augur's free model `metac-nemotron-3-ultra+asknews` −12.19 [−23.66, −1.52] (rank 456); no Augur entry. The 2026-11-23 reading (38 questions, 596 entries, Panshul42 20.86, template on the free model −15.55) is superseded | Same; early, wide intervals | [Leaderboard API, project 33121](https://www.metaculus.com/api/leaderboards/project/33121/), read 2026-11-25 (`augur standings --round fall-futureeval-2026 --out ...`); snapshot `data/standings/fall-futureeval-2026.json` |
| Bots against humans, Summer 2026 Metaculus Cup | Laertes and ManticAI finished 1st and 2nd overall, FutureSearch 5th (bots ineligible for prizes); the question "will a bot beat all humans" resolved Yes | Human tournament, bots entered unranked for prizes | [Metaculus notebook 45734](https://www.metaculus.com/notebooks/45734/), 2026-09-18; organiser |
| Rest of the Spring 2026 top five, by summed score | Preseen-Atlas 18.25 [13.52, 22.99], SynapseSeer 16.87 [12.26, 21.47], manticAI 16.01 [11.72, 20.30], Preseen-Chestnut 18.26 [11.87, 24.64]; with GreeneiBot2 these are the top five by sum. The intervals overlap: no top bot is separated from the next | Same | [Spring 2026 results](https://forum.effectivealtruism.org/posts/iJ3qBDwpWCfNy9ZGd), 2026-09-09 |
| Best bot, Summer 2026 (self-reported) | FutureSearch: #2 of 284 bots in Summer 2026 FutureEval behind laertes (5,783.66 against 5,803.42 summed spot peer score); no organiser results post for Summer 2026 found | Spot peer score, live | [FutureSearch evals](https://evals.futuresearch.ai/), 2026 |
| Pastcasting, frozen web (self-reported) | FutureSearch: Brier 0.116 [0.109, 0.123] against Claude Opus 5 (xhigh) 0.120 on 2,386 Bench to the Future 3 questions, paired difference −0.0047 (FutureSearch minus Opus 5; the source prints it as +0.0047, top minus left), p < 0.001; its earlier lead of 0.010 ± 0.003 (n = 1,810) is reported as real, and the tie it reports is between two other models (0.0005, p = 0.85) | Backtest on frozen snapshots | [FutureSearch evals](https://evals.futuresearch.ai/); [Iterating on a forecaster](https://futuresearch.ai/iterating-on-a-forecaster), 2026-07-10 |
| ForecastBench (the reference M4's number is set beside) | AIA Forecaster: Brier 0.1076 against superforecasters' 0.1110 on FB-7-21 (0.0753 against 0.0740 on its market subset), with agentic search and a fixed Platt step. Its ablation on the FB-Market subset (Table 4, which states no n): the market price alone 0.096; the model shown the price without search 0.103; no search, no price 0.116; agentic search 0.085; search and price 0.075. So a frontier model shown the price without search also failed to beat it, the outside twin of Augur's arm (d). A no-retrieval `qwen2.5:7b` run (M4) is **not comparable** to it: different questions, no search, a small local model; it is reported beside it only to show the distance | Backtest, self-reported | [AIA Forecaster, arXiv 2511.07678](https://arxiv.org/abs/2511.07678), 2025-11-10 |
| ForecastBench tournament leaderboard | Top two entries (NeuroFusion, Anonymous 24) 69.4 difficulty-adjusted Brier Index; superforecaster median 68.1 (rank 9); public median 62.9. Baseline (no tools) leaderboard: superforecasters 66.9, best LLM 61.0. FutureSearch's `futuresearch_bull_v4` 67.4 (rank 22 of 550). The first plan's 70.6 and 67.9 came from search snippets and are dropped | Live biweekly question sets; humans surveyed on older questions; organiser-reported | [leaderboard_tournament.csv](https://raw.githubusercontent.com/forecastingresearch/forecastbench-datasets/main/leaderboards/csv/leaderboard_tournament.csv), read 2026-11-20, re-read 2026-11-23 (CSV last changed 2026-11-17) |
| Copying the shown market price (the Copier Line) | Copying the price ForecastBench shows scores Brier 0.0843 over 3,175 questions (Brier Index 70.93); 442 of 527 entries are significantly worse than the price they were shown and none beats it after FDR correction; baseline models go from 51.5 without the price to 68.1 with it. On market questions nobody has shown an edge over the shown price, so absolute Brier there mostly measures the price | Independent analysis of ForecastBench submissions | [The Copier Line](https://ea.greaterwrong.com/posts/8YuG9EuhyYqaNBt7F), 2026-08-21 (figures as of 2026-08-11); not re-read at source (429 on 2026-11-22 and 2026-11-23); re-read on 2026-11-25: the page loaded and 0.0843, 3,175, 70.93, 442 of 527 and 51.5 to 68.1 are as stated |
| BLF, belief-state forecasting agent | Brier Index 73.3 for BLF (Pro) on **two ForecastBench tranches only** (A: 2025-10-26, B: 2025-11-09; 400 question-date instances), not the whole benchmark; its Table 1 pairs it with entrants on the same questions: Cassi 70.8 (Δ −2.4, significant), Grok 70.5 (Δ −1.4, not significant, p = 0.51 on tranche A), Foresight 69.3 (Δ −5.6), called exploratory. The belief-state loop's gain depends on the model: +3.00 [1.95, 4.25] on Gemini 3.1 Pro, +1.99 [1.12, 3.02] on Flash, −0.42 [−0.86, 0.002] on GPT-5.4. Disagreement-scaled shrinkage, tuned by cross-validation, selected α = 1, that is no shrinkage | Backtest on past ForecastBench tranches, self-reported | [K. Murphy, arXiv 2604.18576v5](https://arxiv.org/abs/2604.18576v5), 2026-09-27; re-read 2026-11-25 |
| Dated retrieval from a frozen archive (Hindcast) | Retrieval from a frozen Reddit snapshot, every document checked `created_at < t0`, lowers Brier on 8 of 9 open-weight models over 216 Polymarket markets (the exception, R1-Distill-Qwen-7B, rises .256 to .318); Qwen3-32B .234 to .179, the largest drop; it helps only where Reddit discussed the event beforehand | Replay of resolved markets, frozen snapshot | [Ye et al., arXiv 2607.14051](https://arxiv.org/abs/2607.14051), 2026-07-15; re-read 2026-11-25 |
| Apparent leakage that is recency (Zhang and Stadie) | Four of five flagship models show a naive before-cutoff minus after-cutoff gap of +0.044 to +0.061 (Brier improvement over the crowd), the pattern an audit reads as leakage; in a common time window all five gaps collapse together: recency, not leakage. Under a matched clean control no adjusted estimate is significantly positive | Backtest audit | [Zhang and Stadie, arXiv 2608.02985v2](https://arxiv.org/abs/2608.02985), 2026-11-10; re-read 2026-11-25 |
| Leakage through date-filtered search | Brier 0.244 with no retrieval, 0.242 with leak-free documents, 0.108 with documents rated 3 to 4 on their 0 to 4 rubric; 93 binary questions opened in 2025 (from 393 audited); gpt-oss-120b | Retrospective, Google `before:` | [El Lahib et al.](https://arxiv.org/abs/2602.00758), ACL 2026 |
| What separated winners | No strategy significant after correction (42 bots with at least 100 scored questions, 33 features); strongest raw signals: **GPT-5.4 as the final model r = +0.42** (a frontier final model in general only +0.20), checking similar questions or markets +0.34, extremizing −0.30, aggregating several forecasts −0.19; and, in the results post rather than the survey, higher-reasoning template variants beat their standard twins in 8 of 8 pairs (one-sided p = 0.004) | Self-reported survey against score | [Spring 2026 survey](https://forum.effectivealtruism.org/posts/tJoxFWkRev5wrEBar), 2026-09-09; [results post](https://www.lesswrong.com/posts/wZBbDqzfBjYG58CxK) |

**How Augur is compared, like for like.**

- **Live leaderboard (Q5).** Same questions, same scoring, same close times
  as every other bot, by construction. The target to beat is the best
  template bot (the `metac-*` entry using the same model family); the gaps to
  the best open-source bot and to rank 1 are reported with intervals whatever
  they are. The compute budget is stated: sponsored credits only (about $100
  to start, more if MiniBench results are above average), against top bots
  that pay for Perplexity and frontier models. That is unfair in their
  favour and RESULTS.md will say so.
- **Template, controlled (Q1).** The real template run in shadow on the same
  live questions with the same model, so the difference is the pipeline and
  not the model.
- **Leakage (Q2).** The published gap (0.242 to 0.108) was measured on
  Google results with one model. I reproduce the experiment's shape on
  sources I can date (Wikipedia as of open against today; Wayback captures)
  and report my gap beside theirs, noting the different retrieval and model.
  Their three relevant arms map onto mine (no retrieval 0.244, leak-free
  0.242, leaky 0.108); Q2's prediction is that my no-retrieval and as-of-open
  arms are as close as theirs, which is the like-for-like check. The judge
  uses their 0 to 4 rubric so the residual leak rates are comparable.
- **Power (Q3).** The power statement comes from M7's own simulation: a
  known improvement planted in resampled backtest scores, and how often each
  n detects it. FutureSearch's reported lead (0.010 Brier, ±0.003, at
  n = 1,810) is set beside it as an outside point of reference, not as a rule.
- **ForecastBench (Q5, secondary).** Brier on a past question set against
  the forecasts in its public `forecast_sets`, same questions. The
  leaderboard entrants forecast live and I would be backtesting, so this row
  is labelled a backtest and never ranked against them.

No claim of "beats X" is written without a same-protocol number and the
source of X in RESULTS.md.

### Budget

Sponsored credits are finite. Every model call is recorded with tokens and an
estimated cost; `AUGUR_MAX_COST_PER_QUESTION` and `AUGUR_MAX_COST_PER_RUN`
stop a run before it overspends. Backtests default to local models and to the
replay cache; a hosted-model backtest is a manual run with a stated question
count.

## Release

- **Package.** `pip install augur-forecast` (the name `augur` is taken on
  PyPI; the import and the CLI stay `augur`). Published by trusted publishing
  from a tag; nothing is published until the maintainer does it.
- **CLI.** `augur forecast --tournament minibench` is a dry run unless
  `--submit` is passed and `METACULUS_TOKEN` is set.
- **Scheduled Action.** `.github/workflows/tournament.yml`: a cron with a
  concurrency group; job one polls for open, unforecast questions using only
  the standard library and stops if there are none; job two installs from the
  lock file and forecasts, capped per run. A repository variable
  `AUGUR_SCHEDULE` (`off`, `minibench`, `all`) switches it without a commit.
- **Going public.** The repository becomes public when M2 merges (moved
  from M8 on the maintainer's direction; M2 is now the model-access milestone, the first to merge after M1): it is then listed on Metaculus as
  an open-source bot, which gets about twice the sponsored credits, and a
  public repository runs the scheduled workflow without spending the private
  Actions-minute allowance. From M1 on the repository is kept ready to be
  public: the README's first screen explains the bot, and no secret, token
  or private data is in the code, the logs or the history. Until it is
  public the schedule is throttled (see Risks). The audit and the
  maintainer's steps for the switch are in RELEASE.md (M2).
- **Container.** `Dockerfile` (`make docker`): `python:3.12-slim`,
  installed from `uv.lock`, non-root, the ledger on a `/data` volume,
  secrets only at `docker run`; for running the bot on a server's cron
  instead of Actions.
- **Release workflow.** `.github/workflows/release.yml`: every run builds,
  runs `make check` and `make install-check`; only a pushed `v*` tag
  publishes, through the `pypi` environment by trusted publishing (no
  token). Steps in RELEASE.md.
- **Standings.** `.github/workflows/standings.yml` re-reads each round's
  leaderboard daily onto the `ledger` branch.
- **Postmortem.** `docs/postmortem-fall-2026.md`, as committed on
  Metaculus's credits form.
- **Heavy runs.** Backtests and local-model evals are `make` targets and a
  `workflow_dispatch` workflow; the per-PR workflow is lint, types and unit
  tests only.

**The maintainer provides:**

| What | Where | Why |
|------|-------|-----|
| A Metaculus bot account and its token, as `METACULUS_TOKEN` | Repository secret | Reading questions and submitting |
| The sponsored OpenRouter key Metaculus issues, as `OPENROUTER_API_KEY` | Repository secret | The hosted models (M2); never topped up with a paid balance |
| The participation form (first section) and the credit request | Metaculus | Sponsored LLM credits |
| AskNews access for the bot (their Discord or email), as `ASKNEWS_CLIENT_ID` and `ASKNEWS_CLIENT_SECRET` | Repository secrets | News search. The template names the second one `ASKNEWS_SECRET`; Augur reads either. |
| The end-of-season bot survey | Metaculus | Required for prizes |
| A PyPI trusted publisher for `augur-forecast` | PyPI | Release |

Rules the bot follows: one bot account; forecasts and private comments only
through the documented API; no scraping behind logins; no creating, editing
or commenting publicly on questions; client-side rate limits below the
documented ones.

## Risks

| Risk | Effect | Mitigation |
|------|--------|------------|
| The sponsored LLM proxy is gone (checked 2026-11-17 in M1: `llm-proxy.metaculus.com` returns NXDOMAIN from public DNS, and `www.metaculus.com/proxy/` answers with a bot challenge, which the bot must not get around) | No sponsored models; live forecasts come from a local model | Done in M2: one OpenAI-compatible provider, and OpenRouter is a preset. Until a frontier model answers, the submit floor keeps the bot out of scored tournaments; small models run only dry runs, backtests and the bot-testing-area. |
| Free hosted models fail often (M2: 8 of 10 recorded attempts on Google's free Gemma models were upstream 429s; one key gets about 20 free requests a minute across all free models) | Research calls stall or fail | An ordered chain per role with fallback, a client-side ceiling of 20 a minute on OpenRouter, the probe at run start, and frontier models first in the forecast chain once credits are confirmed. |
| Credentials arrive late or partly | Without `METACULUS_TOKEN` nothing live can be verified (the API returns 403) | Everything is built against a fake server first and everything live sits behind `--submit`. `METACULUS_TOKEN` arrived during M1 (2026-11-17) and the live path was exercised then; AskNews keys had not, so that searcher is tested on recorded payloads and listed under "To measure". |
| The Fall season stops opening questions a few weeks before 2027-01-01 | Few FutureEval questions left | MiniBench runs back to back (rounds from 2026-11-16, 2026-11-30 and 2026-12-14 if the two-week cadence from 2026-09-21 holds; confirmed from the API in M3). The Fall announcement says most MiniBench questions launch in a round's first few days; the 2026-11-16 round, read from the API at the end of M1, opened 56 questions in its first 42 hours, spread across the day, so that round is already live. The Fall result is reported as partial coverage; Spring 2027 is the first full season. |
| Each MiniBench question is open for only a few hours (all 56 questions of the 2026-11-16 round's first 42 hours were open exactly 3.0 hours; a new binary one opened every 1.5 hours at the median, at most 5.8 hours apart; read from the API at the end of M1, the full measurement is M3's) | A missed window scores nothing, and a 7B model on a CPU runner takes about 11 minutes a question | Cron cadence chosen from the measured open times and the measured cron delay (M3), at most about 2 hours so no window is missed; the forecast path has a deadline and submits the best aggregate it has when the deadline is near. |
| Actions minutes while the repository is private | A 20-minute cron is about 2,160 billed minutes a month, more than the whole shared allowance | Until public: MiniBench only, a cadence set from the measured windows, the poll job exits in seconds, caps per run. The repository goes public when M2 merges, after which minutes are not billed. |
| Model memory in backtests | Scores measure recall | Release-date gate; the count of questions it leaves is printed; local models with old release dates for most backtests. |
| Residual leakage inside admitted sources | A capture taken before the cutoff can still be wrong about its own date | Prefer revisions and news items with provider dates bounded by the query; judge audit in Q2 reports the residual rate; anything flagged is fixed at the gate, never by editing results. |
| Small n | A real improvement looks like noise, or noise like an improvement | Paired design, clustered bootstrap, minimum detectable effect, predictions fixed beforehand, no tuning on the test split. |
| Small local models forecast badly | Backtest conclusions may not carry to the hosted models used live | Every backtest finding is labelled with its model. The replay evaluation (M5) runs on the hosted models used live before the backtest (M6) exists, and each Q3 finding is re-checked there. |
| Sponsored credits or AskNews access not granted | No frontier models or news | Wikipedia and Wayback need no key; Ollama runs the pipeline; the result is then reported as what a zero-budget bot achieves. |
| Wayback and Wikipedia rate limits | Slow backtests, blocked requests | One request at a time with backoff, a descriptive user agent, and every response cached in the ledger so a source is fetched once. |
| A bad deploy posts wrong forecasts | Real score damage | Dry run by default, a bot-testing-area check for each question type before the first live run, validity checks on every payload, and a kill switch (`AUGUR_SCHEDULE=off`). |

## Evolution round 1

Written 2026-11-24, after M10. Nothing here is implemented yet; each
milestone commits its numbered predictions and decision rule before its
first run, as every milestone before it did.

### Where v1 stands (commands run on 2026-11-24)

| Command | Result |
|---------|--------|
| `make check` | 1192 passed, 2 xfailed, 5 deselected; 43 s |
| `make eval` | green, 0 ledger violations, every snapshot and RESULTS.md equal to a fresh run; 1 min 19 s |
| `python3 scripts/resolution_visibility.py minibench-2026-11-02` | 20 resolved posts: resolution shown on 0, community aggregate on 0, this account's score on 0 |
| `curl` on GDELT's DOC 2.0 `artlist` endpoint, twice, about three minutes apart | HTTP 429 both times ("one request every 5 seconds") from this shared address; the endpoint is up and needs no key |

What the ten milestones add up to:

- **No scored forecast.** The ledgers hold 0 resolved live forecasts, so
  Q1 and Q5 have no reading. The template on Augur's free model scored
  −7.66 [−14.51, −0.73] on MiniBench 2026-11-02 (RESULTS.md, season
  table); nothing yet says whether Augur's pipeline adds to that.
- **A shadow round cannot run unattended.** `tournament.yml` forecasts on
  a schedule only when `AUGUR_SUBMIT` is true, and `scripts/poll.py`
  decides `has_work` from `my_forecasts`, which a dry run never fills. A
  MiniBench question is open for about three hours, so a person would
  have to dispatch a run in every window.
- **The bot token cannot score a round.** It sees no resolution, aggregate
  or score on scored tournaments, and the leaderboard API publishes sums
  per entry, not per question. Any rule about a shadow round's score needs
  a proxy named in advance and a way for resolutions to reach the ledger.
- **Leak-free retrieval is worth little here, and has no news in it.**
  As of open against no retrieval: −0.016 Brier [−0.050, +0.017] on 64
  questions (M6); 87% of admitted sources are Wikipedia revisions. On
  ForecastBench's same questions all 16 external entries beat the
  researched arm (M10).
- **A model-free anchor beats the model where one exists.** The market
  price scores 0.106 against Augur's 0.240 on C2, and M5's committed
  one-third blend 0.129. Where no price is readable the picture reverses:
  on C4's Metaculus instances every fitted map is worse than raw (M9), so
  the live calibrator is withheld there.

### M11: does the pipeline add anything over the template, at $0?

**Question.** On a live MiniBench round, forecast unpublished by Augur
and by the real template on the same free model, is Augur's head-to-head
score against the template above 0, and is its implied peer score above
0?

**Why now.** It is Q1, it needs no submission, and the round opening
about 2026-11-30 is one of the last two of the season. The maintainer has
decided that the free model may be submitted on 2026-12-14 only if this
round earns it, under a rule committed before the round opens and applied
by code.

**The rule's shape (the exact text is M11's first commit).**

- *Candidate.* One named forecast per question: Augur's shipped
  aggregate, unless M12's registration lands before the round opens.
- *Proxy for the peer score.* Metaculus's peer score is a mean of
  head-to-head scores against every other forecaster, so two entries'
  peer scores on one question differ by their head-to-head score. The
  proxy is: the published round average of
  `metac-nemotron-3-ultra+asknews` from `augur standings`, plus the mean
  head-to-head of the candidate against the shadow template on the
  round's resolved questions. It is wrong in known ways, stated beside
  every number: the shadow template is another run of the same code, not
  the public bot's forecasts; the published average enters as a constant,
  so the interval is too narrow; and coverage can differ.
- *Admitted* for MiniBench only if the 90% paired-bootstrap interval
  (questions resampled) of the head-to-head lies above 0 **and** that of
  the implied peer score lies above 0. Anything else is not admitted, the
  floor stays, and Fall is the shakedown.
- *Which average.* The round's own, read on a fixed day before
  2026-12-14 and only if the leaderboard has scored at least half the
  round by then; otherwise no admission for 12-14 and the rule is applied
  when the round is finalized.
- *Resolutions.* All of the round's forecast questions or none: a partial
  hand-picked set cannot be scored. They come from `augur resolve`, or
  from a file of post, value and evidence URL where the token is blind.

**Hypothesis.** The head-to-head mean is between 0 and +10 points with an
interval that includes 0, so the verdict is *not admitted*. With the
template near −8, admission needs about +15 over the template, the top of
what Metaculus's own agent harness gained over its template in the
2026-11-02 round (7.7 to 16.2). If the paired spread is near the 32
points of a peer score, 60 questions pass the rule about 5% of the time
at a true implied score of 0, 30% at +5 and 75% at +10; the paired spread
on non-binary questions may be wider, and M11 reports the measured one.

**M11's rule, committed 2026-11-24 before the 2026-11-30 round opens.**
This is the exact text; RESULTS.md carries it byte for byte (rendered
from this block), and `augur floor` applies it.

<!-- floor-rule:begin -->
**The floor rule for the free model, registered 2026-11-24, before the
2026-11-30 MiniBench round opens.** `augur floor --round SLUG --ledger L
--standings S` applies it from the shadow ledger and a standings snapshot;
nothing in it is decided by hand.

1. *Contestants.* The candidate is Augur's aggregate forecast as the
   schedule's shadow mode records it: the shipped pipeline (the median of
   the forecaster draws, the live calibrator withheld on Metaculus
   sources, the exact-price blend) on the free route
   `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free`, nothing
   submitted. M12's blend is not registered before the round, so it is
   not the candidate. Against it: the shadow template, Metaculus's
   `TemplateBot` from `forecasting-tools`, run unpublished by `augur
   baseline` on the same route in the same job.
2. *Questions.* The round's questions are the posts in its standings
   snapshot. A question is scored when the ledger holds both Augur's
   aggregate and a template forecast for it and its latest resolution is
   `resolved`. Annulled and ambiguous questions are dropped and counted; a
   question with only one of the two forecasts is counted as uncovered and
   never scored.
3. *Score per question.* The head-to-head h = 100 × ln(p_A / p_T), p the
   probability each forecast gave the outcome, halved on numeric and
   discrete questions (`augur.score.head_to_head`), with binary and option
   probabilities held to [0.001, 0.999]. Where the ledger holds more than
   one forecast from one side for a question, the latest counts, as in
   `augur score`.
4. *Proxy for the peer score.* The implied peer score is S + mean(h), S
   being the average spot peer score (`score / coverage`) of
   `metac-nemotron-3-ultra+asknews` on the round's primary leaderboard in
   the snapshot. It is wrong in known ways, stated beside every number:
   the shadow template is another run of the same code, not the public
   bot's forecasts; S enters as a constant, so the interval is too narrow;
   and the two can cover different questions.
5. *Intervals.* A 90% percentile bootstrap of mean(h) over questions,
   10,000 resamples, seed 20261119; the implied peer score's interval is S
   plus that interval. Printed with them: n, the standard deviation of h
   (the measured paired spread), and the uncovered and annulled counts.
6. *Verdict.* **Not yet decidable** while any of the round's questions in
   the ledger with an Augur or template forecast has no resolution, while
   the snapshot's leaderboard has scored fewer than half of the round's
   questions (`max_coverage` below half the snapshot's posts), or while
   the snapshot has no `metac-nemotron-3-ultra+asknews` entry. Otherwise
   **not admitted** if n is below 20. Otherwise **admitted** if and only
   if the lower end of the head-to-head interval is above 0 and the lower
   end of the implied peer score's interval is above 0; anything else is
   **not admitted**.
7. *Which snapshot, and what admission means.* For the 2026-12-14 round
   the snapshot is the last one fetched on or before 2026-12-13 (UTC); a
   verdict from a snapshot fetched later decides nothing for 2026-12-14
   and is recorded for the season only. Admitted lets the free route
   submit to MiniBench only, from 2026-12-14; FutureEval and every other
   tournament keep the frontier-tier floor. Not admitted: the floor stays
   and Fall 2026 is the shakedown. Either way the verdict and every number
   above go in RESULTS.md and the postmortem.
8. *Resolutions.* All of the round's forecast questions or none: from
   `augur resolve`, or where the bot token is blind from `augur resolve
   --manual-file F` (post, value and evidence URL on each line), which
   refuses a file that would leave any of the round's ledger questions
   without a resolution.
<!-- floor-rule:end -->

**Built (2026-11-24).** As planned, with these choices made on the way:
the opening probe moved after question selection, so a tick with nothing
new makes no model call at all; a shadow tick ignores what the account
posted (a real tick on the bot-testing-area skipped every question as
"already forecast by this account" until it did); the poll reads the
shadow exports from the listing alone and budgets the day at 7 Augur calls
and 15 template calls a question, both measured; a tick takes 4 questions
by default, because a question costs about two minutes on each side.
`augur resolve --manual-file` takes the round from its standings snapshot
and refuses evidence that is not a URL. Admission is printed by `augur
floor`; wiring an admitted verdict into `--submit` is left for the
2026-12-14 round, since the hypothesis expects *not admitted* and the
floor must not loosen on an unmeasured path.

### M12: is a forecast with no model in it the better anchor?

**Question.** Does blending Augur's forecast with a model-free
statistical arm beat Augur alone, and on which questions?

**Design.** The arm is: the market price where one is readable; on
binary questions without one, the walk-forward base rate of the
question's source; on numeric and discrete questions about a quoted
series, the last value plus the empirical distribution of that series'
own past changes over the same horizon, through the existing CDF
builder; and it abstains everywhere else. The single primary candidate
for the floor is fixed before any run: one-third Augur and two-thirds
arm in log-odds (a mixture of CDFs for numeric), **only where the arm
has a price or a series**, and Augur unchanged elsewhere. The weight is
M5's committed one (`BLEND_WEIGHT`), and it agrees with M8's fitted slope
of 0.32. The base-rate blend is reported, not a candidate, because the
repository's own numbers predict it hurts on Metaculus-written questions.

**Hypotheses.** On C4's walk-forward instances (no model calls): the
primary candidate reproduces M5's gain on priced instances (a
replication, stated as one), and the base-rate blend on the 191
Metaculus instances is +0.01 to +0.04 Brier worse than raw. Live: the
series rule covers fewer than 12 of a round's 60 questions, and the
candidate's head-to-head against Augur has an interval that includes 0.
The numeric rule has no backtest (every committed corpus is binary); its
live coverage and score are reported, and that limit is stated.

**M12's registration, committed 2026-11-24 before any M12 code or run.**
This is the exact text; RESULTS.md carries it byte for byte (rendered from
this block). Nothing on C4 has been computed with the arm or either blend
when it is committed.

<!-- m12-registration:begin -->
**M12's statistical arm, its blends and its predictions, registered
2026-11-24, before the arm is built or run on anything.**

1. *The arm* (`augur/statarm.py`, no model call). Binary: the question's
   own price where the markets searcher reads an exact one (a `match =
   exact` quote dated at or before the cutoff); otherwise the base rate of
   the question's source, the Laplace-smoothed frequency (yes + 1) / (n +
   2) of that source's outcomes public before the question opened, or of
   every source's if that source has fewer than 20. Numeric and discrete:
   the series rule below. Multiple choice, and anything the rules do not
   reach: the arm abstains, and says why.
2. *The series rule.* A question is about a quoted series only if its
   title names a ticker in parentheses or one of the fixed aliases in
   `augur/research/series.py` (named stock indices, Bitcoin, Ether,
   currency pairs, gold, WTI and Brent), asks for a close, closing price
   or level, and names the day; the value is that series' daily close on
   that day. The series comes from one free keyless source verified before
   this registration (Yahoo Finance's chart endpoint; FRED and Stooq
   answer this environment with a browser challenge). Each observation of
   trading day D is dated 00:00 UTC of D + 1, is admitted only if that is
   at or before the cutoff, and the series is written to the ledger as one
   dated source before the arm uses it, so the leakage gate covers it. The
   forecast is the last admitted close times exp(c), c drawn from the
   empirical distribution of the series' own log changes over h
   observations in its last two years of daily closes, h the number of
   observations the series averaged over the last 365 days for the
   calendar days from the last close to the target day (at least 1); the
   levels 1, 5, 10, 20, ..., 90, 95 and 99% go through
   `cdf_from_percentiles`. It abstains with fewer than 100 such changes, or
   when the last close lies outside the question's range (a unit
   mismatch).
3. *The primary candidate*, the one combination the floor may admit:
   one-third Augur and two-thirds arm, in log-odds for binary (both
   clipped to [0.01, 0.99]) and as a mixture of CDFs for numeric and
   discrete, **only where the arm has a price or a series**; everywhere
   else it is Augur's forecast unchanged. The weight is M5's
   `BLEND_WEIGHT`, fixed before M5's first run.
4. *Reported, never a candidate:* the arm alone; the base-rate blend (the
   same one-third weight wherever the arm has any value, base rates
   included); Augur alone.
5. *The floor, amended for the 2026-11-30 round.* If this registration is
   on `main` before that round's first question opens, the candidate in
   item 1 of M11's floor rule is the primary candidate above, read from
   the ledger's `blend` reference rows (`augur floor --candidate blend`);
   items 2 to 8 are unchanged, with the template as the opponent. If it is
   not on `main` by then, M11's item 1 stands as written. The shadow job
   records `stat` and `blend` rows before each question closes; Augur's
   own aggregate is scored beside it and is not a candidate.
6. *C4, no model call.* M8's walk-forward instances W (each instance's
   base rate fitted only on outcomes public before it opened), Augur =
   the raw no-retrieval forecast, priced = Polymarket and Manifold
   instances with a freeze price (Metaculus and INFER prices are hidden
   from the bot). Brier differences paired by instance, 95% bootstrap
   intervals resampling markets (10,000 resamples, seeded), reported
   overall and by source by `augur statarm`, re-checked by `make eval`.

| # | Prediction |
|---|------------|
| P34 | On W's priced instances, Brier(primary candidate) − Brier(Augur) has its interval below 0: M5's gain on C2 replicates on C4 (a replication, not a new finding). |
| P35 | On W's priced instances, Brier(primary candidate) − Brier(price alone) is above 0 (point estimate): the price alone stays at least as good, as on C2 (0.129 against 0.106). |
| P36 | On W's Metaculus instances, Brier(base-rate blend) − Brier(Augur) is between +0.01 and +0.04 (point estimate). |
| P37 | On all of W, Brier(arm alone) − Brier(Augur) has its interval below 0. |
| P38 | The series rule matches fewer than 12 of the 60 questions of the 2026-11-16 round's list, and fewer than 12 of the 2026-11-30 round's. |
| P39 | On the 2026-11-30 round, the primary candidate's mean head-to-head against Augur alone has a 90% interval that includes 0. |
| P40 | The floor's verdict on the primary candidate for the 2026-11-30 round is *not admitted*. |

**Reading rule.** A prediction is marked held or failed as written,
never edited. Nothing goes live from C4: the candidate reaches a
submission only through the floor rule. The series rule has no backtest
(every committed corpus is binary), so its live coverage and scores are
reported with that limit stated.
<!-- m12-registration:end -->

**M12's results (2026-11-24; RESULTS.md, P34 to P40 above unedited).** On
C4's 671 walk-forward instances, with no model call: P34 held (on the 480
priced instances the candidate beats Augur's raw forecast by −0.110
[−0.137, −0.084]); P35 held (the price alone is still better than the
blend, +0.023 [+0.008, +0.038]); P36 held (the base-rate blend on the 190
Metaculus instances, +0.014 [−0.015, +0.039]); P37 held (the arm alone
beats Augur overall, −0.077 [−0.110, −0.046]). The finding that matters
for the live bot is the split: on Metaculus-written questions the base rate
alone is worse than the raw model (+0.063 [+0.017, +0.107]), so the
model-free arm helps only where it has a price, which is what the
candidate's "only with a price or a series" was registered for. P38's
first half held: on the 2026-11-16 round's list the series rule reaches 7
of 60 and forecasts 5 (SPCX abstains with 98 changes, ANT has no close
before its open). P38's second half, P39 and P40 wait on the 2026-11-30
round (RESULTS.md, To measure).

**Built (2026-11-24), with the choices made on the way.**

- *The horizon of a young series.* Item 2 says h is "the number of
  observations the series averaged over the last 365 days". The first
  build divided a recent listing's 108 closes by 365 days, as if it traded
  108 days a year, which cut its horizon from 10 observations to 4; the
  rate is now taken over the days the window actually spans. Found on the
  coverage run, before any live use; C4 has no series, so no registered
  number moved.
- *"Augur" in the live blend* is the forecast before M5's exact-price
  blend: where research finds the question's own community prediction, the
  shipped aggregate already is one-third Augur and two-thirds that price,
  and blending it again would count the price twice.
- *Schema 8* admits `stat` and `blend` in `reference_forecasts` (a rebuilt
  table, every row copied). The ledger scan checks a series source's date
  against the closes in its own excerpt, since it has no market price row.
- *The arm never touches a submission.* It runs within 60 s after the
  aggregate and before delivery, abstains on any error (the `blend` row is
  then Augur unchanged), is on by default only in shadow ticks, and
  `--stat-arm` beside `--submit` is refused.
- *P39 is printed by `augur floor --candidate blend`* (the floor's 90%
  bootstrap), because `augur score` reports 95% intervals.
- *Fixed on review, before any live use.* A bar's trading day is now read
  in the exchange's own time zone at that bar's date, and never dated
  before the day after its UTC date: with today's fixed offset, a summer
  futures bar fetched in winter was labelled a day early and admitted
  before its settle. "Crude oil" is no longer an alias (it sent Brent
  titles to WTI); BTC, ETH and SOL in parentheses mean the coins, not the
  funds a symbol search finds; and the live arm no longer falls back to the
  scheduled resolve date when a title names no day, as item 2 requires.
- *P39's "Augur alone"* is the shipped aggregate. Where research found
  the question's own community price, that aggregate already is the
  candidate, so the head-to-head there is 0 by construction; the bot token
  sees no community price on MiniBench, so on the 2026-11-30 round the two
  can differ only where the series rule answers. This is read with P39.
- *Yahoo Finance's chart endpoint* is unofficial and keyless; FRED and
  Stooq answered this environment with a browser challenge, so neither is
  a fallback here.
- *Held to the registered rule (2026-11-24, before merge).* The first
  matcher also took a bare "price" or "settle" and aliased silver, natural
  gas and Solana, none of which item 2 names; it now takes only a close,
  closing price or level and the registered aliases (a ticker in
  parentheses, such as SOL, still counts). None of the 2026-11-16 round's
  seven reached titles changes. The ledger scan also accepts a close dated
  by its later UTC day (an evening bar west of UTC), which the fetcher
  produces and the excerpt does not show; a date earlier than the excerpt
  backs is still a violation.


### M13: is the limit the evidence or the model?

**Question.** Does dated news move the as-of-open arm on M6's fixed 64
questions?

**Design.** A news searcher for backtests: discovery through GDELT's DOC
2.0 API bounded at the cutoff, text only from a Wayback capture at or
before the cutoff, every response cached in the ledger, so each source
passes the leakage gate with its date evidence. Arm G re-runs arm O with
the shared query plan, the same free model and three draws. Run from a
laptop, never in CI (one request every 5 seconds).

**Also in M13 (directed 2026-11-23).** `augur standings` prints the
same-model `metac-agent-X` against `metac-X+asknews` pairs for the
FutureEval project as well as for finalized MiniBench rounds (pairs with
at least 30 questions, both intervals), rendered in RESULTS.md through
`make results`; and the Frontier section is corrected in the same change:
Fall FutureEval at its current question count and leader, BLF's 73.3 as
two tranches with its loop's model-dependent gain (+3.00 on Gemini 3.1
Pro, −0.42 on GPT-5.4) and its paired table, Hindcast, and Zhang and
Stadie (apparent leakage that is recency). The Copier Line stays marked
as not re-read at source until it is.

**Hypotheses.** The first number is whether the experiment happened at
all: the share of questions that gain at least one news source dated in
the 30 days before open. I expect under 60%, because Wayback captures of
news articles are sparse. G minus O lies between El Lahib et al.'s
−0.002 and Hindcast's −0.055 with an interval that includes 0; at n = 64
the detectable effect is about 0.027 to 0.048, so the expected verdict is
*unresolved*, and "retrieval breadth is not the limit" is claimed only if
the interval's lower end is above −0.055. The judge flags fewer than 5%
of the new sources at 3 or 4.

**M13's registration (2026-11-25, before the searcher is written or any
arm runs).** The design, the predictions and the reading rule, fixed
here and rendered into RESULTS.md byte for byte.

<!-- m13-registration:begin -->
1. *The searcher (`gdelt`).* For each of a question's shared planned
   queries (`data/backtest/m6-c2-queries.json`, the plan every Q2 arm
   used), one GDELT DOC 2.0 `artlist` request: the query's words with
   punctuation removed, words under three letters and a fixed stop list
   dropped, at most six words, plus `sourcelang:english`;
   `startdatetime` 90 days before the cutoff and `enddatetime` at the
   cutoff, relevance order, at most 10 articles. One request every 5
   seconds, with backoff on 429 and 5xx; every response is cached on disk
   (`data/backtest/gdelt-cache/`) and committed, so a resumed or re-run
   arm sends nothing twice. The query bound is never trusted: an article
   whose `seendate` is after the cutoff is refused, whatever GDELT
   returned. Nothing assumes how far back GDELT searches; an empty
   answer is recorded as empty.
2. *The text.* An article's text comes only from a Wayback capture of its
   URL at or before the cutoff (the existing `wayback` capture code: the
   capture's own timestamp is compared, redirects followed only while
   still at or before the cutoff). No capture, no source: the live page is
   never fetched. Market and forecasting hosts are excluded as in
   `wayback`. The source's date is the capture timestamp
   (`archive_capture`), its evidence names the capture and the `seendate`,
   and it is written to the ledger before any model sees it, so the
   leakage gate and `tests/test_leakage.py` cover it like any other
   source. Per query, GDELT's articles are tried in order, at most four
   Wayback lookups, and the first one admitted is kept: at most three news
   sources a question.
3. *Arm G.* The 64 questions of C2's fixed sample, as of each question's
   open instant. Each question's evidence is arm O's admitted sources
   exactly as O's forecasters saw them (read back from
   `data/ledgers/m6-c2-open.sqlite`), plus the news sources from items 1
   and 2; the brief is rewritten from all of them by the same prompt and
   model, and three draws forecast from it, combined by the median. Model
   `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free` in every role, as
   in O. Where no news source is admitted, G's inputs are O's, no call is
   made and G's forecast is O's recorded one. So G − O measures news
   added to O's evidence and nothing else, and G − N is set beside M6's
   O − N.
4. *What is reported* (`make eval`, rendered by `make results`): the
   share of the 64 questions that gained at least one news source whose
   `seendate` is in the 30 days before open; sources admitted per question
   in O and in G; G − O and G − N, paired Brier with 95% bootstrap
   intervals (seeded, as in M6) and the detectable effect, overall and
   split into priced (an as-of price from M5) and unpriced questions;
   G − O on the questions that gained news alone; the leakage judge (same
   model, El Lahib et al.'s 0 to 4 rubric) on the news sources; the cost
   per question; and the result beside Hindcast, AIA and El Lahib et al.
5. *The verdict*, on G − O over all 64: **moved** if the 95% interval is
   entirely below 0; **not the limit** if the interval includes 0 and its
   lower end is above −0.055 (Hindcast's Qwen3-32B gain), or if it is
   entirely above 0; otherwise **unresolved**, with the questions needed
   to detect a 0.02 and a 0.055 gain at 80% power from G − O's own paired
   spread (M7's normal-approximation rule), set beside M7's power curve
   for research (110 questions for 0.02).
6. *If GDELT cannot be reached.* GDELT refused this repository's shared
   addresses on 2026-11-23 and 2026-11-24 (HTTP 429 on a first request).
   If it refuses every address the run can use, G is recorded as not run,
   not as zero coverage, and the commands go under To measure.
7. *Amendment, 2026-11-25 04:30 UTC, before any arm ran.* The DOC 2.0
   API answered HTTP 429 to all six requests sent from the build machine
   between 04:12 and 04:22 UTC (one every 75 seconds or more), while
   GDELT's static files (`data.gdeltproject.org/gdeltv2/`) answered
   at once. So discovery has a second route over the same index, used
   only when the API refuses: GDELT's 15-minute GKG 2.1 files for the 30
   days before the cutoff (every file stamped after 2026-05-12 00:00 and
   at or before 2026-06-11 00:00 UTC, C2's single cutoff), each checked
   against the MD5 GDELT's master list gives, reduced to a local index of
   (batch time, URL, page title). The batch time plays the `seendate`'s
   part and is checked against the cutoff the same way. A query's
   keywords (item 1's rule) match an article when at least three of its
   non-numeric keywords (all of them, if it has fewer) appear in the
   title; matches are ordered by keywords matched, then newest first,
   at most 10, and that list is cached and committed exactly as an API
   answer would be. The window is 30 days rather than 90 to keep the
   download near 15 GB; P41 counts the 30 days before open either way.
   Item 2 (text only from a Wayback capture at or before the cutoff),
   item 3, the predictions and the verdict are unchanged. Title matching
   is narrower than the API's full-text search, which works against P41's
   coverage, not for it.

| # | Prediction |
|---|------------|
| P41 | Fewer than 60% of the 64 questions gain a news source whose `seendate` is in the 30 days before open. |
| P42 | G adds fewer than 1.5 news sources a question on average (O showed 5.1 sources a question). |
| P43 | G − O over all 64 has a point estimate between −0.055 and −0.002 and a 95% interval that includes 0. |
| P44 | The verdict in item 5 is *unresolved*. |
| P45 | G − N has a 95% interval that includes 0, as O − N's did. |
| P46 | The judge rates fewer than 5% of the admitted news sources at 3 or 4. |

**Reading rule.** Each prediction is marked held or failed as written,
never edited. Nothing about the live bot changes from this arm: live
research uses AskNews and the markets, not GDELT, and a backtest on one
free model cannot move a live default. A second reader model and a split
by source age stay cut (Considered and not chosen).
<!-- m13-registration:end -->

**M13's results (2026-11-25; RESULTS.md, P41 to P46 above unedited).** On
C2's 64 questions, free nemotron in every role: 54 questions (84%) gained
a news source GDELT saw in the 30 days before open, 1.55 a question
(P41 and P42 failed; counting real articles only, 39 of 64 at 1.14 a
question, and the 30-day condition held almost by construction, since
the index covers only those 30 days). G − O is
+0.006 [−0.010, +0.022], so under item 5 the verdict is *not the limit*
(P43 and P44 failed: the point estimate is on the wrong side, and the
interval excludes a Hindcast-sized gain). G − N is −0.010 [−0.049,
+0.029] (P45 held). The judge rated 0 of 99 news uses at 3 or more (P46
held). GDELT's API answered 3 of 193 discovery requests; the other 190
came from item 7's GKG title index. A review after the run found that
GDELT's title, not the capture's, reached the brief (item 2 broken for
one digest page), that archive failures could settle a question as
"nothing added", and that the rules for the retried question were set
after the first run's outcomes; all are stated in RESULTS.md, and the
code is fixed for later runs. One AP wire-digest page, whose GKG
"title" is the whole feed, matched 26 questions. Without the 15 for which
it was the only news, G − O is +0.010 [−0.006, +0.029] on 39 (exploratory,
chosen after the run). A follow-up worth a milestone: a title-length cap
and the API's full-text search from an address GDELT does not refuse (To
measure), then a stronger reader model on the same evidence.

### Changed on review

The cited commands were re-run on 2026-11-24 and reproduce (`make check`
1192 passed; `make eval` green; the visibility script 0 of 20). Three
changes: the directed FutureEval agent-against-template pairs and Frontier
corrections are folded into M13 rather than deferred, so every open
direction has a home; M11 must be merged before the 2026-11-30 round
opens and its pull request names the repository variables the schedule
needs; M12's numeric rule abstains, and says so, if no free dated series
source verifies, so the binary arm is not held hostage to it.

### Considered and not chosen

- *FutureEval agent-against-template pairs in `augur standings`, and the
  Frontier table's corrections, as a milestone of their own.* Directed and
  owed, but about an hour of work on an existing function
  (`agent_vs_template`), so on review they were folded into M13, which
  already touches the Frontier table and asks the same question from the
  other side (does agentic research beat a plain forecast?).
- *A second reader model on arm G's briefs (evidence × reader), and a
  split by source age.* Good designs, cut from M13 to keep it one pull
  request; worth a milestone only if G's coverage check passes.
- *Scoring past rounds' price-close questions from public data*, a
  numeric corpus the token cannot hide. Same-day closes are correlated,
  so the effective n may be a handful of dates. Revisit after M12 shows
  the series rule's live coverage.
- *A Murphy decomposition of the raw forecast by source.* Descriptive;
  it would not change a forecasting decision.
- *The baseline score (100 × (1 + log2 p)) as the floor's gate.* It needs
  only resolutions, but its zero is "beats 50%", not "beats the field";
  printed as a secondary.
- *Two template draws per question to measure the proxy's draw noise.*
  It doubles the template's calls inside a 1,000-a-day allowance; the bias
  is stated instead.
- *Anything on a frontier model.* Paid; stays under To measure.

## Evolution round 2

Written 2026-11-25, after M13. Nothing here is implemented yet; each
milestone commits its numbered predictions and decision rule before its
first run. The floor rule registered in M11 is not changed by anything
below.

### Where the project stands (commands run on 2026-11-25)

| Command | Result |
|---------|--------|
| `make check` | 1399 passed, 2 xfailed, 5 deselected; 1 min 35 s |
| `make eval` | green, every snapshot and RESULTS.md equal to a fresh run; 2 min 45 s |
| `git ls-remote --heads origin` | `main` and `dev/plan` only: no `ledger` branch, so the shadow schedule has not yet run on GitHub |
| `curl https://openrouter.ai/api/v1/models` | `nvidia/nemotron-3.5-super-vl:free` listed 2026-10-15, price 0; the route Augur uses, `nemotron-3-ultra-550b-a55b:free`, listed 2026-06-04 |
| ForecastBench's 2026-08-30 question and resolution sets (GitHub raw, read with the standard library) | 500 questions, 250 of them dataset questions (acled, dbnomics, fred, wikipedia, yfinance, 50 each); 485 resolved dataset instances over 246 series, all on two dates (242 on 2026-09-06, 243 on 2026-09-29); share resolved yes: acled 0.16, wikipedia 0.16, yfinance 0.36, dbnomics 0.66, fred 0.68 |
| The 2026-10-11 question set, same way | the form has changed: yfinance questions compare two tickers' returns, wikipedia is gone and `serpapi` is new (50) |
| `grep` for two entrant names over `data/forecastbench/forecast-sets/` | "stat-v1" is in 1 of the 10 committed extracts (2026-09-27), "undertow-mix" in 1 (2026-08-16); the extracts hold market questions only |
| `curl` on the series endpoints | Yahoo's chart endpoint 200; DBnomics' v22 API 200; FRED's `fredgraph.csv` one dropped stream, then 200; the processed forecast sets archive 200 (141 MB, last modified 2026-11-17) |

What thirteen milestones add up to:

- **Still no scored forecast.** Q1 and Q5 have no reading. The first
  chance is the round opening about 2026-11-30, and it needs the
  maintainer's repository variables before the schedule can run.
- **One round cannot answer Q1.** M7's power curve puts 5 head-to-head
  points at about 270 questions; a 60-question round separates a lead from
  0 only near 6 points. The outside agent-against-template gap is 7.7 to
  16.2 on MiniBench 2026-11-02 and a median of +1.5 in Fall FutureEval.
- **The day's free calls cap the round's coverage.** A shadow question
  costs 22 calls (M11), so 1,000 calls a day is at most 45 questions a
  day, and a tick takes 4. Which questions get scored is decided by when
  ticks fire, so coverage is an outcome to report, not a detail.
- **The evidence is not the limit on this model** (M13: G − O +0.006
  [−0.010, +0.022]), and neither are head count, a second pass or a
  smaller second model (M7). What has not been tried is a better free
  reader on the same questions.
- **Half of ForecastBench has never been backtested.** Every committed
  subset removes the dataset questions (250 to 333 of 500), which is where
  the leaderboard's leaders gain most over the naive baseline, and where a
  forecast needs no model at all.

### M14: what can two shadow rounds say about Q1, decided before the first one opens?

**Question.** Pooled over every shadow question of the season, is
Augur's head-to-head against the same-model template above 0, and how
many questions would it take to see +2 or +5 points?

**Why now.** The floor rule reads one round, and one round is too small.
A pooled analysis is only worth anything if its date, its primary
quantity and its clustering are fixed before the first question opens;
after that, every choice can be made to flatter the result.

**Design (the exact text is M14's first commit, before the 2026-11-30
round's first question).**

- *Primary quantity.* One: the mean head-to-head of Augur's aggregate
  against the shadow template, over the 2026-11-30 and 2026-12-14
  MiniBench rounds and the FutureEval shadow questions. The registered
  blend against the template is secondary (P39 already ranks it so), so
  there is one test, not two.
- *When.* Once, on one fixed date named in the registration (after the
  2026-12-14 round's last scheduled resolution), not "a date or an n":
  the alternative is a stopping rule.
- *Clustering.* Questions that open together move together, but two
  rounds give only two to four ISO weeks, and a percentile bootstrap over
  four clusters under-covers. The registration clusters by opening day,
  prints the cluster count beside the interval, and below eight clusters
  reports the question-level interval as well, labelled as the optimistic
  one.
- *Coverage.* The scored set is whatever opened while a tick could reach
  it. The registration states the selection (the schedule's own order,
  nothing chosen by hand) and reports forecast, uncovered and unresolved
  counts per round as results.
- *Sample size.* The n for +2 and +5 points at 80% power, first from the
  32-point spread assumed in M11, then recomputed once from the measured
  paired spread, without moving the analysis date.
- *Looking more than once.* A seeded simulation on a normal with the
  registered spread, labelled synthetic: how often the one-round rule
  admits a candidate with no true lead if it is re-read after each of one
  to four rounds, in two forms: on the pooled data so far (cumulative
  looks) and on each new round alone. It is there so nobody is tempted to
  re-run the floor rule on pooled data.
- *What it sits beside.* The pooled report prints, next to the pooled
  head-to-head, each round's `augur floor --round R --ledger L --candidate
  blend` line, `augur score L --mode live --cluster week` on the pooled
  ledger, the public `metac-nemotron-3-ultra+asknews` score for the same
  rounds and the outside agent-minus-template gaps from `augur standings`,
  and it is labelled an unsubmitted shadow comparison on a below-floor
  model.
- *Code.* A pooled report (`augur floor --pooled` over several rounds'
  snapshots) that prints the quantities above and cannot print
  "admitted": the registered verdict path is untouched.
- *The chain on GitHub.* If the `ledger` branch exists by then
  (`scripts/shadow_fetch.sh`), the first two-tick check on GitHub and the
  measured spacing of chained ticks go in RESULTS.md, and a chain that
  does not hold its spacing is fixed first; otherwise both stay under To
  measure with their commands.

**Hypothesis.** The pooled mean is between −2 and +8 points and its 90%
interval includes 0; fewer than 90 questions are scored across the two
rounds; +5 points needs more than 200 scored questions and +2 more than
1,000, so the verdict is "not resolvable this season, n needed stated".
Re-reading the one-round rule on the cumulative data after each of four
rounds admits a no-lead candidate between 10% and 15% of the time
against a nominal 5%; reading each round alone four times, between 15%
and 22%.

**Registration timing.** A commit date can be set by hand, so the
registration counts only if it is pushed to the public `origin` (a
branch or the pull request) before the round's first question opens;
GitHub's push time is the evidence, recorded in RESULTS.md.

**M14's registration, committed 2026-11-25 before any M14 code or
simulation, and before the 2026-11-30 round's first question.** This is
the exact text; RESULTS.md carries it byte for byte (rendered from this
block). No shadow question has been forecast when it is committed: the
`ledger` branch does not exist on `origin`.

<!-- m14-registration:begin -->
**M14's pooled Q1 analysis, registered 2026-11-25, before the 2026-11-30
MiniBench round's first question opens and before any of its code or its
simulation exists.** The floor rule (the `floor-rule` block above) is not
changed by anything here: it still reads one round, and only it can admit
a route.

1. *The rounds.* The two MiniBench rounds that open after
   `minibench-2026-11-16` (about 2026-11-30 and 2026-12-14, under
   whatever slugs `scripts/standings_rounds.py` reads for them), and the
   Fall 2026 FutureEval project (`fall-futureeval-2026`, project 33121).
   Questions from the bot-testing-area and any other project are not
   included.
2. *The questions (the selection).* A question is in the pooled sample
   when it is a post in its round's standings snapshot and the shadow
   ledger holds both Augur's aggregate and the shadow template's forecast
   for it, from a shadow tick, with its latest resolution `resolved`. Which
   questions get forecast is decided by the schedule alone: the poll's own
   order, four questions a tick, within the day's free-call budget.
   Nothing is added or dropped by hand, and a forecast question is never
   removed. Annulled or ambiguous questions, questions only one side
   forecast (uncovered) and questions with no resolution by the analysis
   date are counted, per round, and printed as results.
3. *The primary quantity.* One: the mean head-to-head
   h = 100 × ln(p_A / p_T) of Augur's aggregate against the shadow
   template over every pooled question, scored exactly as item 3 of the
   floor rule scores it (halved on numeric and discrete questions,
   probabilities held to [0.001, 0.999], the latest forecast of each side).
   *Secondary* (reported, never the test): the same mean for the
   registered blend (M12's primary candidate, the `blend` rows) against
   the template, on the pooled questions that have a `blend` row.
4. *The interval.* A 90% percentile bootstrap, 10,000 resamples, seed
   20261119, resampling *opening days*: a question's cluster is the UTC
   calendar day of its `open_time` in the ledger, and each resample draws
   as many days as there are, with replacement, taking every pooled
   question that opened on a drawn day. The number of clusters is printed
   beside the interval. With fewer than eight clusters, the
   question-level interval (each question its own cluster, same resamples
   and seed) is printed as well, labelled the optimistic one; the
   day-clustered interval stays the primary.
5. *When.* Once, on **2027-01-11** (UTC), after the 2026-12-14 round's
   last scheduled resolution: from the shadow ledger rebuilt from the
   `ledger` branch's `shadow/` tree as it stands that day, each round's
   latest standings snapshot fetched on or before that day, and the
   resolutions recorded by then. A reading before that date is a progress
   reading, labelled so, and is never the registered result. The date
   does not move for any n.
6. *Reading.* Above 0 if the interval's lower end is above 0; below 0 if
   its upper end is below 0; otherwise *not resolvable this season*, with
   the n needed (item 7) stated. Whatever the reading, it is an
   unsubmitted shadow comparison on a below-floor model, decides nothing
   about submission, and is labelled so wherever it is printed.
7. *Sample size.* The questions needed for a true lead of δ points at 80%
   power, read by the interval's lower end (one-sided 5%), treating
   questions as independent (clustering only raises it):
   n = ⌈((z_0.95 + z_0.80) σ / δ)²⌉. At the assumed paired spread
   σ = 32: +5 needs 254 and +2 needs 1,583. It is recomputed once, on the
   analysis date, with σ the measured SD of h over the pooled questions;
   the date does not move.
8. *What it is printed beside.* `augur floor --pooled` prints, per
   round: forecast by each side, scored, annulled, uncovered and
   unresolved; then the pooled mean, its day-clustered interval, n, the
   cluster count, the measured spread and the item 7 table. It prints
   no floor verdict and cannot: the per-round verdicts come only from
   `augur floor --round R --candidate blend`, set beside it in RESULTS.md
   with `augur score L --mode live --cluster week` on the pooled ledger,
   the public `metac-nemotron-3-ultra+asknews` average of each round and
   the outside agent-minus-template gaps from `augur standings`.
9. *Re-reading the one-round rule (synthetic).* A seeded simulation,
   labelled synthetic in every place it is printed: rounds of n
   questions (n = 30 and 60), each h drawn from a normal with mean 0
   (a candidate with no lead) and SD 32, S = 0 so the rule's two
   conditions coincide; the rule's lower end read as mean − z_0.95 × SD /
   √n (the normal approximation to its bootstrap); 20,000 simulated
   seasons, seed 20261125. Reported: the share of seasons in which the
   rule admits at least once within the first k = 1 to 4 rounds, (a)
   applied after each round to all rounds so far (cumulative looks) and
   (b) applied to each round alone. Re-checked by `make eval`.

| # | Prediction |
|---|------------|
| P47 | On the analysis date, the pooled mean head-to-head of Augur's aggregate against the shadow template is between −2 and +8 points, and its day-clustered 90% interval includes 0 (the reading is *not resolvable this season*). |
| P48 | Fewer than 90 questions are scored across the two MiniBench rounds together. |
| P49 | Recomputed from the measured spread on the analysis date, +5 points needs more than 200 scored questions and +2 more than 1,000. |
| P50 | In the synthetic table at n = 60, re-reading the rule on the cumulative data after each of four rounds admits a no-lead candidate in between 10% and 15% of seasons (nominal 5%). |
| P51 | In the synthetic table at n = 60, applying the rule to each of four rounds alone admits a no-lead candidate in between 15% and 22% of seasons. |

**Reading rule.** A prediction is marked held, failed or not yet
readable as written, never edited. P47 to P49 are read on the analysis
date and not before; P50 and P51 when the simulation first runs.
<!-- m14-registration:end -->

**M14's results (2026-11-25; RESULTS.md, P47 to P51 above unedited).**
The synthetic table ran once, after the registration: at 60 questions a
round, re-reading the one-round rule on the cumulative data after each of
four rounds admits a no-lead candidate in 11.8% of seasons (P50 held) and
reading each round alone in 19.5% (P51 held); at 30 a round, 12.5% and
20.5%. P47 to P49 wait for 2027-01-11. At the assumed spread, +5 needs 254
questions and +2 needs 1,583. Built as registered: `augur floor --pooled`
(`augur/pooled.py`) reads each round's counts and scored questions from
`augur.floor.decide` but none of its verdict, and a test shows that two
rounds the floor rule admits come out of the pooled report as "above 0"
with no word of admission. Read from outside on 2026-11-25: no `ledger`
branch on `origin`, 35 Tournament runs since 2026-11-19 all scheduled
(none dispatched, so the chain has never fired), the latest tick skipping
the shadow job, and the cron alone spaced by a median of 220 minutes
(`scripts/chain_spacing.py`, new). The chain itself is unchanged: it has
not run, so there is nothing yet to fix. The two-tick check on GitHub, the
chain's spacing and the pooled result are under To measure.

**Amended 2026-11-25 (the push time).** The build machine has no GitHub
credentials, so `git push` of the registration commit (`7469604`,
committed 2026-11-25T20:50:14Z) failed here, and GitHub's push time
cannot be read in the session that built M14. The branch is published with
the milestone's pull request, the same day; the command that reads the
push time from GitHub's activity API, and the round's first `open_time`
to compare it with, are under To measure. When it was committed, the
round was not yet listed (`minibench` still named the 2026-11-16 round).

### M15: how much of ForecastBench's dataset half is base-rate arithmetic?

**Question.** On the dataset questions Augur has always dropped (will a
series be higher on each resolution date than on the forecast due date),
how far does a forecast with no model in it get: against always 50%,
against ForecastBench's own Naive and Imputed Forecasters, and against
the no-model and top entries on the same instances?

**Why.** On the leaderboard read on 2026-11-25 the baselines sit at 48.0
to 50.0 on dataset questions, the leaders at 65.5 to 67.7 and a no-model
entry at 59.5; on market questions the whole spread is under 4 points.
The yes shares above (0.16 to 0.68 by source) suggest a base rate alone
may carry much of that distance. It is also the first corpus in this
repository with hundreds of resolved instances a set.

**Design.**

- *Corpus.* The dataset questions of the committed sets posed before the
  form changed (2026-07-05 to 2026-09-27), resolved horizons only. Later
  sets, pair questions and `serpapi` are out of scope and counted.
- *Arms, all with no model call.* (1) Always 50%. (2) The source's
  walk-forward base rate: the share of that source's earlier instances
  that resolved yes, using only outcomes dated before the question's due
  date, and 50% until 20 exist. (3) The series arm, on yfinance only:
  the share of the ticker's own past same-horizon changes that were
  positive, from daily closes dated at or before the freeze instant,
  shrunk toward arm 2 with a weight fixed in the registration. Every
  close is written to the ledger as a dated source first, as M12 does.
- *Other sources.* DBnomics and FRED serve today's revised values, not
  what was known on the due date, so they get arm 2 only unless a keyless
  endpoint with vintages verifies; Wikipedia and ACLED get arm 2 only.
  RESULTS.md states this as coverage.
- *Same-question comparison.* `scripts/extract_forecast_sets.py` gains
  the dataset instances (a small committed extract, not the archive), and
  `augur fbcompare` scores each arm against Naive Forecaster as the
  primary comparator, with Imputed Forecaster, the top two entries, and
  "stat-v1" and "undertow-mix" on the sets that hold them reported
  beside it. A backtest row, never a Brier Index.
- *Intervals.* Paired Brier differences, bootstrap clustered by series
  and, separately, by resolution date; both printed with their cluster
  counts, because one set's 485 instances fall on two dates.

**Hypothesis.** Pooled, arm 2 beats always 50% by at least 0.03 Brier
and Naive Forecaster by at least 0.02, with the series-clustered interval
excluding 0; the date-clustered interval is at least twice as wide and
may include 0. On yfinance the series arm adds less than 0.005 over arm 2
(daily stock direction is close to a coin with a drift). The top two
entries beat arm 2 by at least 0.02. Per-source rows are descriptive.

**Follow-up, registered only if the hypothesis holds or the arm is no
worse than "stat-v1" on the sources it reaches.** The one-third Augur
blend on a fixed sample of these questions.

**M15's registration, committed 2026-11-26 before any M15 code, before
any close is fetched and before any arm is scored.** What had been seen
when it was written: the sets' question lists and resolution dates, which
series repeat across sets (ids only), the leaderboard's published Brier
scores, the evolve stage's yes shares by source on 2026-08-30, and two
probes of the vintage endpoints (below). No arm's Brier score had been
computed. RESULTS.md carries the block byte for byte.

<!-- m15-registration:begin -->
**M15's registration (2026-11-26).** No model is called anywhere in M15.

1. *The corpus.* The question sets `2026-07-05-llm.json` to
   `2026-09-27-llm.json` (seven sets, every two weeks) of
   `forecastingresearch/forecastbench-datasets` and their resolution
   sets, as fetched on 2026-11-26 (SHA-256 recorded). An *instance* is
   (set, source, id, resolution date) for a question whose source is
   `acled`, `dbnomics`, `fred`, `wikipedia` or `yfinance`, whose id is one
   string (a list of ids is a pair question), and whose row in the
   resolution set at that date is resolved to 0 or 1. Pair questions, any
   other dataset source (`serpapi`) and dated rows that are not resolved
   to 0 or 1 are counted by reason and left out. Market questions belong
   to M10 and are not counted here.
2. *The history.* The same rule applied to every 2026 set from
   `2026-01-04` on, the corpus sets included, gives the outcomes the base
   rates read; the sets before `2026-07-05` are never scored. An outcome
   dated by its resolution date D is known to a question frozen at instant
   F only if D + 14 days is on or before F's date. This is stricter than
   "before the due date": ACLED, FRED and DBnomics publish with a lag this
   repository cannot date, and 14 days is a bound, not a proof.
3. *Arm A, always 50%.*
4. *Arm B, the source's walk-forward base rate:* (yes + 1) / (n + 2) over
   the outcomes of the question's source known at F (every horizon), and
   0.5 while n < 20.
5. *Arm C, the series' own walk-forward rate* (added by this
   registration; a reported arm with its own prediction, never a
   replacement for B in P52 to P56): (yes_s + 4·B) / (n_s + 4) over the
   known outcomes of the same (source, id), every horizon; B itself when
   n_s = 0.
6. *Arm D, the series arm, `yfinance` only.* Daily closes from Yahoo
   Finance's chart endpoint (keyless, M12's dating rule: the close of
   trading day D is dated 00:00 UTC of D + 1 and admitted only at or
   before F), written to a backtest ledger as one dated source per
   question and admitted through the leakage gate before anything reads
   them. h = max(1, round(calendar days from the due date to the
   resolution date × the series' observations per day over its last 365
   days)). p_series is the share of the overlapping h-observation changes
   among the admitted closes of the last 730 days before F that are above
   0 (a tie is not "higher"), and D = 0.5·p_series + 0.5·B. With fewer
   than 100 changes, or no admitted close, D is B and the question is
   counted as not reached. Yahoo's history is split-adjusted after the
   fact; a ratio of two closes is not changed by a split.
7. *The other sources get no series arm.* FRED's keyless
   `fredgraph.csv` ignores `vintage_date` (it returned today's revised
   values on 2026-11-26) and ALFRED's API needs a key; DBnomics' API
   serves the latest revision. ACLED needs an account, and Wikipedia's
   rankings are not one series. RESULTS.md states this as coverage.
8. *Comparators*, from ForecastBench's processed forecast sets (the
   archive fetched 2026-11-26, SHA-256 recorded), on the same instances:
   Naive Forecaster (the primary comparator), Imputed Forecaster and
   Always 0.5 on every set; the two leaderboard leaders, Anonymous 24
   "model-4" (2026-08-30) and NeuroFusion "hybrid ensemble 1"
   (2026-09-27); Anonymous 39 "stat-v1 (calibrated market anchor +
   dataset base rates)" (2026-09-27) and Anonymous 23 "undertow-mix
   (statbase x gpt-5.6-sol)" (2026-08-16). Forecasts as published,
   unclipped; an external entry's imputed forecasts are left out of its
   comparison; the baselines' flag is ignored, as in M10.
9. *The statistic.* Brier (p − y)² per instance; every difference is
   Brier(first) − Brier(second), paired by instance, with a 95% bootstrap
   interval (10,000 resamples, seed 20261119) resampling clusters, once
   by series (source, id) and once by resolution date, both printed with
   their cluster counts. "The interval excludes 0" means the
   series-clustered interval. Pooled means every instance of the corpus;
   per-source rows are descriptive.
10. *The predictions.*
    - **P52.** Pooled, B − A is at most −0.03 and its interval is below 0.
    - **P53.** Pooled, B − Naive Forecaster is at most −0.02 and its
      interval is below 0.
    - **P54.** For B − A pooled, the date-clustered interval is at least
      twice as wide as the series-clustered one.
    - **P55.** On `yfinance`, B − D is below +0.005: the series arm adds
      less than 0.005 over the base rate.
    - **P56.** Each leader beats B by at least 0.02 on its own instances:
      entry − B is at most −0.02 for both.
    - **P57.** Pooled, C − B is at most −0.01 and its interval is below 0.
11. *The follow-up* (the one-third Augur blend on a fixed sample of these
    questions, registered in its own milestone) opens if P52 and P53 hold,
    or if B is no worse than "stat-v1" on its instances: the upper end of
    B − stat-v1's interval is below +0.01. M15 records which, and runs no
    blend.
12. *The label.* A backtest row in raw Brier on matched instances, never a
    Brier Index: ForecastBench's index rescales against its baselines and
    imputes missing forecasts, neither of which happens here.
<!-- m15-registration:end -->

**M15's result (2026-11-26, $0, no model call; RESULTS.md, M15).** Pooled
over 4,398 instances: B 0.2200 against always 50% 0.25 and Naive
Forecaster 0.2795; the leaders 0.155 (model-4, 485 instances) and 0.129
(hybrid ensemble 1, 492); stat-v1 0.174. P52 **failed** (B − A
−0.02999 misses "at most −0.03" by 0.00001; it is scored as written),
P53 **held** (−0.059), P54 **failed** (the date-clustered interval is
0.73x the series-clustered width, not twice it), P55 **held** (D − B
+0.003: the series arm adds nothing), P56 **held** (−0.047, −0.103), P57
**failed** (C − B +0.0006). The follow-up does **not** open: P52 failed
and B is worse than stat-v1 by +0.058 [+0.034, +0.082]. The distance to
the leaders is on Wikipedia and, for hybrid ensemble 1 and stat-v1,
largest on DBnomics (about half and 70% of their gains), nearly all daily temperatures, where a walk-forward
rate built over spring points the wrong way in autumn (B 0.401 against
hybrid ensemble 1's 0.148 on the same 98 instances); arm D's lookback
was re-anchored on the freeze instant on review, as registered (D − B
+0.00319 before, +0.00316 after); on yfinance no forecaster, leader or arm, beats 0.25.

### M16: is a newer free model a better reader on the same questions?

**Question.** On identical questions and, live, identical briefs, does
`nvidia/nemotron-3.5-super-vl:free` forecast better than
`nemotron-3-ultra`, and should Spring 2027's default route change?

**Why.** M7 and M13 say the reader is what limits this pipeline, and the
only model-mix arm so far used a smaller model. The public template on
the newer model averages −3.25 and −4.75 a question against −12.19 and
−7.66 for the current one (different coverage, no intervals), which is
suggestive and nothing more.

**Design (rule first, runs later).**

- *The route rule, registered before any call.* The newer route becomes
  the Spring default only if the pooled paired interval (backtest Brier
  difference and live head-to-head, each on its own questions) excludes 0
  in its favour, or if the upper end of its Brier difference is below
  +0.01 and its median latency per call is no higher. Anything else: the
  default stays and the verdict reads "not decidable at this n".
- *Backtest.* Both routes, one draw, no retrieval, on the market
  questions of the ForecastBench sets whose questions froze after the
  newer model's 2026-10-15 listing. The release gate dates a question by
  its `freeze_datetime` (`augur/forecastbench.py`), and the 2026-10-25
  set froze on 2026-10-09 (checked at source on 2026-11-25), so it is
  excluded; the qualifying sets are 2026-11-08 (froze 2026-10-29) and
  2026-11-22 (froze 2026-11-19), and neither had a resolution set on
  2026-11-25. Both routes forecast them now, before any resolution is
  published, so the comparison is prospective; each is scored when its
  resolution set appears and the whole is analysed once, on a date fixed
  in the registration. The release gate holds for both models; no
  question source is added to raise n.
- *Live, reported only.* From the 2026-12-14 round, three draws on the
  newer route from the brief and sources Augur's own draws saw in that
  tick, written as a reference row. It is served after Augur, the
  template, `stat` and `blend`, only from what the day's free calls leave
  (3 more calls on a 22-call question), behind its own repository
  variable, off by default. It is never the floor's candidate.

**Hypothesis.** On the first resolved set (about 25 market questions,
as the 2026-10-25 set had 25 non-Kalshi questions resolved to 0 or 1 a
month after its due date) the
interval on the Brier difference is wider than ±0.05 and includes 0, so
the first verdict is "not decidable"; the point estimate favours the
newer model by 0.00 to 0.03. Live, it covers fewer than half of the
round's scored questions, because it is served last.

**M16's registration, committed 2026-11-26 before any M16 code and before
either route is called on any M16 question.** What had been seen when it
was written: both question sets (`2026-11-08-llm.json`, SHA-256
`9a5a6d89…fc00fb`, and `2026-11-22-llm.json`, `4bb4cc57…7c952`; 146
Metaculus and Polymarket questions each, all frozen on 2026-10-29 and
2026-11-19 respectively, every one with a market close date), and the
fact, found while starting this build, that ForecastBench committed
`2026-11-08_resolution_set.json` at 2026-11-25T17:20:41Z, after the plan
above was written. Its existence and commit time were read; its contents
were not. `2026-11-22_resolution_set.json` did not exist (HTTP 404). No
M16 forecast and no Brier score exists. RESULTS.md carries the block
byte for byte.

<!-- m16-registration:begin -->
**M16's registration (2026-11-26).**

1. *The routes.* The current route, `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free`
   (OpenRouter listing 2026-06-04), and the newer route,
   `openrouter:nvidia/nemotron-3.5-super-vl:free` (listing 2026-10-15),
   each the only route of its chain (no fallback to another model), with
   the default reasoning effort and the forecaster prompt as committed.
2. *The backtest corpus.* The market questions (Metaculus and Polymarket;
   the loader's sources) of ForecastBench's `2026-11-08-llm.json` and
   `2026-11-22-llm.json` as fetched on 2026-11-26 with the SHA-256 above,
   kept by the loader's own rules except that no resolution set is needed
   to forecast: frozen after both routes' listing dates and with a market
   close date. One draw (member 0, seed 0), no retrieval, the clock pinned
   to each question's freeze instant, one ledger per route
   (`data/ledgers/m16-reader-current.sqlite`, `m16-reader-newer.sqlite`),
   run together by `make backtest-reader` so both meet the same hours of
   the host's load. A question either route fails to answer after the
   runner's own retries is left out of the pair and counted.
3. *Prospective, with one exception stated.* Both ledgers are committed
   before `2026-11-22_resolution_set.json` exists. The 2026-11-08 file
   already existed when this was written (above): the models cannot read
   it (no retrieval, both listed before the freeze), so what is lost is
   only the protection against the analyst, which this registration,
   committed before any call, replaces. Its rows are scored with the
   rest, and RESULTS.md says which set is which.
4. *The live arm (reported, never the floor's candidate).* From the
   2026-12-14 MiniBench round, behind the repository variable
   `AUGUR_SHADOW_READER` (off unless `true`): on each question of a shadow
   tick that holds Augur's aggregate and the template's row, three draws
   (members 0 to 2) on the newer route from the forecaster request
   Augur's member 0 saw in that tick, rebuilt from the ledger and refused
   unless it matches the recorded one except for the model, combined as
   Augur combines draws and written as a `reader` reference row after
   Augur, the template, `stat` and `blend`. It is served only while the
   day's calls in the shadow exports plus three stay within
   `AUGUR_SHADOW_DAILY_CALLS`. Its comparator is the same combination of
   Augur's own members 0 to 2 from the same tick, before calibration or
   any blend.
5. *The statistic.* Per binary question, Brier(newer) − Brier(current).
   The backtest difference pools both sets; the live difference pools the
   resolved binary questions of the live arm; *pooled* means both
   together, one row a question. Each is a mean with a 95% paired
   bootstrap interval (10,000 resamples of questions, seed 20261119), the
   minimum detectable effect at 80% power beside it, and n. Live
   head-to-head points (`100·ln(p_newer/p_current)` on the outcome,
   halved for numeric and discrete) are reported for every live question
   type with the same bootstrap; they do not enter the rule. Latency is
   the median `latency_ms` of the successful forecaster calls of each
   route in the two backtest ledgers.
6. *The rule (Spring 2027's default free route).* On the analysis date,
   the newer route becomes the default if the pooled interval lies wholly
   below 0, or if its upper end is below +0.01 and the newer route's
   median latency is no higher than the current route's. Otherwise the
   default stays: "kept" if the interval lies wholly above 0, "not
   decidable at this n" if it contains 0, with the n a 0.01 and a 0.02
   difference would need from the measured spread.
7. *The analysis date.* 2027-01-11, on the resolution files ForecastBench
   has published by that day (fetched then, SHA-256 recorded) and the
   live rows resolved by then. A reading before it is a progress reading
   and cannot switch the route; a reading after it is a late reading.
8. *The predictions.*
    - **P58.** On the 2026-11-08 set's questions resolved in its first
      resolution file, the backtest interval is wider than ±0.05 (half
      width above 0.05) and contains 0.
    - **P59.** On the same questions, Brier(newer) − Brier(current) lies
      between −0.03 and 0.00.
    - **P60.** The newer route's median forecaster latency in the
      backtest is lower than the current route's.
    - **P61.** Live, the `reader` row exists on fewer than half of the
      2026-12-14 round's questions that the floor rule scores.
<!-- m16-registration:end -->

**M16's results (2026-11-26, $0; RESULTS.md, M16; the block above
unedited).** Both routes forecast all 292 instances (146 a set) with one
draw and no retrieval; after one resume pass, applied to both routes,
one instance a route stays unforecast (empty answers: the newer route
ran out of output tokens nine times, the current one three). The
forecasts were committed as `78daba3` before either resolution file was
opened. On the 2026-11-08 file's 15 resolved questions, newer − current
is +0.033 [−0.073, +0.147]: P58 **held** (half width 0.110), P59
**failed** (the point estimate favours the current route), P60 **held**
(median 19.3 s a call against 40.1 s), P61 not yet readable. Progress
reading: not decidable; the registered reading is 2027-01-11. Two
clarifications, found after the first scoring run and changing no rule
and no number on the 2026-11-08 set (its 15 pairs are the same either
way): 47 Metaculus questions are posed in both sets, so a row is a
(set, question) pair, each set is resolved only from its own file, and
item 5's "resamples of questions" resamples a question once with both its
rows; and the resolver now writes a set's own resolution row for a
question an earlier set already resolved the same way, which it used to
skip.

### Considered and not chosen

- *An anytime-valid confidence sequence for the floor, tested on an A/A
  split of Augur's own member draws.* Two draws against two is not the
  registered contest (five draws against another pipeline), and draws
  that share a brief understate the paired spread, so the false-admit
  rate would not transfer. M14 keeps only the labelled synthetic table.
- *Running the newer model on sets posed before its listing, to size the
  contamination the release gate excludes.* The before and after groups
  differ in questions and horizons, the after group is about 25
  questions, and it puts an `unrestricted` ledger in the repository for a
  number that is not causal.
- *The newer model's draws in the 2026-11-30 round.* Three more calls a
  question lower the day's ceiling from 45 questions to 40 in the round
  the floor rule reads.
- *Series arms for DBnomics and FRED from today's values.* Revised
  series cannot be dated at the freeze instant, which is the Sources
  convention; base rate only until vintages verify.
- *Admitting Kalshi questions to the backtest loader to raise M16's n.*
  A loader change made for one comparison's sample size.
- *Arm G through GDELT's full-text API, and anything on a frontier
  model.* The API still refuses this address; paid models stay under To
  measure.

### Changes on review (2026-11-25)

- *M16's corpus.* The 2026-10-25 set was listed as qualifying, but its
  questions froze on 2026-10-09, before the newer model's listing, so the
  release gate refuses that model on all of them. The corpus is now the
  2026-11-08 and 2026-11-22 sets, forecast before their resolutions are
  published; the done-when states what happens if none has resolved by
  the merge.
- *M14.* The registration must be pushed to `origin` before the round
  opens (a commit date alone proves nothing); the synthetic table covers
  cumulative and round-by-round re-reads (a seeded check of the arithmetic
  gave about 12% and 19% after four looks at n = 60, so the hypothesis
  now has a range for each); the pooled report sits beside the per-round
  floor lines, `augur score`, the public nemotron template and the outside
  gaps, with the shadow label, as the 2026-11-25 direction asks.
- *M15.* The follow-up also opens if the arm is no worse than "stat-v1"
  on the sources it reaches, as the direction states.

## Evolution round 3

Written 2026-11-27, after M16. Nothing here is implemented yet; each
milestone commits its numbered predictions and decision rule before its
first run. The floor rule (M11), the pooled Q1 registration (M14) and the
route rule (M16) are not changed by anything below.

### Where the project stands (commands run on 2026-11-27)

| Command | Result |
|---------|--------|
| `make check` | 1494 passed, 2 xfailed, 5 deselected; 2 min 18 s |
| `make eval` | exit 0, every snapshot and RESULTS.md equal to a fresh run; 2 min 59 s |
| `git ls-remote --heads origin` | `main` and `dev/plan` only: still no `ledger` branch, so no shadow tick has ever run on GitHub, three days before the 2026-11-30 round |
| `grep` over `.github/workflows/tournament.yml` | the shadow job runs only when the repository variables `AUGUR_SCHEDULE` and `AUGUR_SHADOW` are set, and the chain only with `AUGUR_CHAIN_MINUTES`; the three are read in three separate places (the poll's mode, the poll's schedule, the chain's condition) |
| ForecastBench question sets 2026-09-13 to 2026-11-22 (GitHub raw, standard library) | DBnomics questions by set: 09-13 50 temperature; 09-27 25 temperature, 25 ECB; 10-11 50 ECB (26 exchange rates, 16 yield-curve points, 8 others); 10-25 25 ECB; 11-08 25 ECB; 11-22 none. **No temperature question is asked after the 2026-09-27 set** |
| The committed dataset extract (`data/forecastbench/dataset/`), counted by due date and horizon | 313 Meteo-France instances of earlier sets resolve between 2026-11-28 and 2027-01-11 and are in no committed file: the 90-day horizons of the 08-30, 09-13 and 09-27 sets (47, 49, 25), the 180-day horizons of 06-07, 06-21 and 07-05 (46, 48, 49) and the 365-day horizon of 01-04 (49), over at most 53 stations |
| DBnomics' v22 API, `meteofrance/TEMPERATURE/celsius.07005.D?observations=1` | 200; 5,442 daily values from 2012-01-01 |
| A scratch script outside the repository: the day-of-year pairs estimator below, earlier years only, on the 799 Meteo-France corpus instances | Brier 0.1740 against 0.25 for a coin and 0.343 for the source base rate; the freeze-value variant 0.2509. By horizon: 7 days 0.258 (n = 307, worse than a coin), 30 days 0.170 (304), 90 days 0.045 (188) |

What sixteen milestones add up to:

- **Still no scored forecast, and the cause is a switch nobody flipped.**
  The shadow schedule was built at M11 and has waited on three repository
  variables since. A shadow tick posts nothing and uses free calls and a
  public repository's free minutes, so there is no reason for it to be
  opt-in. Every live reading already registered (the floor rule, P38 to
  P40, M14's pooled analysis, M16's live arm) needs rows from the
  2026-11-30 and 2026-12-14 rounds.
- **M15 found where the no-model frontier is and stopped.** On DBnomics the
  base rate scores 0.343, worse than a coin, where "stat-v1" scores 0.196
  and "hybrid ensemble 1" 0.148 on the same 98 instances. A page of
  day-of-year arithmetic recovers about half of that on data already
  seen. Seen data cannot confirm it, and the sets named for a hold-out
  (2026-10-11 and 2026-10-25) turn out to hold no temperature question at
  all. The long horizons of earlier sets do: 313 instances whose outcomes
  do not exist yet.
- **Every reading before 2027-01-11 is taken from the questions that
  resolve first.** M16's first 15 resolved questions were 12 yes, because
  "by date" markets resolve early when the event happens. Nobody has
  measured how far such a subset sits from its final value, or whether
  its interval covers it. C4 has 671 resolved instances with the time
  each outcome became public, so the replay costs nothing.

### M17: the shadow round runs without anyone setting a variable

**Question.** Does an unattended, never-posting tick run on GitHub from a
fresh repository state, and how many of a round's questions does the
schedule actually reach?

**Why now.** It is the only like-for-like outside comparison available at
$0, and the season has two rounds left. This is plumbing under existing
registrations: it adds no prediction and changes no rule.

**Design.**

- *One decision, made once.* The poll job computes the run's mode
  (`shadow`, `forecast` or `off`) in a step and exposes it as an output;
  the shadow job, the forecast job and the chain all read that output.
  Today a variable flipped in one place and not another gives both jobs
  or neither. The forecast job keeps its own independent check of
  `AUGUR_SUBMIT`, so two conditions still stand between a default and a
  post.
- *The default.* On scheduled and chained ticks on `main`: shadow mode
  for MiniBench when `METACULUS_TOKEN` and `OPENROUTER_API_KEY` are
  present and `AUGUR_SUBMIT` is not `true`. `AUGUR_SHADOW=false` or
  `AUGUR_SCHEDULE=off` turns it off; `AUGUR_SCHEDULE=all` adds the
  FutureEval project as before. Secrets cannot be read in a job
  condition, so the check is a step: a missing secret logs which one and
  the run exits 0.
- *The chain.* 30 minutes by default in shadow mode, on a public
  repository only. It must not dispatch itself forever when a secret is
  missing or the schedule is off: no chained run follows a poll that
  reported either.
- *Unchanged.* Every refusal of `--submit` in shadow mode (CLI, runner,
  workflow); `AUGUR_SHADOW_READER` stays opt-in (three more calls a
  question lower the day's ceiling from 45 questions to 40).
- *What M14 pooled.* The registration pools the FutureEval shadow
  questions too. The default is MiniBench only, as directed; with the
  default, the pooled report counts the FutureEval questions as zero and
  says so. The registration is not edited.

**Predictions.** None. The measured outputs are counts: ticks, chain
gaps, and per day of the round the questions opened against the
questions holding Augur, template, `stat` and `blend` rows. If the round
is missed anyway, RESULTS.md says so with the cause and the count.

**As built (2026-11-27).** The mode step is `scripts/run_mode.py`
(standard library, unit-tested over every combination of event, branch
and variable values). Three additions beyond the design above, each
needed for the default to hold. The daily standings job now also runs
unless `AUGUR_SCHEDULE=off`, because the floor rule reads its snapshots.
The chain job asks the API whether the repository is public before it
waits, because a `schedule` event's payload may not say. And `augur floor
--by-day` counts the round's questions by opening day against the rows
held (snapshots now record `opens_at`), since no command produced the
per-day coverage this milestone reports. M14's pooled report notes a
FutureEval round that holds no Augur forecast and says why. No
registration block changed.

### M18: is the dataset gap on temperatures just the calendar?

**Question.** On ForecastBench's daily temperature series, how much of the
distance from the base rate to the leaderboard's no-model entry is a
day-of-year frequency computed from the station's own earlier years, and
does it hold on outcomes that do not exist yet?

**Why now.** M15's P52 failed and its follow-up did not open; this is a new
milestone, not that follow-up. The frontier's no-model edge on this source
is published (BLF, appendix G.1: Brier Index 59.1 against 50.0), and the
confirmatory instances start resolving on 2026-11-28: a registration
pushed after a resolution is fetched is not a registration.

**Design (the exact text is M18's first commit).**

- *Arm S.* For a question with freeze day f and resolution day r: over
  each earlier year y, compare the station's mean value within 3 days of
  r shifted to y against its mean within 3 days of f shifted to y; the
  forecast is the Laplace-smoothed share of years in which the first is
  higher. *Arm S′* (BLF's form, reported): the smoothed share of past
  observations within 10 days of r's day-of-year that exceed the freeze
  value. Other sources keep B or C as registered in M15.
- *Why past years are admissible when today's values were not.* Round 2
  refused series arms "from today's values" because a revised value
  cannot be dated at the freeze instant. S compares windows in earlier
  years only (so every value it reads is about a year or more older
  than the freeze), each observation dated a day after its period,
  refused unless that date is at or before the freeze instant, and
  written to the ledger through the leakage gate before use. The
  remaining risk, a later correction to an old station reading, is
  stated, and the committed ledger pins the values used.
- *The control.* Arm K: the sign of the station-pooled climatological
  change between the two days of the year, as a fixed 0.9 or 0.1. A
  seasonal arm that only knows December is colder than September should
  not be credited for it. **S − K is the primary difference on the
  confirmatory set.**
- *Replication, not test.* The 799 corpus instances have been looked at
  (0.174 in the scratch run, reproduced by an independent script in this
  plan's review: 0.1740, S′ 0.2509). The repository's number is recorded beside
  it and labelled a replication of a seen result; no hypothesis is marked
  held or failed on it.
- *Confirmatory set.* The 313 instances listed above (on the questions
  the committed extract already holds; the raw sets list 325, the other
  12 on questions with no resolved date yet, which are counted and kept
  out), extracted with `scripts/extract_dataset_questions.py` at a later
  fetch day, read once on 2027-01-11 (earlier: a progress reading).
  Instances whose resolution is not published by then are counted and
  left out, and the reading states the fraction it covers. About 264 of them cross
  from summer or autumn into winter and are nearly decided by the
  calendar; the 49 one-year instances compare two winter days ten days
  apart and are the only hard stratum. Each stratum is reported alone.
- *Clustering.* Stations share weather, so the interval is clustered by
  (set, horizon): seven clusters. Below eight the question-level interval
  is printed beside it and labelled optimistic, as M14 does.
- *The 2026-10-11 and 2026-10-25 sets.* Named as the hold-out before
  anyone had opened them; they hold ECB series only. They are extracted
  and scored with M15's arms as registered (a hold-out for B against the
  Naive Forecaster on dataset questions that were never scored), and the
  absence of temperature questions is recorded.

**Hypotheses (ranges; the registration fixes the numbers).**

- On the confirmatory set S is at most 0.12 Brier, and S − B is below
  −0.15 with its interval below 0.
- S − K is within ±0.02 on the 90- and 180-day strata: there the calendar
  is the whole forecast.
- On the one-year stratum S is within 0.03 of a coin, and S′, which sees
  how unusual the freeze day was, beats S.
- The gate the direction names: pooled B-with-S (S on Meteo-France, B
  as registered elsewhere) is no worse than "stat-v1" by more than
  +0.01 Brier on the instances where "stat-v1" published a forecast.
  "stat-v1" is in the 2026-09-27 set only, so the gate is read on that
  set's instances that resolve after 2026-11-27 (every source; its 25
  temperature instances, one cluster, reported alone), with n stated;
  the same quantity on the set's seen instances is reported as a
  replication. Only if the gate holds does M15's follow-up (the
  one-third Augur blend on dataset questions) open.

**Not included.** A persistence term for the 7-day horizon, where S loses
to a coin: it would be tuned to a loss already seen, and no unresolved
7-day temperature question exists to test it on. It is reported as an
open problem with the stratum's number.

**M18's registration, committed 2026-11-27 before any M18 code, before any
DBnomics observation is read into the repository and before any resolution
dated after 2026-11-27 exists.** What had been seen when it was written: the
plan above (with its scratch figures on the 799 corpus instances), the
question sets 2026-01-04 to 2026-10-25 (resolution dates and freeze values,
no outcomes), one DBnomics response for station 07005 (its shape, not its
values), and which (source, resolution date) rows ForecastBench's processed
forecast sets of 2026-11-27 hold, without their outcomes. No arm below had
been computed by this repository. One change from the design above, made
here: S compares the resolution window with the **due** date's window, not
the freeze day's, because each question asks whether the value on the
resolution date is higher than on the forecast due date, and the 2026-11-27
direction names the due day. RESULTS.md carries the block byte for byte.

<!-- m18-registration:begin -->
**M18's registration (2026-11-27).** No model is called anywhere in M18.

1. *Instances.* A Meteo-France instance is (set, id, resolution date r) of a
   `dbnomics` question whose id starts `meteofrance_TEMPERATURE_`, with the
   set's due date d, the question's freeze instant F and its freeze value v
   from the question set. Everything else keeps M15's arms as registered.
2. *The series source.* DBnomics' keyless v22 API
   (`api.db.nomics.world/v22/series/meteofrance/TEMPERATURE/<code>?observations=1`),
   fetched once per station on 2026-11-27, before any confirmatory outcome
   exists. The observation for day D is dated 00:00 UTC of D + 1 and is
   refused unless that instant is at or before F; `NA` values are dropped.
   For each question, the admitted observations that items 4 to 6 read are
   written to `data/ledgers/m18-dbnomics.sqlite` as one dated source and
   admitted through the leakage gate with F as the cutoff before any arm
   reads them. The values are DBnomics' current revision: a later correction
   to an old station reading is a stated risk, and the ledger pins the
   values used.
3. *Earlier years.* Day t shifted back k ≥ 1 years is t with its year less
   k (29 February becomes 28 February). W(t, w, k) is the days within w of
   t shifted back k years. A shift k is usable for an instance if every day
   of W(r, 3, k) and W(d, 3, k) is admitted at F and each window holds at
   least 4 of its 7 days.
4. *Arm S.* m_r(k) and m_d(k) are the means of the observations in W(r, 3, k)
   and W(d, 3, k); over the usable shifts, S = (wins + 1) / (n + 2), where n
   is their number and wins the number with m_r(k) > m_d(k). With n = 0, S
   is M15's arm B, and the instance is counted as not reached.
5. *Arm S′ (BLF's form).* Over every admitted observation x in W(r, 10, k)
   for k ≥ 1: S′ = (#{x > v} + 1) / (N + 2). With N = 0 or no freeze value,
   S′ is B (counted).
6. *The control K.* For each (set, r): each station of the set with a usable
   shift has the change c = mean over its usable shifts of m_r(k) − m_d(k);
   the station-pooled change is the mean of c over those stations; K is 0.9
   if it is above 0, 0.1 if below, 0.5 if exactly 0 or no station has a
   usable shift. K is the same for every station of a (set, r): it knows
   the calendar and nothing about the station.
7. *The confirmatory set.* The 313 instances listed in
   `data/forecastbench/m18/confirmatory.json`, committed with this
   registration by `scripts/m18_confirmatory.py`: every Meteo-France
   instance of a 2026 question set with r from 2026-11-28 to 2027-01-11 on
   a question M15's committed extract holds; the 12 on questions it does not
   hold are listed there and left out. Strata by horizon: 90 days (sets
   2026-08-30, 2026-09-13, 2026-09-27; 121 instances), 180 days
   (2026-06-07, 2026-06-21, 2026-07-05; 143), 365 days (2026-01-04; 49).
   Outcomes are ForecastBench's resolution sets, cut by
   `scripts/extract_dataset_questions.py` at a later fetch day into
   `data/forecastbench/m18/later/`; an instance not resolved to 0 or 1 in a
   file published by the reading date is counted as unpublished and left
   out, and each reading states the fraction it covers.
8. *The reading.* Once, on 2027-01-11. Before that date every reading is a
   progress reading and P62 to P65 are marked "not yet readable"; on it,
   each is held or failed on the published instances, or "not yet readable"
   if its stratum has none.
9. *The statistic.* Brier (p − y)²; differences are Brier(first) −
   Brier(second), paired by instance, with a 95% bootstrap interval (10,000
   resamples, seed 20261119). On the confirmatory set the interval
   resamples (set, horizon) clusters, seven in all; with fewer than eight
   the question-level interval is printed beside it, labelled optimistic,
   and with one cluster only the question-level interval exists and is used.
   Elsewhere clusters are series, as in M15. "Below 0" means the upper end
   of the interval is below 0.
10. *The primary difference* is S − K on the confirmatory set, pooled and
    by stratum.
11. *B-with-S* is S on Meteo-France instances and M15's arm B on every
    other instance.
12. *The predictions.*
    - **P62.** On the confirmatory set, Brier(S) ≤ 0.12, and S − B ≤ −0.15
      with its interval below 0.
    - **P63.** On the 90-day stratum and, separately, on the 180-day
      stratum, S − K lies within [−0.02, +0.02].
    - **P64.** On the 365-day stratum, |Brier(S) − 0.25| ≤ 0.03, and
      Brier(S′) < Brier(S).
    - **P65 (the gate).** On the 2026-09-27 set's instances of every
      source with r from 2026-11-28 to 2027-01-11 on which "stat-v1"
      published a forecast that is not imputed, the upper end of the
      series-clustered interval of B-with-S − "stat-v1" is below +0.01. Its
      25 temperature instances (one cluster) are reported alone, and the
      same quantity on the set's instances resolved by 2026-11-26 is
      reported as a replication. Only if P65 holds does M15's follow-up
      (the one-third Augur blend on dataset questions) open.
    - **P66 (the later sets).** On the instances of the 2026-10-11 and
      2026-10-25 sets in M15's form (single series; `acled`, `dbnomics`,
      all ECB series, and `fred`; their `yfinance` questions now compare
      two tickers' returns and `serpapi` is not an M15 source, both counted
      as out of scope) resolved in the files fetched for this milestone,
      B − Naive Forecaster ≤ −0.02 with its series-clustered interval below
      0. Read at the merge: these outcomes exist and nobody in this
      repository has scored them.
13. *The replication.* On M15's 799 Meteo-France corpus instances, which
    have been looked at, S, S′, K, B and always 50% by horizon (7, 30 and
    90 days) beside the published entries on the same instances, labelled
    a replication of a seen result; no prediction is read on them.
14. *The label.* A backtest row in raw Brier on matched instances, never a
    Brier Index. BLF's 59.1 against 50.0 on DBnomics (appendix G.1) is a
    different sample and metric and is quoted, not compared.
<!-- m18-registration:end -->

**M18's result (2026-11-27, $0, no model call; RESULTS.md, M18).** The
observations ledger holds 458 questions' earlier-year windows from 53
stations, 68,153 points dated after their question's freeze refused, 0
violations. *Replication (seen, no verdict):* S 0.1771 on the 799 corpus
instances (the plan's freeze-day scratch gave 0.1740; the registered arm
anchors on the due date), 0.2458 at 7 days (level with a coin, not the
loss the plan expected; S′ loses there, 0.3705), 0.1876 at 30 and 0.0479
at 90; S − K −0.0882; level with "stat-v1" on its 48 temperature instances
(−0.0002), behind "hybrid ensemble 1" (+0.0721) and "model-4" (+0.0961).
B with S takes the pooled corpus from 0.2200 to 0.1904 but trails
"stat-v1" by +0.0307 [+0.0085, +0.0515] on its 492 instances, none of it
on temperatures. *P66 failed:* on the 393 instances of the 2026-10-11 and
2026-10-25 sets, B − Naive +0.0207 [−0.0171, +0.0602] and B − A +0.0416:
M15's base rate does not replicate out of sample. *Confirmatory:* all 313
forecasts pinned before the first outcome; the first re-cut (2026-11-27)
holds 0 of them; P62 to P65 not yet readable; the registered reading is
`make resolve-seasonal` on 2027-01-11. The registration commit
(`e182539`) was not pushed from the build machine (no credentials).


### M19: how wrong is a reading taken from the questions that resolve first?

**Question.** When a comparison is read while only part of a question set
has resolved, how far is the reading from its final value, and does its
own interval cover the final value as often as it claims?

**Why now.** M14 and M16 are both read on 2027-01-11 from partial
resolutions, and every progress reading before then is weaker still. This
is the project's own problem statement (a forecaster's score arrives
late) measured from the other side: what does reading early cost?

**Design.** No model call. On C4's walk-forward instances
(`data/calibration/m8-resolution-times.json` dates 536 of 541 markets),
order each set's questions by when the outcome became public. At 10%,
25%, 50% and 75% resolved, recompute the yes share, Augur's Brier and the
paired difference of Augur against the walk-forward base rate with its
bootstrap interval, and compare each with the same quantity on the full
set. `augur earlyread [--check]`, written to
`data/earlyread/m19-c4.json` and re-run by `make eval`. Markets without a
resolution time are counted and left out.

**Hypotheses (committed before the first run; nothing on C4 has been
computed in this order).**

- At 25% resolved the yes share is at least 1.5 times the set's final
  share, pooled over the eight sets.
- The early paired difference misses the final value by more than its own
  90% half-width in at least 3 of 8 sets at 25% resolved: the interval is
  honest about noise and silent about selection.
- By 75% resolved the miss rate is back to what a 90% interval implies
  (at most 1 of 8).

**What it changes.** No registration. RESULTS.md's progress readings get
one sentence each with the measured early-read gap for their fraction
resolved, and the 2027-01-11 readings state the fraction they were read
at.

**M19's registration, committed 2026-11-28 before any M19 code and before
any C4 quantity has been computed in resolution order.** What had been
seen when it was written: the counts of M8's walk-forward set W by set
(`augur.stateval.rows`: 671 instances in seven sets, 2026-07-19 to
2026-10-11, the earlier two sets having too little history to enter W;
670 dated by `data/calibration/m8-resolution-times.json`, one INFER
instance undated), the number of distinct resolution days per set (15 to
48) and each set's first and last day. Every C4 result already in
RESULTS.md (M8, M12) is on the full set; none is in this order. The draft
above says "eight sets": W has seven, so the counts below are out of
seven. RESULTS.md carries the block between these markers byte for byte.

<!-- m19-registration:begin -->
1. *Instances.* M8's walk-forward set W exactly as M12 builds it
   (`augur.stateval.rows`), each set on its own. An instance whose outcome
   has no public date (`known` is empty) is counted and left out, from the
   early readings and from the final one alike.
2. *The order and the cut.* Each set's dated instances are ordered by the
   day their outcome became public (`known`: the later of ForecastBench's
   resolution date and the market's own resolution time). The reading at
   fraction f ∈ {10%, 25%, 50%, 75%} is taken on the first such day d on
   which at least f of the set's dated instances are known, and it holds
   every instance known on or before d: a reading is what a reader on day
   d would see, so instances resolving the same day are never split. The
   fraction actually reached is reported beside f. The *final* value is
   the same quantity on all of the set's dated instances. Pooled: each
   set cut on its own day, the cuts united.
3. *The quantities.* At each cut and on the full set: the yes share;
   Augur's Brier (the committed raw forecast, clipped to [0.01, 0.99]);
   and the paired difference Brier(Augur) − Brier(base rate), the base
   rate being the source's walk-forward rate M12 fits on outcomes public
   before the instance opened (`BaseRates.rate`, so the cut never changes
   it). The gap is the early value minus the final value.
4. *The interval.* 90% percentile bootstrap of the paired difference,
   resampling markets (a market appears once in a set; pooled, its
   instances move together), 10,000 resamples, seed 20261119. The early
   interval *covers* when the final value lies inside it, ends included.
5. *The control (reported, not judged).* For each set and fraction, 500
   seeded random orders of the set's dated instances, each cut at the
   same count as the real cut, give the coverage a selection-free early
   reading has. Because a bootstrap per order is too slow for `make eval`,
   the control's interval is the normal one (mean ± 1.645 SE); the real
   order's normal-interval coverage is printed beside it so the two
   compare like for like. A random subset's interval covers the final
   value more often than 90% (the subset is part of the whole), so the
   control is the fair yardstick and 90% is the nominal one.
6. *Hypotheses, as the draft has them, counted out of seven sets.*
   - **P67.** At 25% resolved, the pooled yes share is at least 1.5 times
     the pooled final yes share.
   - **P68.** At 25% resolved, the early 90% interval of the paired
     difference fails to cover the set's final value in at least 3 of
     the 7 sets.
   - **P69.** At 75% resolved, it fails to cover in at most 1 of the 7
     sets.
7. *The progress readings.* Each progress reading in RESULTS.md (M16's;
   M14's and M18's once they exist) gets one sentence: the fraction of
   its own questions resolved when it was read, and C4's measured gap at
   the largest registered fraction not above it (10% when it was read
   below 10%, stated as earlier than any measured fraction): the median
   over the seven sets of |gap| in the paired difference, the pooled gap,
   and the pooled yes share against the final one. A reading that does
   not exist yet says so. No other registration block changes.
8. *Snapshot.* `augur earlyread` writes `data/earlyread/m19-c4.json`;
   `augur earlyread --check` re-runs and compares, as `make eval` does;
   `augur report` renders RESULTS.md from it. No model call.
<!-- m19-registration:end -->

**M19's result (2026-11-28, $0, no model call; RESULTS.md, M19).** On
C4's walk-forward set (671 instances, 670 dated, seven sets), the first
10% of each set to resolve is yes-heavy (pooled yes share 0.469 against
0.333) and Augur's Brier there is 0.2766 against 0.2238, but the paired
difference against the walk-forward base rate moves only +0.0124, and
the early 90% interval covered the final value in 27 of 28
set-and-fraction cells, as often as random subsets of the same size.
*P67 failed* (1.059 at 25%, not 1.5; it is 1.409 at 10%), *P68 failed*
(1 of 7 sets missed at 25%, not 3), *P69 held* (0 of 7 at 75%). The one
miss, 2026-09-13, read at 25% and 50% resolved, showed a loss to the base
rate with an interval clear of 0 that the whole set does not have. M16's
progress reading was taken at 10.3% of its set resolved (yes share 0.80);
C4's median gap at 10% is 0.055, half its interval's width. M14 and M18
have no reading yet. No registration block other than M19's own was
added or changed.

### Changes on review (2026-11-27)

- M18's leakage rule matches the direction: an observation is admitted
  if it is dated at or before the freeze instant and S pairs windows from
  earlier years; the draft's "years before the freeze year" would have
  dropped admissible data and no longer matched the scratch result it is
  to replicate.
- M18's gate against "stat-v1" is the direction's quantity, pooled
  B-with-S within +0.01, read where "stat-v1" published forecasts (the
  2026-09-27 set only); the draft's "S alone where stat-v1 published" did
  not say that it rests on one set.
- M18's confirmatory set states its selection: 313 instances on
  questions the extract holds (325 in the raw sets), and instances not
  resolved in a published file by 2027-01-11 are counted and left out.

### Considered and not chosen

- *Scoring forecasts against the freeze price instead of the outcome, to
  judge a change before anything resolves.* The expected Brier under a
  price q is (p − q)² plus a constant, so it measures distance to the
  price: the registered blend, two-thirds price, wins by construction and
  a forecaster that beats the market is penalised. It is also an early
  look at comparisons registered for 2027-01-11. Only its descriptive
  half survives, as M19.
- *A first numeric backtest on templated closing-price questions (25
  tickers, 12 windows).* Tickers on the same windows move together, so
  the effective n is about 12, too few to judge an 80% interval's
  coverage; the series rule reached 7 of a real round's 60 questions; and
  300 free calls would come out of the shadow round's daily allowance.
  Revisit after 2026-12-14 with resolved numeric shadow rows.
- *Re-deriving ForecastBench's difficulty-adjusted Brier so the rows sit
  on the leaderboard's scale.* A two-way fixed-effects fit over every
  entrant, from a 141 MB archive, whose done-when is "matches two
  published figures": broad, and Augur's few sets would make its own
  adjusted figure mostly imputation. The rows stay labelled raw Brier.
- *A structural arm for the ECB series (legacy-currency rates that never
  move forecast at 0.03).* A quirk of one question set with one or two
  earlier freeze values to detect it from; scope M18 does not need.
- *The prompt-stance ablation still under To measure, or any further
  reader experiment.* M7's power curve says 40 questions cannot resolve
  it, and M16's reading is fixed for 2027-01-11.

## Evolution round 4

Written 2026-11-29, after M19. Nothing here is implemented yet; each
milestone commits its numbered predictions and decision rule before its
first run. The floor rule (M11), M12's candidate, M14's pooled
registration, M16's route rule and M18's registration (P62 to P66) are not
changed by anything below.

### Where the project stands (commands run on 2026-11-29)

| Command | Result |
|---------|--------|
| `make check` | 1591 passed, 2 xfailed, 5 deselected; tests 2 min 52 s |
| `make eval` | exit 0, every snapshot and RESULTS.md equal to a fresh run; 3 min 19 s |
| `git ls-remote --heads origin`, `bash scripts/shadow_fetch.sh DIR` | a `ledger` branch exists (one standings commit, 2026-11-28T16:12Z) with no `shadow/` tree: no shadow tick has run on GitHub yet, a day before the round |
| `python3 scripts/chain_spacing.py runs.json --since 2026-11-27T17:46:24Z --target 30` on the public runs list | 56 runs, median gap 30.3 min, largest 58.9, 48 of 55 gaps within 10 minutes of 30; the list holds 100 of 101 runs, so a reader of a whole round must page it |
| ForecastBench question sets 2026-01-04 to 2026-11-22 (GitHub raw, standard library; question sets hold no outcome), dataset questions by source | Every set to 2026-09-27: 50 each of `acled`, `dbnomics`, `fred`, `wikipedia`, `yfinance`. **From 2026-10-11 there is no `wikipedia` question**; a new source `serpapi` takes its place (50, 75, 75, 83 questions: a flight's departure delay against its own 14-day median, a Walmart or an Amazon price against its value on the due date), `yfinance` asks which of two tickers returns more, and the 2026-11-22 set has no `dbnomics` question |
| The same sets, Wikipedia questions by template | Four templates on three pages: a vaccine developed by the date (149 instances resolve 2026-11-29 to 2027-01-11), FIDE rank as high or higher (76), FIDE Elo at least 1% higher (58), still holds a swimming world record (17): 300 instances of the 2026-01-04, 06-07, 06-21, 07-05, 09-13 and 09-27 sets whose outcomes do not exist yet |
| The committed extract (`data/forecastbench/dataset/`, 20 sets) joined to those templates by a scratch script outside the repository | Yes share by template: vaccine 0 of 1,646, Elo 7 of 713 (0.010), swimming 0.982 of 165, rank 0.874, 0.677, 0.590 and 0.546 at 7, 30, 90 and 180 days (748). A walk-forward rate per template scores 0.0435 on the 882 Wikipedia instances of M15's corpus, against 0.158 for the source base rate and 0.0733 for the series' own rate (arm C) |
| The same extract, ACLED questions by template | Two templates in every set to 2026-09-27: "more than ten times" (yes 3 of 1,812) and "more than the 30-day average" (yes 340 of 1,588, 0.214). From 2026-10-11 only the second is asked. On P66's hold-out the ACLED yes share was 0.38, so the template rate would have scored about 0.264 there against B's 0.3146: better, and still worse than a coin |
| The committed extract and M18's hold-out, ECB series | 100 instances over 72 series, yes share 0.25 against the 0.602 the DBnomics source rate had learned from temperatures |

What nineteen milestones add up to:

- **Still no scored forecast, but the schedule now runs itself.** The
  chain holds its 30 minutes. The `shadow` job, its install with the
  `baseline` extra, both ledger pushes and the free route's daily
  allowance have only ever run under `act`. The round that the floor rule,
  P38 to P40 and half of M14's pooled sample depend on opens tomorrow, and
  reading it takes six commands chained by hand, with a paragraph in
  RESULTS.md (M17's "no `ledger` branch, median gap 118.9 min") that is
  now wrong.
- **The no-model arm loses where one rate is carried across different
  questions.** B with S trails "stat-v1" by +0.031 [+0.009, +0.052] on 492
  shared instances: +0.086 on Wikipedia, +0.135 on ECB series, level on
  temperatures. Each loss is a base rate pooled over templates with yes
  shares from 0.00 to 0.97, and P66 failed out of sample when the mix of
  templates changed. BLF's LLM-free baseline uses one rate per Wikipedia
  subtype (arXiv 2604.18576v5, Table 10).
- **The sets named for the prospective test cannot test it.** The
  2026-11-29 direction pins the composite on the 2026-11-08 and 2026-11-22
  sets; they hold no Wikipedia and no temperature question. The outcomes
  that can test a Wikipedia rule are the 300 long-horizon instances above,
  found the way M18 found its 313.

### M20: the 2026-11-30 round, read from outside by one command

**Question.** Does the unattended tick reach a real round's questions, and
where it does not, why?

**Why now.** The round opens about 2026-11-30 and the 2026-11-16 round
opened all 60 questions in three days, about three hours each. This is
operations under existing registrations: it changes no rule.

**Design.**

- `augur shadowread --round SLUG --branch DIR --runs RUNS.json --json
  data/shadow/SLUG.json [--check]`, from public data only (the `ledger`
  branch through `scripts/shadow_fetch.sh`, and the Actions runs list,
  paged): the first two ticks whose `shadow` job wrote an export, with the
  check that the second holds none of the first's questions; the chain
  spacing since M17's merge, all gaps and the gaps that follow a tick that
  forecast at least one question; per UTC day the questions opened against
  the questions holding Augur, template, `stat` and `blend` rows (M17's
  `--by-day` count); for each question without all four rows, its cause
  from the exported `question_outcomes` (cap, deadline, the day's calls, a
  failed step) or "no tick while open"; the leakage scan and the count of
  rows that are not dry runs (expected 0, a check and not a prediction).
- `make shadow-read ROUND=...` fetches both inputs with no token and runs
  it. A generated RESULTS.md block rendered from the snapshot replaces
  M17's stale paragraph; `make eval` re-checks the snapshot against the
  committed copy of the branch export and runs list it was built from.
- If a `shadow` job fails or a day's coverage falls behind what opened:
  the diagnosis from the job's public steps, and the fix as a small pull
  request the same day. The floor rule and every registration stay as they
  are.

**Predictions (committed and pushed before the first tick's export; a
prediction pushed later is reported as "not provably prior", never as
held).**

- P70. The first shadow export appears on the branch within 60 minutes of
  the round's first `opens_at`.
- P71. The median gap after a tick that forecast at least one question is
  between 30 and 50 minutes (idle it is 30.3; a four-question tick took
  about 16 minutes under `act`).
- P72. Between 60% and 90% of the round's questions hold all four rows,
  and at least 20 do (the floor rule's minimum n).

**Not included.** A reading of the head-to-head before the round resolves,
and any new rule for the live round. After resolution: `augur floor
--round ROUND --ledger L --candidate blend` beside the round's public
nemotron template score, under To measure until then.

**M20's registration, committed 2026-11-29 before any M20 code and before
the round's first question opened.** What had been seen when it was
written: the public runs list (125 Tournament runs, the last at
2026-11-29T15:31Z; the chain idle at a 30.3-minute median since M17's
merge) and the `ledger` branch, whose `shadow/` tree holds one export, tick
`20261129T052608Z-46229091614-1`, a chained run whose `shadow` job listed 0
MiniBench questions and forecast none. No question of the 2026-11-30 round
had opened, and no standings snapshot of it existed. The build machine has
no GitHub credentials, so this commit reaches origin only with the pull
request: each prediction counts as prior only if that push precedes the
first tick holding a round question, and is otherwise reported as "not
provably prior", never as held. RESULTS.md carries the block between these
markers byte for byte.

<!-- m20-registration:begin -->
1. *The round.* The MiniBench round that starts 2026-11-30 (slug
   `minibench` while it is current, `minibench-2026-11-30` after). Its
   questions are those of the latest standings snapshot of that round on
   the `ledger` branch (`standings/`), each opened at its `opens_at`.
2. *A tick.* An export `shadow/<day>/<STAMP>-<RUN>-<ATTEMPT>.jsonl` on the
   `ledger` branch: STAMP is its start, RUN the Actions run that wrote it.
   A tick *forecast* a question if its ledger holds Augur's aggregate for
   it (a run that is not `unrestricted`). A question *holds all four* if
   the exports together hold Augur's aggregate and a `template`, a `stat`
   and a `blend` row for its post.
3. *The inputs.* Only public data, read with no token: the `ledger`
   branch (`scripts/shadow_fetch.sh` and its `standings/` tree) and the
   Tournament workflow's paged runs list. A reading is as of the later of
   the snapshot's `fetched_at` and the newest run's start.
4. **P70.** Augur's first aggregate on a round question is recorded
   (its `recorded_at`, which the job pushes within seconds) within 60
   minutes of the round's earliest `opens_at`. Readable once such a
   forecast exists, or once the reading is more than 60 minutes past the
   earliest `opens_at` (failed if none exists by then).
5. **P71.** Over runs on `main` started since M17's merge
   (2026-11-27T17:46:24Z) by `schedule` or `workflow_dispatch`, the median
   gap from the start of a run whose tick forecast at least one question to
   the next such run's start is at least 30 and at most 50 minutes.
6. **P72.** Of the round's questions, at least 60% and at most 90% hold all
   four rows, and at least 20 do.
7. *When P71 and P72 are read.* Once every round question's `closes_at`
   is before the reading and the snapshot was fetched after the last of
   them; earlier readings print the running values marked "not yet
   readable". P71 with fewer than five such gaps is "not readable".
8. *Checks, not predictions.* The first two ticks whose `shadow` job wrote
   an export, and whether the second holds any question the first
   forecast; the leakage scan of the rebuilt shadow ledger (expected 0
   violations); the rows that are not dry runs (runs whose mode is not
   `dry_run`, submissions whose status is not `dry_run`; expected 0); for
   each round question without all four, its cause from the exported
   `question_outcomes` (the latest row's status and reason), else "no tick
   while open". None of these changes the floor rule, M12's, M14's or
   M16's registration.
<!-- m20-registration:end -->

**M20's result so far (2026-11-29, $0, no model call; RESULTS.md, M20).**
On the day of the merge the round has not opened: no standings snapshot of
it is on the branch, and the one shadow export (run 46229091614, a chained
dispatch at 05:25Z) forecast nothing. Its `shadow` job is the first on
GitHub, and every step of it succeeded, including the install with the
`baseline` extra and both pushes. Since M17's merge the chain has made 80
runs with a median gap of 30.3 minutes (70 of 79 gaps within 10 minutes of
30); `scripts/chain_spacing.py` on the same file agrees. The leakage scan
of the rebuilt shadow ledger is clean and no row is anything but a dry run.
P70 to P72 are not yet readable. No `shadow` job has failed and no day has
fallen behind, so no fix was needed. The registration (`9bd2831`) could
not be pushed from the build machine; it counts as prior only if the pull
request's push precedes the first tick holding a round question (To
measure). The later days, the floor reading on the blend and the round's
nemotron template score are under To measure, each re-read by `make
shadow-read`.

### M21: one rate per question template, pinned on outcomes that do not exist yet

**Question.** How much of the no-model arm's distance to "stat-v1", and of
P66's failure, comes from pooling different question templates under one
base rate, and does a per-template rate hold on outcomes nobody has seen?

**Why now.** The first of the 300 Wikipedia outcomes resolves on
2026-11-29, and a later `serpapi` question set lists flight delays for
days after an earlier set's freeze (for some instances the resolution
day's own value), so a pin computed after the next question set is fetched
is weaker than one computed before.

**Design (the exact text, with the template patterns, is M21's first
commit).**

- *Arm T.* A template key per question, from the raw question text by a
  fixed list of patterns (Wikipedia: vaccine, FIDE Elo, FIDE rank,
  swimming record; ACLED: ten times, 30-day average; DBnomics: the
  provider; `yfinance`: one ticker, two tickers; `serpapi`: the id's
  family; anything unmatched: its source). T is the Laplace-smoothed
  walk-forward yes share of the template, under M15's rule for which
  outcomes are known at a freeze instant, once the template has 20; below
  that the series' own rate (C), then the source rate (B), as the
  direction states. T0, reported beside it: the same, but 0.5 instead of
  B for a template with no history.
- *The composite X.* S on Meteo-France temperatures (M18, unchanged), T
  wherever a template has its 20 outcomes, B otherwise. T and X are new
  arms on a new corpus: B, C, P65 and P66 are printed as registered.
- *What the pin may read.* Only files committed before 2026-11-29 (the
  dataset extract, fetched 2026-11-26, and M18's hold-out, 2026-11-27) and
  question sets. No resolution file is fetched before the manifest is
  committed. A template with no outcome in those files (the two-ticker
  form and the three `serpapi` families, never extracted) is forecast
  0.5 and counted.
- *The prospective sets, by resolution date.* (a) The 300 Wikipedia
  instances resolving 2026-11-29 to 2027-01-11; the 50 of the 2026-01-04
  set have no earlier set in the corpus, get 0.5 and are counted alone.
  (b) Every ACLED and ECB instance resolving 2026-11-30 to 2027-01-11, of
  earlier sets and of 2026-11-08 and 2026-11-22. (c) Every other dataset
  instance of the 2026-11-08 and 2026-11-22 sets resolving in that window,
  where X is B or 0.5: reported, with no prediction. The 2026-11-08 set's
  7-day instances are already published upstream and are left out. M18's
  313 are unchanged.
- *The manifest.* Every pinned forecast with its template, the history
  count it used and a SHA-256 over the file, committed before any
  resolution dated after 2026-11-28 is fetched; `make resolve-composite`
  on 2027-01-11 re-cuts the outcomes and refuses a manifest whose hash
  changed. Earlier it gives a progress reading with the fraction resolved
  (M19's caution printed with it). The reading sets X, T, B and C beside
  the Naive Forecaster, the Imputed Forecaster and every named entry that
  published forecasts on the same pinned instances (from the processed
  forecast sets, which hold no outcome the pin reads), with the n each
  covers.
- *The corpus.* T against B and C, and X against "stat-v1", "hybrid
  ensemble 1" and "model-4" on the same instances, in `augur fbcompare`
  and `make eval`, labelled a replication of seen data: the numbers in the
  table above were computed before this registration and carry no
  prediction, nor do the vaccine, Elo and swimming strata, which a reader
  of the template can call.

**Hypotheses (ranges; the registration fixes the numbers).**

- On the Wikipedia instances T reaches (about 250), T is at most 0.10
  Brier and T − B is below −0.04 with its interval below 0; T − C is the
  primary difference and is at or below 0.
- An expected failure: on the FIDE rank stratum T is no better than a
  coin (at least 0.25). The rate it has learned is dominated by 7- and
  30-day outcomes (0.87, 0.68) and the prospective instances are 90, 180
  and 365 days out (0.59, 0.55 in the corpus). With 76 instances only a
  difference of about 0.06 is detectable, which is stated with the result.
- On the ACLED instances T − B is below −0.02 with its interval below 0,
  and on the 30-day-average template T is still within 0.03 of a coin.
- The gate the direction names: X − "stat-v1" on every pinned
  prospective instance "stat-v1" published a forecast for, upper end of
  the series-clustered interval below +0.01. Of the committed forecast
  sets it published only the 2026-09-27 set, so the gate's floor is P65's
  248 instances already pinned in `data/forecastbench/m18/gate.json`;
  instances of the 2026-11-08 and 2026-11-22 sets join it only if its
  processed forecasts for them are published by 2027-01-11, and the
  registration states that this widening is fixed in advance, not chosen
  after the reading. P65 alone still decides
  M15's follow-up as M15 registered it (Augur with B). This gate decides
  only a blend of Augur with X, a different candidate, and it is read
  once, on 2027-01-11. Predicted: it fails narrowly (point between 0 and
  +0.02), because T has no ECB history at that set's freeze.

**Not included.** A horizon-specific rate for FIDE rank (no 180-day
outcome is known at the freezes that need one, so it would fall back to
T); a forecast for flight delays from the 14 delays each question lists
(the largest gain a calibrated one could show over 0.5 on these sets is
about 0.004, one standard error over 55 flights); any history for
`serpapi` or the two-ticker form (it needs resolution files re-cut, which
the pin must not read).

**M21's registration, committed 2026-11-30 before any M21 code, before any
arm below is computed on a prospective instance, before any resolution
dated after 2026-11-28 is fetched and before any question set later than
2026-11-22 is fetched.** What had been seen when it was written: the plan
above (its scratch figures on M15's corpus: the template yes shares, T at
0.0435 against B at 0.158 on the 882 Wikipedia instances, the hold-out's
ACLED yes share of 0.38), M18's results, and the 24 question sets from
2026-01-04 to 2026-11-22, fetched again today from GitHub raw (each of the
22 the extract or M18's hold-out read is byte-identical to its committed
SHA-256; 2026-11-08 and 2026-11-22 match M16's). Question sets hold no
outcome. From them alone: the patterns below match every dataset question
of those sets, and the prospective instances number 300 (a), 556 (b), 369
(c) and 124 more of P65's 248 (d), 1,349 in all. No resolution file has
been fetched since M18's of 2026-11-27, and the build machine has no
GitHub credentials, so this commit reaches origin only with the pull
request; GitHub's push time is recorded under To measure. RESULTS.md
carries the block between these markers byte for byte.

<!-- m21-registration:begin -->
**M21's registration (2026-11-30).** No model is called anywhere in M21.

1. *The template key.* Each dataset question's key comes from the first
   line of its question text in the question set, by the first rule that
   matches, in this order:
   - `wikipedia`: contains "will a vaccine have been developed for" →
     `wikipedia:vaccine`; "Elo rating" → `wikipedia:fide-elo`; "FIDE
     ranking" → `wikipedia:fide-rank`; "still hold the world record" →
     `wikipedia:swimming-record`;
   - `acled`: "more than ten times as many" → `acled:ten-times`;
     "30-day average" → `acled:30-day-average`;
   - `dbnomics`: `dbnomics:` and the id up to its first `_` (the provider:
     `dbnomics:meteofrance`, `dbnomics:ECB`);
   - `yfinance`: "rate of return than" → `yfinance:two-tickers`, else
     `yfinance:one-ticker`;
   - `serpapi`: `serpapi:` and the id up to its first `__` (the family);
   - anything else, or a question no rule matches: its source (`fred`).
   `scripts/extract_dataset_questions.py` writes the key into every cut it
   makes from now on, and `--templates` writes the keys of every dataset
   question of the question sets alone (no resolution file) to
   `data/forecastbench/m21/templates.json`, with each set's SHA-256.
2. *Known outcomes.* M15's rule (`m15-registration`, item 2): an outcome
   dated D is known at freeze instant F only if D + 14 days is on or
   before F's day. The pin reads outcomes only from the files committed
   before 2026-11-29: M15's extract (`data/forecastbench/dataset`, fetched
   2026-11-26) and M18's hold-out (`data/forecastbench/m18/holdout`,
   fetched 2026-11-27), plus M18's observations ledger for S. A later
   re-cut is read only for the outcomes being scored, never for a forecast.
3. *Arm T.* With (yes, n) the template's known outcomes at F: T = (yes + 1)
   / (n + 2) if n ≥ 20; otherwise M15's arm C (the series' own rate shrunk
   toward B, `m15-registration`, item 5), which is B when the series has
   no known outcome. *T0*, reported beside it: T, except 0.5 where the
   template has no known outcome at F.
4. *A template with no outcome.* A template with no outcome anywhere in
   item 2's files (`yfinance:two-tickers` and the three `serpapi`
   families) is forecast 0.5 by T, T0 and X, and counted. B and C keep
   M15's definitions everywhere (on those templates B is still the
   source's rate).
5. *The composite X.* M18's arm S on Meteo-France temperatures (unchanged,
   from M18's observations ledger); T where the template has n ≥ 20 at F;
   0.5 under item 4; B otherwise. B, C, P65 and P66 are M15's and M18's,
   printed as they registered them.
6. *The prospective instances*, (set, source, id, resolution date r) from
   the question sets, each with its freeze instant, template and group:
   (a) every `wikipedia` instance with r from 2026-11-29 to 2027-01-11 (300;
   the 50 of the 2026-01-04 set have no earlier set, every arm is 0.5
   there, and they are counted alone); (b) every `acled:*` and
   `dbnomics:ECB` instance with r from 2026-11-30 to 2027-01-11, of every
   set (556); (c) every other dataset instance of the 2026-11-08 and
   2026-11-22 sets with r in that window (369: `fred`, the two-ticker
   form, `serpapi`; the 2026-11-08 set's 7-day instances, already
   published, fall outside it); (d) the rest of P65's 248
   (`data/forecastbench/m18/gate.json`: the 2026-09-27 set's `fred`,
   one-ticker and Meteo-France instances, 124). M18's 313 are unchanged.
7. *The manifest.* `data/forecastbench/m21/manifest.json`: every
   prospective instance with T, T0, X, B and C, the template, the
   template's and the series' known-outcome counts and which rule X used.
   Its SHA-256 is written into `augur/fbtemplate.py` in the commit that
   adds it; every reading recomputes the file's hash and refuses a
   mismatch, and recomputes every forecast from item 2's files and refuses
   any difference.
8. *Outcomes and the reading.* `make resolve-composite` re-fetches the
   manifest's question and resolution sets and the processed forecast
   sets, re-cuts them into `data/forecastbench/m21/later` and
   `later-forecasts` (every dataset form kept), and re-scores. The reading
   is once, on 2027-01-11; earlier readings are progress readings with the
   fraction resolved and M19's caution, and every prediction is "not yet
   readable" in them; an instance not resolved to 0 or 1 by the reading is
   counted as unpublished and left out. The reading sets X, T, T0, B and C
   beside the Naive Forecaster, the Imputed Forecaster and every named
   entry that published a forecast that is not imputed on the same pinned
   instances, with the n each covers.
9. *The statistic.* Brier (p − y)²; differences Brier(first) −
   Brier(second), paired by instance, 95% bootstrap interval (10,000
   resamples, seed 20261119) over series (source and id); with fewer than
   eight series the question-level interval is printed beside it. "Below
   0" means the upper end is below 0.
10. *The predictions.*
    - **P73.** On the instances of (a) where T has n ≥ 20 (250), Brier(T)
      ≤ 0.10, and T − B ≤ −0.04 with its interval below 0. T − C is the
      primary difference: its point estimate is at most 0.
    - **P74 (an expected failure of T).** On the `wikipedia:fide-rank`
      instances of (a) where T has n ≥ 20 (66), Brier(T) ≥ 0.25. A
      difference of about 0.06 is the smallest this n detects.
    - **P75.** On the `acled:*` instances of (b) (506), T − B ≤ −0.02 with
      its interval below 0; and on the `acled:30-day-average` ones,
      |Brier(T) − 0.25| ≤ 0.03.
    - **P76 (the gate, predicted to fail narrowly).** The gate is X −
      "stat-v1" on every pinned instance on which "stat-v1" published a
      forecast that is not imputed: at least P65's 248, and instances of
      the 2026-11-08 and 2026-11-22 sets (or any other manifest set) only
      if its processed forecasts for them are published by 2027-01-11, a
      widening fixed here, not chosen after the reading. The gate opens
      if the upper end of its interval is below +0.01. Predicted: it does
      not open, with the point estimate from 0 to +0.02.
11. *What the gate decides.* Only whether a blend of Augur with X (a
    different candidate from M15's) may be registered next. P65 alone
    still decides M15's follow-up (Augur with B), as M15 registered it.
12. *Reported, with no prediction.* (c) and (d) by template; the vaccine,
    Elo and swimming strata (a reader of the template can call them);
    T0 beside T; the 50 instances of the 2026-01-04 set; (b)'s ECB
    instances.
13. *The corpus.* On M15's seven corpus sets (4,398 instances) and M18's
    hold-out (393): T against B and C by template, X against "stat-v1",
    "hybrid ensemble 1", "model-4" and the Naive Forecaster on the same
    instances, series-clustered, labelled a replication of seen data with
    no verdict.
14. *The label.* A backtest row in raw Brier on matched instances, never a
    Brier Index.
<!-- m21-registration:end -->

**A counting slip in the registration, noted 2026-11-30 after the pin and
before any outcome of it exists.** P75's parenthesis says 506 ACLED
instances; (b) holds 456 ACLED instances and 100 ECB ones (25 of the
2026-09-27 set, 50 of 2026-10-11, 25 of 2026-11-08), not 50. The rule
names the instances ("the `acled:*` instances of (b)"), so the count does
not change which ones P75 reads. The block above is left as committed.

**M21's result (2026-11-30, $0, no model call; RESULTS.md, M21).** The
template keys come from the 24 question sets alone, each of the 22 the
extract or the hold-out read byte-identical to its committed SHA-256. The
pin (`cb2f356`) holds 1,349 forecasts computed from the files committed
before 2026-11-29. X's rule: T on 886, B on 175, S on 25, 0.5 on 263 (the
`serpapi` families and the two-ticker form). The manifest's SHA-256
(`8e8252fe…`) is in `augur/fbtemplate.py`, and `make eval` recomputes
every forecast. *Replication (seen, no verdict):* on M15's 4,398 corpus
instances X scores 0.1643 (B with S 0.1904, B 0.2200), and T scores
0.0435 on Wikipedia (B 0.158, C 0.0733). X trails "stat-v1" by +0.0091
[−0.0029, +0.0209] on its 492 instances (M18's composite trailed by
+0.031): level on Wikipedia (−0.0094), behind on ACLED (+0.0198) and
DBnomics (+0.0686), ahead on FRED (−0.0334). It still trails "hybrid
ensemble 1" by +0.054 and "model-4" by +0.043. On M18's hold-out T beats B
by −0.0194 [−0.0287, −0.0107], but X is level with the Naive Forecaster
(+0.0014). On its 50 ECB instances, whose template had no known outcome,
0.5 (T0) beats T's registered fallback to B by 0.112: a new template
inherits a rate learned on other templates, which is worse than no rate.
X keeps the fallback as registered. *Prospective:* 0 of the 1,349
resolved; P73 to P76 and the gate are not yet readable; the registered
reading is `make resolve-composite` on 2027-01-11. The registration
(`7a6971c`) and the pin could not be pushed from the build machine (no
credentials).

### Considered and not planned

- *Scoring a `serpapi` prior on "pseudo-outcomes"* (delays a later
  question set lists): for 22 instances those are the real resolution
  values, the listed median is not the question's threshold, and its
  registered thresholds could not fail at this n.
- *The free model on the `serpapi` questions*: about 160 calls from the
  allowance the shadow round needs in the same two weeks, and a
  detectable difference of about 0.03.
- *Q6 at a resolving n, the stance ablation, calibration with research*:
  2,400, 160 and 4,000 free calls, the same conflict with the round.
- *Pinning the whole 2026-11-08 set*: its 7-day outcomes are published.
- *An ECB series arm from the series' own values*: tuned to a loss already
  seen; the template rate is the single registered line.
- *An early-read rule for the live round*: a new registration on a round
  that opens tomorrow; M19's caution is printed with every progress
  reading instead.
- *The five series-rule forecasts of the 2026-11-16 round*: n = 5.

### Review of this round (2026-11-29)

Re-run before merging: `make check` (1591 passed) and `make eval` (exit
0); the chain spacing on the public runs list (57 runs, median 30.3 min,
49 of 56 gaps within 10 minutes of 30); `scripts/shadow_fetch.sh` (no
`shadow/` tree yet); the dataset sources of all 24 question sets from 2026-01-04
to 2026-11-22 (no `wikipedia` from 2026-10-11, `serpapi` 50, 75, 75, 83,
no `dbnomics` in 2026-11-22, only ECB series in the later `dbnomics`
questions); the 300 prospective Wikipedia instances (149, 76, 58, 17 by
template); the template yes shares; T at 0.0435 against B at 0.158 on
M15's 882 Wikipedia instances; and the hold-out's ACLED yes share (0.38).
Each matched except the Elo yes share, which is 7 of 713 (0.010), not
0.013, corrected above. Two changes to M21: the gate reads every pinned
instance "stat-v1" published on, not only P65's 248, with the widening
fixed in advance; and the reading includes the Naive and Imputed
Forecasters and every named entry on the same pinned instances, as the
direction asks. Nothing was cut.

## Evolution round 5

Written 2026-11-30, after M21. Nothing here is implemented yet; each
milestone commits its numbered predictions and decision rule before its
first run. The floor rule (M11), M12's candidate, and the registrations of
M14, M16, M18, M20 and M21 are not changed by anything below.

Two conditions bind every milestone of this round:

- *The contestants are frozen.* Until the forecasts of the MiniBench round
  that starts about 2026-12-14 are recorded, nothing changes Augur's
  aggregate, the `stat` row or the `blend` row: M14 pools both rounds as
  one pipeline. A new arm may be written as a reference row, served after
  the others, or measured offline.
- *The backlog's gate.* The ports from other bots (the numeric anchor
  first, then the resolution-source fetcher, wider market snapshots,
  gap-fill research, time budgets, a briefing per forecaster) do not
  start before the shadow forecasts of the round that follows
  `minibench-2026-11-16` are all recorded: every question of that round
  closed, as `make shadow-read` shows. That round had not opened when this
  was written (below). M22 and M23 are not ports and run no step inside a
  tick's forecasting, so they are built first. If M24 is reached before
  the condition is met, the build stops there and says so; the condition
  is not reinterpreted by the builder.

### Where the project stands (commands run on 2026-11-30)

| Command | Result |
|---------|--------|
| `make check` | 1640 passed, 2 xfailed, 5 deselected; tests 1 min 12 s |
| `make eval` | exit 0, every snapshot and RESULTS.md equal to a fresh run; 2 min 10 s |
| The posts API for `minibench` and project 33121, with the token, 11:00 UTC | The `minibench` slug still names project 33169 (the 2026-11-16 round): 60 questions, 0 open, the newest opened 2026-11-18. **The round expected today has not opened**; the three before it opened their first question by 00:45 UTC of their start day. Fall FutureEval opened 2 questions today (1 open), 2 to 6 a day over the last 18 days, and 37 of its 100 most recent are numeric or discrete |
| `git ls-remote --heads origin`, `bash scripts/shadow_fetch.sh DIR --with-standings` | The `ledger` branch holds one shadow export (2026-11-29, 0 questions) and standings snapshots of the three MiniBench rounds to 2026-11-29; none of FutureEval, which the default schedule does not read. After 21 milestones the number of live questions holding an Augur forecast and a template forecast is 0 |
| The committed snapshots in `data/standings/` | 97 of the three rounds' 180 questions are numeric or discrete (31, 35, 31). The committed FutureEval snapshot (2026-11-25, before M17 added `opens_at`) has an opening time on 0 of 182 questions, so `augur floor --round fall-futureeval-2026 --by-day` puts every question under "unknown", and `augur shadowread` prints MiniBench's P70 to P72 for it |
| `scripts/poll.py` and `tests/test_poll.py`, read | Under `AUGUR_SCHEDULE=all` the poll already lists MiniBench first and polls FutureEval only when MiniBench has nothing to do and one more run of four fits the day's free calls. The gate is on FutureEval alone: nothing reserves calls for MiniBench questions that open later in the same UTC day, and no test runs a whole tick with both projects open |
| The series rule's title matcher on the 97 titles (scratch script, not committed) | It reaches 10 (3, 0, 7). By hand, the 97 resolve on: a Yahoo close 13, a US macro print 5, a non-US macro print 11, another keyless API 7, a counter published on a web page 40, a one-off with no series (an earnings figure, a vote, a match) 21 |
| The posts API on 8 closed MiniBench posts, with the token | `description`, `resolution_criteria` and `resolution` are all empty for a bot token once a question has closed; the range and scaling are visible. So reach on past rounds can be decided from titles only, and outcomes must be read from the source the title names |
| `fredgraph.csv?id=...&vintage_date=...` and `alfredgraph.csv` on ALFRED, keyless | FRED's graph CSV ignores the vintage and serves today's revision; ALFRED's returns the series as it stood on the vintage date. Only the second can pass the leakage gate |
| M16's snapshot (`data/reader/m16-readers.json`) | Its progress reading used 15 resolved questions and left out 275 instances "not resolved to 0 or 1", most of them still open markets with a price |
| `MarketsSearcher.exact_quote` on three C4 market ids at freeze + 14 days (one Manifold, two Polymarket), keyless | Each returned a dated price: a market's price two weeks after the freeze can still be read for a set that froze months ago |

What twenty-one milestones add up to:

- **The comparison the project exists for still has n = 0, and the round
  it waits for is late.** The chain holds its spacing and the one tick
  that ran on GitHub was clean, but MiniBench has opened nothing since
  2026-11-18. FutureEval opens about three questions a day in the same
  three-hour windows, M14's registration already pools it, and the
  default schedule never polls it.
- **Every reading is dated 2027-01-11, and each waits for outcomes.** M16
  could say nothing at n = 15 (detectable difference about 0.16) while
  275 instances it had forecast sat unresolved with a market price beside
  them. Whether a price two weeks on can stand in for the outcome on a
  comparison between two forecasters is a question the project's own
  resolved corpus can answer, and it is the project's problem statement.
- **More than half of a round is numeric or discrete, and the project has
  never scored a numeric forecast.** The no-model rule reaches 10 of 97.
  40 of the 97 ask for the next value of a counter on a web page and 21
  have no series at all, so a rule that reads quoted and vintaged series
  has a ceiling near 25.

### M22: Fall FutureEval in the shadow, read per day

**Question.** With the schedule set to `all`, does a tick reach
FutureEval's questions without costing MiniBench one?

**Why now.** It is the only live sample opening today, and it needs no
registration changed: M14's item 1 names the project and item 2 says the
schedule alone decides which questions are forecast.

**Design.**

- A fake-server test of a whole tick (the poll, then `augur forecast
  --shadow-ledger`) with open questions in both projects: every MiniBench
  question is served before any FutureEval one, the tick's calls stay
  inside `AUGUR_SHADOW_DAILY_CALLS`, nothing is posted, and a second tick
  skips what the first holds. The poll's order is not changed.
- `augur shadowread --round fall-futureeval-2026` and `augur floor
  --by-day` for a round that is not MiniBench: no P70 to P72 (they are
  registered for one MiniBench round), the per-day table restricted to
  questions that opened at or after the first tick that polled FutureEval
  (the questions before it counted on one line, not listed as misses),
  the cause of each question without all four rows, and the round's
  public template score on the free model from the snapshot. No floor
  verdict is read on FutureEval.
- A fresh FutureEval snapshot with `opens_at` (the Standings workflow
  writes one under `all`; `make shadow-read` keeps what it read).
- The day's calls by project in the reading, so a MiniBench question
  missed for the day's budget on a day FutureEval was forecast is
  visible. If one appears, the remedy is the maintainer lowering
  `AUGUR_SHADOW_DAILY_CALLS`'s FutureEval share, not a change to the
  order.

**Predictions (committed before the first FutureEval export exists).**

- At least 70% of the FutureEval questions that open after the switch
  hold all four rows, read after seven days.
- On no day FutureEval was forecast does a MiniBench question's cause read
  as the day's calls.
- FutureEval ticks use under 150 of the day's 1,000 free calls.

**Depends on.** The maintainer setting the repository variable
`AUGUR_SCHEDULE=all`. Until then the test and the reading are built, the
committed reading is the idle one, and the live reading is under To
measure with its command.

**M22's registration, committed 2026-11-30 before any M22 code and before
the first FutureEval export exists.** What had been seen when it was
written (17:40Z): the `ledger` branch holds one shadow export, tick
`20261129T052608Z-46229091614-1`, a MiniBench dry run that forecast
nothing; no export holds a FutureEval run and the `standings/` tree holds
no FutureEval snapshot, so `AUGUR_SCHEDULE=all` had not taken effect. The
committed FutureEval snapshot (`data/standings/fall-futureeval-2026.json`,
fetched 2026-11-25) has `opens_at` on none of its 182 questions. The build
machine has no GitHub credentials, so this commit reaches origin only with
the pull request: each prediction counts as prior only if that push
precedes the first export holding a FutureEval run, and is otherwise
reported as "not provably prior", never as held. RESULTS.md carries the
block between these markers byte for byte.

<!-- m22-registration:begin -->
1. *The round.* The Fall 2026 FutureEval project (id 33121, slug
   `fall-futureeval-2026`). Its questions are those of the latest standings
   snapshot of that project on the `ledger` branch (`standings/`), each
   opened at its `opens_at`. A *FutureEval run* is a `runs` row whose
   tournament is `33121` or `fall-futureeval-2026`, with or without M16's
   `+reader` suffix; a *MiniBench run* is one whose tournament is
   `minibench` or starts with `minibench-`.
2. *Ticks, rows, inputs.* As items 2 and 3 of `m20-registration`: an
   export on the `ledger` branch is a tick, a question holds all four when
   the exports hold Augur's aggregate and a `template`, a `stat` and a
   `blend` row for its post, the inputs are public and read with no token,
   and a reading is as of the later of the snapshot's `fetched_at` and the
   newest run's start.
3. *The switch.* The stamp of the first export on the branch that holds a
   FutureEval run (the first tick the poll sent to FutureEval). Questions
   whose `opens_at` is before the switch are counted on one line (how
   many, how many hold all four) and are never listed as misses; questions
   with no `opens_at` are a row of their own. With no switch, every
   question is on that line.
4. *The day's calls.* Per UTC day and project: the exports' `llm_calls`
   rows (each `call_id` once) by the day of `started_at`, the project named
   by the run's tournament, plus 15 for each `template` row recorded that
   day on a question of that project (the poll's
   `AUGUR_SHADOW_TEMPLATE_CALLS` default; an estimate, since the template's
   calls are not in the ledger). A day is *complete* once the reading is
   after its end.
5. **P77.** Of the questions whose `opens_at` falls in the seven days
   (168 hours) from the switch, at least 70% hold all four rows. Readable
   once the reading is at least seven days after the switch and every such
   question's `closes_at` is before it; earlier readings print the running
   value as "not yet readable"; fewer than 10 such questions is "not
   readable".
6. **P78.** On no complete UTC day on which the exports hold Augur's
   aggregate from a FutureEval run does a question of a MiniBench run have
   a latest `question_outcomes` row whose status is not `forecast` and
   whose reason names the free route's refusal (contains `HTTP 429`, `out
   of credit` or `answered the probe`). Held once there is at least one
   such complete day and no such question; failed by one such question;
   otherwise "not yet readable".
7. **P79.** On every complete UTC day from the switch on on which a
   FutureEval run made a call, FutureEval's calls (item 4) are fewer than
   150. Held once there is at least one such day and every one is under
   150; failed by one day at 150 or more; otherwise "not yet readable".
8. *Checks, not predictions.* The first export holding a FutureEval run;
   the leakage scan of the rebuilt shadow ledger (expected 0 violations);
   the rows that are not dry runs (expected 0); each question opened from
   the switch on without all four, with its cause as item 8 of
   `m20-registration` reads it; the day's calls of every project; and the
   round's public score of `metac-nemotron-3-ultra+asknews` (sum and
   coverage) from the snapshot's leaderboard. No floor verdict is read on
   FutureEval. Nothing here changes the floor rule or the registrations of
   M12, M14, M16, M20 or M21; FutureEval questions enter only M14's pooled
   reading, as its item 1 says.
<!-- m22-registration:end -->

**M22's result on the day of the merge (2026-11-30, $0, no model call;
RESULTS.md, M22).** The fake-server test of four whole ticks with both
projects open holds: every MiniBench question is served before any
FutureEval one, each question and its template once, nothing is posted,
and FutureEval is left unpolled when a run would pass
`AUGUR_SHADOW_DAILY_CALLS` while MiniBench is still served. The reading
`make shadow-read ROUND=fall-futureeval-2026` (runs list fetched 17:54Z)
is the idle one: no export holds a FutureEval run, so there is no switch,
and P77 to P79 are not yet readable. The refreshed snapshot has `opens_at`
on all 203 FutureEval questions (50 opened in the 15 days from
2026-11-16). The MiniBench round opened late, at 17:48Z (project 33204);
M20's reading of it is unchanged. The per-day reading waits on the
maintainer's `AUGUR_SCHEDULE=all` and is under To measure. One
difference between the two readers, by design: `augur floor --by-day`
has only a ledger, so its switch is the first FutureEval run's
`started_at`, seconds to minutes after the export stamp `augur shadowread`
uses (the registered one); a question opened in between counts as before
the switch in the first and after it in the second.

### M23: can a market price two weeks on stand in for the outcome?

**Question.** For a comparison between two forecasters that did not read
the price, does scoring against the market's price 14 days after the
freeze give the same answer as scoring against the outcome, and how much
sooner and tighter?

**Why it is not round 3's rejected idea.** Round 3 cut scoring against
the *freeze* price: that measures distance to a price the blend already
holds. A later price is different. If the market is calibrated and the
forecast p was fixed at the freeze, then E[(p − y)²] = E[(p − q)²] +
E[q(1 − q)] for the later price q, and the last term is the same for
every forecaster: differences between forecasters are preserved, with
less noise because q moves less than y. That "if" is the hypothesis, and
C4 has the outcomes to test it. The second ground of the cut (an early
look at registered comparisons) is kept as a rule: the tool refuses the
ledgers of M14, M16, M18 and M21 before 2027-01-11, and what the
proposal's scratch run showed on M16's set (seen, 2026-11-30) is
disclosed in the registration and committed nowhere.

**Design.**

- `augur backtest prices ... --at-days 14`: for each Polymarket and
  Manifold instance of C4 (438 of its 541 markets; 536 are dated), the price as of
  freeze + 14 days through `exact_quote`, written as a dated quote in its
  own ledger. No model call.
- `augur surrogate [--check]`, in `make eval`: on the instances still
  unresolved at freeze + 14 days by the market's own resolution time,
  each recorded pair scored on both endpoints, clustered by market.
  Pairs: Augur's raw forecast against the walk-forward base rate on C4;
  on C2's 40, the head-count and research-depth arms, each only if none
  of its recorded sources is a market source (an arm that read a price is
  counted and left out of the primary table).
- Reported: the difference under each endpoint with its interval, the
  interval of (surrogate difference − outcome difference), the ratio of
  per-question SDs, the n each endpoint needs for 0.01 Brier, and the
  calendar days between the two readings.
- A negative control, reported with no prediction about its sign: the
  price-as-source arm (M5), which the surrogate should not rank
  differently from the outcome if the identity holds for any forecast
  fixed at the freeze.

**Hypotheses (ranges; the registration fixes the numbers).**

- Augur − base rate on C4 has the same sign under both endpoints, and
  the paired interval of the two differences' gap includes 0.
- The surrogate's per-question SD is at most 0.7 of the outcome's, so it
  needs at most half the questions for the same detectable difference.
- An expected weakness: on C2's 40 the gap's interval is wider than
  ±0.02, so nothing about the research arms can be concluded there.

**Not included.** Any use of the surrogate to decide a rule; any reading
of a registered comparison; Metaculus questions (a bot token reads no
aggregate there); the live rounds, where 2 of 59 questions have a market.

**M23's registration, committed 2026-12-01 before any M23 code, before any
price at freeze + 14 days is recorded and before any difference under
either endpoint is computed.** What had been seen when it was written: the
three keyless quotes of the planning table above (three C4 market ids at
freeze + 14 days, each returned a dated price; no difference was computed
from them); M16's snapshot, whose 275 unresolved instances are what the
proposal pointed at (the repository holds no surrogate number on M16's
sets, and this build computes none, by item 10); and one count run for
this block on the committed files, with no price and no score: of W's 671
instances, 191 are Metaculus or INFER, 36 Polymarket or Manifold instances
had a public resolution at or before freeze + 14 days, and 314 Polymarket
and 130 Manifold instances were still unresolved then. The C2 arms'
ledgers hold admitted sources from `wikipedia` and `wayback` only. The
build machine has no GitHub credentials, so this commit reaches origin
with the pull request; its hash precedes the price ledger's first commit
and the snapshot's. RESULTS.md carries the block between these markers
byte for byte.

<!-- m23-registration:begin -->
1. *The later price.* For an instance frozen at instant F, T14 = F + 14
   days. Its later price q is the market's own price as of T14, read by
   `MarketsSearcher.exact_quote` (Manifold: the last bet at or before
   T14; Polymarket: the last price-history point at or before T14 and
   within the 7 days before it) and recorded by `augur backtest prices
   --at-days 14` in `data/ledgers/m23-prices-14d.sqlite`, each a dated
   market source admitted through the leakage gate against a question
   whose open time and cutoff are T14. The scorer reads q unclipped and
   never reads a price dated after T14: such a row is left out with that
   reason, whatever the ledger says.
2. *Eligible.* An instance is eligible when its source is Polymarket or
   Manifold, the market's own resolution time (`known_at` in
   `data/calibration/m8-resolution-times.json`) is after T14, and q
   exists. The left out are counted by the first reason that applies, in
   this order: not in the pair's instances; a price the bot cannot read
   (Metaculus, INFER); no public resolution time; resolved at or before
   T14; no price at T14; a price dated after T14.
3. *The endpoints.* For a pair (A, B) of forecasts fixed at F, per
   instance: the outcome difference d = (A − y)² − (B − y)² and the
   surrogate difference s = (A − q)² − (B − q)², negative when A is
   better. d − s = −2(A − B)(y − q), so the two agree in expectation
   when the later price is calibrated given A and B.
4. *The pairs.* (a) C4, primary: on M8's walk-forward set W as M12 and
   M19 build it (`augur.earlyread.items`), A = Augur's raw no-retrieval
   forecast clipped to [0.01, 0.99], B = the walk-forward base rate of
   its source. (b) C2: the questions M7's `score_q3` scores (the first 40
   of M6's sample that every arm forecast), all in the 2026-06-21 set:
   retrieval D1 − D0, research D2 − D1 and head count 9 − 5 draws
   (median), as M7 defines them, an arm used on a question only if none
   of its admitted sources there is a `markets` source (one that is is
   counted and left out). (c) The control, reported with no prediction:
   M5's arm (d), Augur shown the freeze price as its only source, minus
   arm (b), Augur with no retrieval, on the 2026-06-21 set's questions
   both arms forecast.
5. *The quantities, per pair on its eligible instances.* The mean of d
   and of s, each with a 90% percentile interval from 10,000 bootstrap
   resamples of markets (seed 20261119); the gap s − d per instance with
   the same interval; the ratio SD(s) / SD(d) of the per-instance sample
   SDs, with a 90% interval from the same resampling of markets; for each
   endpoint, the n that would detect 0.01 Brier, n × (MDE / 0.01)²
   rounded up, MDE as `augur.score` defines it from the clustered
   bootstrap's standard error; the days saved, per instance the calendar
   days from T14 to `known_at`, as their median and as the days from the
   pair's last T14 to its last `known_at` (when a reader could read
   each endpoint on every instance).
6. **P80.** On pair (a), the mean of d and the mean of s have the same
   sign, and the 90% interval of the gap includes 0.
7. **P81.** On pair (a), SD(s) / SD(d) is at most 0.70.
8. **P82.** On pair (a), the n that detects 0.01 Brier under s is at most
   half the n under d.
9. **P83.** On pair (b), for each of its three comparisons the 90%
   interval of the gap is wider than ±0.02 (not inside [−0.02, +0.02]):
   nothing about the research arms can be concluded there. Held if all
   three are; failed if one is not.
10. *Not readable, and the refusal.* P80 to P82 are "not readable" with
    fewer than 100 eligible instances in pair (a), P83 with fewer than 10
    in a comparison of pair (b). No surrogate reading of a registered
    comparison: until 2027-01-11 (UTC, by the run's clock) `augur
    surrogate` refuses, exiting 2 before it reads any forecast, a ledger
    it is given that is M16's or M18's committed ledger, holds a run on
    the 2026-11-08 or 2026-11-22 ForecastBench sets (M16, M21) or M18's
    DBnomics tournament, or holds a MiniBench or FutureEval run (M14),
    and any path under `data/forecastbench/m18/` or `m21/`. The
    surrogate decides no rule: every number here is reported, never
    used to switch a default.
<!-- m23-registration:end -->

**M23's result (2026-12-01, $0, no model call; RESULTS.md, M23).** 663 of
C4's 665 Polymarket and Manifold instances were priced at freeze + 14
days (0 leakage violations). On the 442 W instances still open then (323
markets), Augur − base rate is +0.0219 [−0.0072, +0.0519] on outcomes and
+0.0108 [−0.0088, +0.0307] on the later price, gap −0.0111 [−0.0335,
+0.0104]; SD ratio 0.678 [0.632, 0.721]; n for 0.01 Brier 11,123 against
5,010; median 30 days saved per instance. P80, P81 and P82 held. P83
failed: the head-count gap on C2 is inside ±0.02 because nine and five
draws of the same briefs barely differ, so a gap's width follows the size
of A − B as well as n. The control (M5's arm (d)) is ranked the same way
by both endpoints, with slightly less credit from the later price (gap
+0.0149 [−0.0081, +0.0383]). Two choices made while building, neither
moving a registered number: `--at-days` records the later price against
a question whose open time and cutoff are freeze + 14 days, so the
existing ledger triggers enforce the bound; and `augur surrogate
--ledger` takes one ledger per arm as well as one for both, because M7's
and M5's arms live in separate ledgers.

### M24: a numeric anchor from the series a question resolves on

**Question.** How many of a round's numeric and discrete questions can be
anchored on a dated series with no model, and is "last value plus the
series' own same-horizon changes" a calibrated distribution?

**Why this order.** It is the backlog's first port and sits behind the
gate above. It is a reference row and an offline table: it does not
change Augur's aggregate, `stat` or `blend`.

**Design.**

- *The registry, committed and hashed with the registration.* Title
  patterns mapped to a source and a series id, limited to sources that
  can be dated: Yahoo closes (the existing endpoint, read as of the
  open) and ALFRED vintages for US macro prints (the horizon is the next
  release, not a count of days). Every other title is counted as
  unreached under its class: non-US macro print, other keyless API,
  counter on a page, one-off. Counters on a page are 40 of the 97, so
  the registry also takes the counter families that recur in at least
  three of the 97 titles (a committed count; at most three families, such
  as the hormuz.now crossings or a health ministry's measles count), each
  with one registered page URL and one parser: the values are read from
  Wayback captures of that page dated at or before the open (the existing
  Wayback dating rule and leakage gate), and the captured values are the
  series. Every other counter is counted unreached; a parser per page for
  the rest is the next step, judged by what this one reaches.
- *The CDF.* The last value at or before the open plus the empirical
  distribution of the series' own changes over the same horizon, placed
  on Metaculus's 201 points with at least 2% outside each open bound and
  no tail widening; abstain below a fixed number of past changes. After
  nostreambot's `docs/numeric_pipeline.md` (MIT), credited in a NOTICE
  file and the README.
- *Offline, `augur anchor [--check]` in `make eval`.* Reach on the 97
  questions of the 2026-10-19, 11-02 and 11-16 rounds, labelled
  in-sample: the registry was written by reading those titles. On
  reached questions whose outcome the same source publishes, Metaculus's
  baseline score against a uniform CDF and the share of outcomes inside
  the 10% to 90% band, labelled descriptive (about 15 to 20 questions,
  and tickers on one window move together).
- *The test that counts.* Reach on the 2026-12-14 round's numeric and
  discrete titles, which nobody has seen, computed from its snapshot with
  the frozen registry.
- *Live.* An `anchor` reference row in shadow ticks, written after
  Augur's, the template's, `stat` and `blend` rows and after the tick's
  push of them, under a time cap, so a slow source cannot cost a
  contestant its window. Compared with the shadow template's CDF on the
  same question as the floor rule scores numeric questions, after the
  round resolves.

**Hypotheses (ranges; the registration fixes the numbers).**

- In-sample reach is 16 to 25 of 97 from quoted and vintaged series
  (today's rule: 10), and the registered counter families add to it
  (the registration fixes how many, from the committed family count).
- Reach on the 2026-12-14 round is lower as a share than in-sample, and
  between 10% and 25% of its numeric and discrete questions.
- On scored questions the mean baseline score is above the uniform
  CDF's; the 10% to 90% band holds between 60% and 95% of outcomes
  (wide, because n is about 20; only gross miscalibration is detectable,
  and the registration says so).

**Not included.** Any change to `stat`, whose series rule keeps its
registered form; the model reading the anchor as a source (it would
change the aggregate before 2026-12-14); counter pages beyond the registered families.

**The registration (committed 2026-12-04, after the 2026-11-30 round's
last question closed and before any anchor forecast or outcome was
computed; nothing of the 2026-12-14 round exists yet).**

<!-- m24-registration:begin -->
1. *The registry.* `data/anchor/registry.json`, SHA-256
   `4f4f82fdb4b9a2fec8da828e2b78d5ceba4e475d22c3ccfd70e3479cf759062b`,
   pinned as `REGISTRY_SHA256` in `augur/anchor.py`; the code refuses a
   registry with another hash. A numeric or discrete title is *reached*
   by the first rule it matches, in this order: (a) *quoted*: M12's
   `match_series`, unchanged, then the registry's three futures aliases,
   each needing the day in the title; the series is the Yahoo chart's
   daily closes; (b) *vintaged*: one of thirteen US prints, each a FRED
   series read from ALFRED at a vintage, a transform (`level`, `yoy`,
   `mom` as percentages, `diff`) and a frequency, matched only when the
   title names the US, BLS or BEA, and the target period read from the
   title (a quarter or a month and year); (c) *counter*: two families, the
   only pages read for at least three of the 97 titles whose page the
   Wayback Machine has captured: hormuz.now's `api/daily.csv`
   (`hormuznow_total`, partial days dropped) and the Ukrainian Air
   Force's channel preview `t.me/s/kpszsu` (the "У ніч на D" posts' count
   of attack drones, keyed to day D). Florida's dengue reports recur in
   three titles but their page has no 2026 capture, so they are not
   registered. Every other title is unreached and counted under its class
   in the registry (quoted, US macro, non-US macro, other keyless API,
   counter on a page, one-off), labelled by hand from the title alone.
2. *Dating.* A value is used only if dated at or before the question's
   open instant (its `open_time`), and the arm's values are written to a
   ledger as one dated source each and admitted through the leakage gate
   before the arm reads them. A close of trading day D is dated 00:00 UTC
   of D + 1 (M12's rule). An ALFRED vintage is read at the day before the
   open and dated 00:00 UTC of the day after that vintage. A counter value
   is dated by the timestamp of the Wayback capture it was read from;
   captures after the open are never fetched, and a value merged from
   several captures takes the latest capture's date.
3. *The CDF.* With the admitted values oldest first, the last value x and
   its date: the window is the values of the 730 days before x for daily
   series (quoted and counters) and of the 3,653 days before it for
   monthly and quarterly ones. The horizon h is M12's `horizon` for a
   quoted series (observations at the series' own rate), calendar days for
   a counter (a change counted only between two days both present), and
   periods for a vintaged series. The changes are every h-step change in
   the window: log changes for a quoted series, differences otherwise. The
   arm abstains, with its reason, when the target is not after x, x is
   outside the question's range, or there are fewer than 20 changes.
   Otherwise the empirical quantiles of the changes (linear between order
   statistics) at 1, 2.5, 5, 10, 20, ..., 90, 95, 97.5 and 99% are added
   to x (multiplied, for log changes) and passed to
   `cdf_from_percentiles`, with no tail widening; then, at each open bound
   whose mass is under 2%, the CDF is moved affinely so that bound holds
   2% (after nostreambot's `docs/numeric_pipeline.md`, MIT).
4. *The offline reading.* `augur anchor --record` fetches every reached
   question's values as of its open into `data/ledgers/m24-anchor.sqlite`
   (a backtest ledger, scanned by `tests/test_leakage.py`) and each
   outcome the source publishes into `data/anchor/outcomes.json`:
   the close of the target day (Yahoo, read after it), the target period
   in the first ALFRED vintage that holds it, the counter's target day in
   the first capture after it that has it (for hormuz.now, the live file
   when no capture has it, with its fetch time). `augur anchor [--check]`
   reads only those two files and writes `data/anchor/m24-anchor.json`:
   reach by class and by rule, and on each anchored question with an
   outcome Metaculus's baseline score of the anchor's CDF (against the
   uniform baseline, `augur.score.baseline_score`) and whether the outcome
   lies between the CDF's 10% and 90% quantiles. Both are labelled
   in-sample (the registry was written reading these titles) and
   descriptive (n is about 20, and the closes of one window move
   together: only a gross miscalibration is detectable).
5. *Live.* A shadow tick runs `augur anchor --live` as its last step,
   after the reader's push, on the numeric and discrete questions of the
   tick's ledger that hold Augur's aggregate: 30 s per question and 150 s
   for the step, an `anchor` reference row per question the arm answers,
   then a push. Augur, `stat` and `blend` never read it; it is never the
   floor's candidate; a failure or timeout leaves every other row as it
   was.
6. **P84.** In-sample, the registry reaches 22 of the 97 titles by
   construction (12 quoted, 4 vintaged, 6 counter; M12's rule: 10), and
   the arm forecasts on between 15 and 20 of them.
7. **P85.** On the 2026-12-14 round's numeric and discrete questions the
   frozen registry reaches between 10% and 25%, and a smaller share than
   22 of 97. Not readable before that round's snapshot exists.
8. **P86.** On the anchored in-sample questions with an outcome, the mean
   baseline score is above 0 (the uniform CDF's). Not readable below 10.
9. **P87.** On the same questions, the 10% to 90% band holds between 60%
   and 95% of the outcomes. Not readable below 10.
10. **P88.** On the 2026-12-14 round's questions that hold both an
    `anchor` row and the shadow template's row and have resolved, the
    anchor's mean head-to-head against the template (as the floor rule
    scores numeric questions) is above 0. Not readable below 5; reported,
    never a rule that changes a default.
<!-- m24-registration:end -->

**M24's result (2026-12-04, $0, no model call; RESULTS.md, M24).** On the
97 in-sample titles the registry reaches 22 (12 quoted, 4 vintaged, 6
counter), and the arm forecasts 21. It abstains on Anthropic (ANT), whose
first close (2026-11-18) came after its open. P84 failed at 21 against
15 to 20. On the 18 forecast questions with a published outcome, the mean
baseline score is +24.44 (P86 held), and 16 of 18 outcomes lie inside the
10% to 90% band (P87 held). Both readings are in-sample and descriptive.
The two misses are US PPI for final demand (month over month), which fell
from 1.34 to 0.35 (46378), and MGLU3 rising 36% in nine trading days
(46563). The three drone outcomes are unread, because no Wayback capture of the channel after a
target night holds its count. `data/ledgers/m24-anchor.sqlite` has 0
leakage violations. Choices made while building, none moving a
registered number:

- The fetcher retries 429 and 5xx answers, and `--record` resumes from
  the ledger.
- A counter fetch reads only captures inside the 730-day window it can
  use.
- zstd-encoded captures are decoded, and a body that is not text is
  refused, not parsed to nothing.
- A counter source's evidence names its date first, so a long capture
  list cannot cut it.
- Two offline commands read P85 and P88 when the 2026-12-14 round allows:
  `augur anchor --reach` (titles only) and `augur anchor
  --versus-template` (the floor rule's head-to-head, resamples and seed,
  never a verdict).

### Considered and not planned

- *The recorded draws as a test of "one shared briefing causes the worst
  misses"* (a scratch reading on C2's 40: one draw from each of three
  briefs is +0.010 Brier [−0.003, +0.026] against three draws of one
  brief; all nine draws are wrong on 10 of the 12 wrong-side questions):
  the numbers are already seen, so a registration now is not one, and 40
  questions cannot resolve 0.01. They go into the registration of the
  briefing port as its prior, when that port is planned.
- *Whether the free model improves on the anchor*: about 580 free calls
  on about 20 questions, from the allowance the shadow rounds use, and
  it needs M24 first.
- *A census of the domains live questions resolve on*: no hypothesis of
  its own; M24's unreached-by-class table is the same count.
- *The remaining ports* (resolution-source fetcher, Kalshi and PredictIt
  snapshots, gap-fill research, time budgets, a briefing per forecaster,
  stance prompts, reliability-weighted aggregation): each changes the
  aggregate, so none can become the default before the 2026-12-14
  round's forecasts are recorded; they are the next round's candidates,
  each judged by the replay evaluation under the existing replacement
  rule. AskNews keys are still absent from the build environment (To
  measure).
- *Reserving part of the day's calls for MiniBench in the poll*: it would
  change which questions the schedule serves in the middle of M14's
  sample; M22 measures whether the problem occurs first.

**Review of this round (2026-11-30).** Re-ran `make check` (1640 passed,
2 xfailed, 5 deselected, 1 min 7 s) and `make eval` (exit 0, 2 min 8 s)
and re-counted from the committed files: 31, 35 and 31 numeric or discrete
questions in the three rounds' snapshots, `opens_at` on 0 of the 182
FutureEval questions, M16's 275 instances left out as unresolved, and 330
Polymarket and 108 Manifold markets in C4's resolution times. Two changes:
M24 now reads the counter families that recur in the 97 titles from
Wayback captures of their page, because the direction it answers names
those counters as most of the gap and deferring all 40 left the anchor a
ticker rule with a ceiling near 25; and M23's market count names the 541
markets and the 536 dated ones. Nothing was cut.

## Evolution round 6

Written 2026-12-08, after M24. Nothing here is implemented yet; each
milestone commits its numbered predictions (from P89 on) and its decision
rule before its first run. The floor rule (M11), M12's candidate, and the
registrations of M14, M16, M18, M20, M21, M22, M23 and M24 are not changed
by anything below, and the round's first condition from round 5 still
binds: until the forecasts of the MiniBench round that starts about
2026-12-14 are recorded, nothing changes Augur's aggregate, the `stat` row
or the `blend` row.

### Where the project stands (commands run on 2026-12-08)

| Command | Result |
|---------|--------|
| `make check` | 1769 passed, 2 xfailed, 5 deselected; 2 min 8 s |
| `make eval` | exit 0, every snapshot and RESULTS.md equal to a fresh run; 4 min 17 s |
| `bash scripts/shadow_fetch.sh DIR --with-standings`, `augur ledger import DIR/shadow --out L` | 43 shadow exports (2026-11-29 to 2026-12-02), 3,636 rows; every run's tournament is `minibench`. No export holds a FutureEval run: `AUGUR_SCHEDULE=all` has not taken effect |
| `augur floor --round minibench --ledger L --standings S` (S: the branch's snapshot of 2026-12-08, project 33204), `--candidate augur` and `--candidate blend` | 60 questions; forecast by Augur 56, by the template 56, by both 56; scored n = 0; the snapshot has no `metac-nemotron-3-ultra+asknews` entry; verdict **not yet decidable** for both candidates |
| The same with `--round minibench-2026-11-30` | Refused: "is the snapshot of minibench, not minibench-2026-11-30". The round keeps the slug `minibench` until the next one opens, so the name every registration uses for it is the one name the command cannot be run under today |
| The posts API for project 33204, with the token | 0 of 60 resolved. Metaculus schedules 3 resolutions for 2026-12-10, 42 for 12-11 and 15 for 12-12; a bot token sees none of them (M4), so every outcome goes in through `augur resolve --manual-file` |
| `augur anchor --reach S` | The frozen registry reaches 3 of the round's 30 numeric and discrete titles (2 quoted series, 1 counter), so at most 3 outcomes can be read from a source the code already knows |
| ForecastBench's question set 2026-12-06 (public, no resolution set fetched) | 495 questions: 245 market (Kalshi 104, Polymarket 104, Metaculus 37; no Manifold) and 250 dataset (`serpapi` 83, ACLED 56, FRED 56, `yfinance` 55; no Wikipedia, no DBnomics). The 2026-12-20 set does not exist yet |
| RESULTS.md, M21's later-sets table | On the sources that make up this set's dataset half, the composite X trails the Imputed Forecaster: X − Imputed +0.0054 [−0.0037, +0.0144] on FRED's 193 instances and +0.0139 [−0.0422, +0.0712] on ACLED's 150 (the pooled +0.0222 on 393 also holds DBnomics' 50, which this set does not have), and `serpapi` is pinned at 0.5. The arms that closed the gap to "stat-v1" (Wikipedia templates, the temperature arm) have no question in this set |
| RESULTS.md, M23 | The 14-day price needs about 5,010 questions to detect 0.01 Brier against 11,123 on outcomes, and was checked on one pair of forecasters (n = 442); P83 failed on C2's n = 24 |
| `data/forecastbench/forecast-sets/` against `data/ledgers/m23-prices-14d.sqlite` (counted, not scored) | 665 set-question rows of M10's extract match a market whose 14-day price belongs to that set's own freeze (438 distinct markets; matching on the id alone gives 705, the 40 extra being the 2026-05-24 set's questions against a later set's price), with 62 to 126 entrants a set: the published forecasts of a whole leaderboard sit beside the later prices and have never been scored against them |
| The OpenRouter key, `GET /api/v1/key` | Limit $1, usage $0: `:free` routes only, about 1,000 calls a day. No AskNews keys in the build environment |

What twenty-four milestones add up to:

- **The one outside comparison is three days from its first number, and
  the last manual step is the one not built.** 56 questions hold both
  forecasts; the resolutions land 2026-12-10 to 12-12 where the token
  cannot see them, and the command cannot even be run under the round's
  registered name.
- **Every other number is self-scored.** ForecastBench accepts outside
  entries at no cost and scores them itself, every two weeks, after the
  Metaculus season stops. The first set the entry can be uploaded for is
  2026-12-20, and the current sets' dataset half is made of the sources
  where the no-model composite is weakest.
- **No instrument here can judge a port.** A 0.01 Brier change needs about
  450 questions on outcomes (M7); C2 has 64, and the scratch reading of
  the briefing port on its recorded draws was +0.010 [−0.003, +0.026] in
  the wrong direction. The 14-day price halves the n, but it rests on one
  pair.

### M25: The resolution file's skeleton, and the first floor verdict

**Question.** What does the registered floor rule say on the 2026-11-30
round, for Augur's aggregate and for the blend?

<!-- m25-registration:begin -->
**Hypotheses (registered in the milestone's first commit, before any
outcome is read).** At least 50 of the 56 questions with both forecasts
are scored (the rest annulled or unresolved on the reading day). The
registry pre-fills at most 3 of the 30 numeric and discrete outcomes.
Augur's mean head-to-head against the shadow template lies in [−5, +8]
with a 90% interval that includes 0, so the verdict is "not admitted" for
both candidates. The blend's head-to-head against Augur alone (P39) is
above 0.
<!-- m25-registration:end -->

The block's four predictions are numbered in the order written: P89 (at
least 50 of the 56 scored), P90 (the registry pre-fills at most 3 of the
30), P91 (the head-to-head in [−5, +8], its interval holding 0, "not
admitted" for both candidates) and P92 (P39 above 0). Each is read from the
two `augur floor` commands below and the skeleton's counts, and marked held,
failed or not yet readable in RESULTS.md.

**Design.**

- `augur resolve --skeleton --standings S --ledger L --out F`: one line
  per question of the round's snapshot (post id, title, type, range, the
  resolution text and source URL the shadow ledger recorded while the
  question was open, an empty value, an empty evidence URL). The posts API
  shows a bot token none of this once a question has closed, so the
  ledger's own `questions` rows are the source.
- Where M24's registry reads the outcome from the source itself (Yahoo
  closes, ALFRED vintages, the counter pages), the value and its evidence
  URL are pre-filled through `augur/anchorfetch.py`, marked as read by the
  code. Every other line is filled only from the page the question names,
  by whoever reads it, with that page as the evidence URL.
  `--manual-file` keeps refusing a line without evidence and a file that
  leaves a forecast question unresolved.
- The dated name: `augur floor`, `augur resolve` and `augur shadowread`
  accept a snapshot whose project id and start date are the round's when
  its slug is still `minibench`. The floor rule's block and its code path
  are byte-identical; a test proves a snapshot of another round is still
  refused.
- The verdict for both candidates, with the counts, in RESULTS.md beside
  the round's public `metac-nemotron-3-ultra+asknews` score; the README's
  "Next decision" row replaced by the outcome. If the verdict is not
  "admitted", the 2026-12-14 round is a shadow round and the README says
  so.

**What the build may not do.** Write a value it did not read from the
question's own resolution source. If the outcomes are not public on the
build day, or a line cannot be read, the milestone ends with the skeleton,
the counts of lines filled by the code, by hand and left open, and the
verdict under To measure with its two commands.

**Command.** `augur resolve --skeleton ...`, `augur resolve --manual-file
F --standings S`, then `augur floor --round minibench-2026-11-30 --ledger
L --standings S --candidate augur` and `--candidate blend`. No model call.

**Status (2026-12-09).** Built: the skeleton, the dated name and the
tests the definition of done names. The build day fell before any of the
round's outcomes was public (3 resolve 2026-12-10, 42 on 12-11, 15 on
12-12), so, as "What the build may not do" says, the milestone ends with
the skeleton (60 lines: 0 by the code, 0 by hand, 60 open), both
candidates "not yet decidable" at n = 0, and the verdict under To measure
with its commands. One reading added while building: a reached title
counts as code-fillable only when its question names the registry's own
page, so Bitcoin's close (CoinMarketCap) is read by hand and at most 2 of
the 30 can be filled by the code.

### M26: Three registered arms for ForecastBench's tournament

**Question.** Scored by the organiser on the same questions as "stat-v1"
and the Naive Forecaster: where does a forecast with no model in it land,
and does adding the free model, or a second one, move it?

**Why now.** The registration has to exist before the 2026-12-20 question
set does. The upload itself needs the maintainer's bucket
(register.forecastbench.org, by 2026-12-17); the build stops at files that
pass the validator.

**The three arms (the registration fixes them byte for byte).**

1. *No model.* Market questions: the set's own freeze value. Dataset
   questions: the composite X as M21 pinned it, at every resolution date
   (the template rate from 20 known outcomes, else the series arm, else
   the source rate; `serpapi` at 0.5), fitted only on outcomes known
   before the set's freeze.
2. *Arm 1 with the registered blend on market questions.* One draw of the
   free route (`nemotron-3-ultra`, no retrieval), one-third the model and
   two-thirds the freeze value (M12's weights). Dataset questions as
   arm 1.
3. *Arm 2 with two models.* The model's share is the equal-weight mean in
   log-odds of one draw each from `nemotron-3-ultra` and
   `nemotron-3.5-super-vl`. Equal weights, uncalibrated, on purpose: a
   per-model map for the newer route could only be fitted by reading
   M16's ledgers before 2027-01-11. The calibrated pool is named as that
   date's follow-up.

Arm 3 reuses arm 2's `nemotron-3-ultra` draw, so the newer route is the
only extra call. A question whose draw has not returned by the registered
cutoff takes arm 1's value and is counted. The run stops at a registered call cap (two
calls a market question) and never starts on a day the shadow job has
MiniBench questions open.

**Hypotheses.** On the resolved corpus sets (seen data, labelled so):
arm 1's dataset half against the Imputed Forecaster within [0, +0.03]
Brier, and against "stat-v1" within ±0.012 on the instances it published;
the freeze value at most 0.11 on market questions. Prospective, read from
the organiser's leaderboard: arm 2 is worse than arm 1 on the market half
by 0.00 to 0.03 Brier; arm 3 is no worse than arm 2; arm 1's overall Brier
Index is between the Naive Forecaster's and "stat-v1"'s. On the dry run:
at least 90% of the draws return inside the cutoff.

**Design.**

- `augur fbsubmit --question-set F --arm 1|2|3 --out DIR [--check]`,
  reusing `augur/fbtemplate.py` (X), `augur/forecastbench.py` (the freeze
  value) and M12's blend; the file validator (name, keys, a forecast in
  [0, 1] for every id and resolution date, the share of each half
  covered) runs in `make check` on a fixture.
- Arm 1 on the published 2026-12-06 set, committed, re-checked by `make
  eval` (no resolution file fetched), and arm 1 scored on the resolved
  corpus sets beside "stat-v1", "statistical-v1", Imputed and Naive on the
  same instances through `augur fbcompare`.
- A timed dry run of arms 2 and 3 on a fixed 40-question sample of that
  set's market half: minutes, calls, the share of draws returned, the
  projected time for 245.
- RELEASE.md: the maintainer's registration and upload steps for
  2026-12-20 and 2027-01-03; the organiser's Brier Index under To measure
  until the leaderboard lists the entry.

**Command.** `augur fbsubmit --question-set
data/forecastbench/m26/2026-12-06-llm.json --arm 1 --out DIR --check`;
`make fbsubmit-dry-run` for the sample (about 80 free calls, about an
hour; manual).

**Status (2026-12-09).** Built: the registration (committed first, before
anything ran, `258501d`; amended once before any run to say "pushed with
the milestone's branch", because the build machine cannot push), `augur
fbsubmit` with the validator, arm 1's file for the 2026-12-06 set
(re-checked by `make eval`), arm 1 on the seen corpus sets (P93 to P95
failed: the ten-day-old freeze value is behind ForecastBench's own Naive
and Imputed Forecasters on the market half), and the dry run (80 of 80
draws in time, 26.5 minutes, P99 held). Changed while registering, with
the reason in item 6: the run checks the key's daily free allowance
instead of refusing any day a MiniBench question is open. A review before
merging found that dry-run and real draws shared one ledger name and that
a past-cutoff run refused to write its file; both are fixed and tested.
The uploads (2026-12-20, 2027-01-03) and P96 to P98 are the maintainer's
and are under To measure. The follow-up the seen data points to (the price
on the due date, not the freeze value) needs its own registration.

<!-- m26-registration:begin -->
**Registration (committed on 2026-12-09, before ForecastBench's
2026-12-20 question set exists, and pushed with the milestone's branch;
nothing below is run before this commit).**

1. *The two halves.* A question whose `source` is `kalshi`, `manifold`,
   `metaculus` or `polymarket` is a market question; every other question
   is a dataset question. A market question gets one forecast with
   `resolution_date` null; a dataset question gets one forecast at each
   date its `resolution_dates` lists.
2. *Arm 1, no model.* A market question's forecast is the question set's
   own `freeze_datetime_value`, unchanged; a value that does not parse as
   a number in [0, 1] is replaced by 0.5 and counted. A dataset question's
   forecast is M21's composite X, computed by `augur.fbtemplate.arms` from
   the pin's inputs alone (M15's extract and M18's hold-out, an outcome
   dated D known at the set's freeze F only if D + 14 days is on or before
   F's day), with the question's template key by M21's rule (the first
   line of its text) and the same value at every resolution date. A
   Meteo-France question takes B, since S needs observations no committed
   ledger holds for a new set.
3. *Arm 2.* Dataset questions as arm 1. A market question's forecast is
   `augur.replay.blend(m, f)`: sigmoid(⅓ logit(m) + ⅔ logit(f)), both
   clipped to [0.01, 0.99], where f is arm 1's value and m is one draw of
   `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free` with Augur's
   forecaster prompt on the question as posed (no retrieval, no price
   shown, the clock pinned at the freeze instant, member 0, seed 0).
4. *Arm 3.* As arm 2, with m the equal-weight mean in log-odds of the
   draws that returned from `nemotron-3-ultra` (arm 2's draw, reused, never
   drawn twice) and from
   `openrouter:nvidia/nemotron-3.5-super-vl:free` (member 0, seed 0).
   Uncalibrated.
5. *The fallback.* A market question with no draw returned in time
   (failed, unparsed, cut off or not started) takes arm 1's value: in arm
   2 when its one draw is missing, in arm 3 when both are. Each file
   counts its fallbacks.
6. *The cutoff and the cap.* No question starts after 20:00 UTC on the
   forecast due date (a dry run: 20 hours after it starts), and a draw
   still running then is cancelled, not waited for. Each route makes at
   most one forecast draw per market question. Before its first call the
   run reads the OpenRouter key's free requests remaining today and does
   not start unless they cover its planned calls (one per route per market
   question not yet drawn) plus 300 kept for the shadow job. (This
   replaces the plan's "never starts on a day the shadow job has MiniBench
   questions open": the two share one daily allowance, and the 2026-12-14
   round may still have open questions on 2026-12-20.)
7. *Upload.* Arm N is forecast set N (`<due date>.<organization>.<N>.json`),
   with `model` "augur arm 1: freeze value + template rates (no model)",
   "augur arm 2: nemotron-3-ultra, 1/3 blend with the freeze value" and
   "ensemble (augur arm 3: nemotron-3-ultra + nemotron-3.5-super-vl, 1/3
   blend with the freeze value)", for the 2026-12-20 and 2027-01-03 sets.
   A file is uploaded only if `augur fbsubmit --check` passes it: every
   market id, every dataset id at every listed date, every forecast a
   number in [0, 1]. If arm 2 or 3 cannot run inside items 5 and 6, that
   round uploads the arms that can, and the missing one is recorded.
8. *Never.* No run reads a resolution set, and none writes to a ledger
   holding a row of any other experiment (the shadow ledgers included).

**Predictions.** On the resolved corpus sets (seen data, labelled so):

- P93: on M21's corpus dataset instances, arm 1 − Imputed lies in
  [0, +0.03] Brier (pooled point, instances where Imputed published).
- P94: on the instances "stat-v1" published, arm 1 − "stat-v1" lies in
  [−0.012, +0.012] Brier on the dataset half.
- P95: arm 1's market half (the freeze value) scores at most 0.11 Brier
  on C4's market instances.

Prospective, on the 2026-12-20 and 2027-01-03 sets, read when the
organiser publishes their resolutions and its leaderboard lists the
entries (each reading names the file's commit; a reading before every
market question has resolved is a progress reading):

- P96: arm 2 − arm 1 on the resolved market questions lies in
  [0.00, +0.03] Brier.
- P97: arm 3 − arm 2 on the resolved market questions is at most 0.
- P98: arm 1's overall Brier Index lies between the Naive Forecaster's
  and "stat-v1"'s on the organiser's tournament leaderboard.

On the dry run (40 market questions of the 2026-12-06 set, the first 40
by `augur.backtest.sample`'s order, both routes):

- P99: at least 90% of the draws return inside the cutoff.
<!-- m26-registration:end -->

### M27: Does the two-week price order a whole leaderboard? And the first port on an open set

**Question.** M23 found that a market's price 14 days on gives the same
answer as the outcome for one pair of forecasters. Does it order every
ForecastBench entrant the way outcomes do, and does it flatter the
entrants that were shown the price?

**Why now.** Each remaining port from the round 5 backlog (a briefing per
forecaster, gap-fill research, the resolution-source fetcher) changes the
score by an amount C2's 64 questions cannot see. A fortnightly ForecastBench
set has 245 open market questions; if the 14-day reading is trustworthy
across many forecasters, a port can be run on them prospectively, with no
leakage question to argue, and read in two weeks. If it is not, M23's
"held" was one lucky pair and M26's early readings must not be made.

**Hypotheses.** Over pairs of entrants in one set with at least 30 shared
eligible instances and non-imputed forecasts: where the outcome
difference is at least 0.02 Brier, the 14-day price gives the same sign in
at least 90% of pairs; where it is under 0.02, in at least 65%. The rank
correlation of entrants' mean scores under the two endpoints is at least
0.85 in every set. Entrants shown the freeze price rise by a median of at
least 5 places under the price endpoint. A day-0 stand-in (the
leave-one-out median of the other entrants) reaches a rank correlation of
at most 0.6. Augur's own rank moves by at most 10 places.

**Design.**

- `augur surrogate --entrants [--check]`, written to
  `data/surrogate/m27-entrants.json` and re-run by `make eval`: M10's
  extract of every entrant's published forecasts joined to M23's price
  ledger under M23's eligibility rule (unresolved at freeze + 14 days),
  imputed forecasts excluded as M10 excludes them. A price is joined only
  to the set whose freeze it was read against (665 rows, not the 705 an
  id-only join gives); a test proves a later set's price is never scored
  against an earlier set's forecasts.
- Ranks within a set, never across sets (entrant names change); intervals
  by bootstrap over markets; the two groups (shown the freeze price, not
  shown) reported apart, since the price endpoint favours the first
  mechanically.
- Pairs are not independent (families of one model): the headline is by
  set and by group with the pair counts beside it, not one pooled
  percentage.
- M23's refusal of the M14, M16, M18 and M21 ledgers before 2027-01-11 is
  kept. If the 90% holds, the registration of the first port experiment on
  an open set (next round) may name the 14-day reading as its endpoint;
  if not, it may not.
- The first port, recorded prospectively (the round's direction: port
  nostreambot's free stack and test each part as a new arm). Behind a flag,
  never uploaded, never a shadow contestant: on a fixed, seeded sample of
  60 market questions of the first ForecastBench set released after this
  milestone's registration commit, nostreambot's diverse briefings (three
  research passes as of the set's release, one draw on each brief)
  against Augur's default (one brief, three draws), both on the free
  route, run on the same day, with the sample, the endpoint (the 14-day
  price if the 90% above held, the outcome otherwise) and the decision
  rule committed before the set exists. About 900 free calls, split over
  two days inside `AUGUR_SHADOW_DAILY_CALLS`'s budget. The reading is
  under To measure with its command and date; it is not made in this
  milestone.

**Command.** `augur surrogate --entrants --check`. No model call; about a
minute. The port's run: `augur backtest forecastbench --questions F
--retrieval now --sample 60 ...` for both arms (manual, about two days).

**M27's registration, committed on 2026-12-09 before any M27 code, before
any entrant is scored under either endpoint, and before ForecastBench's
2026-12-20 question set exists; pushed with the milestone's branch (the
build machine cannot push).** What had been seen when it was written:
M23's result (one pair, P80 held, the surrogate ordering Augur against the
base rate as the outcome did); M10's same-question row (every entrant
scored against outcomes on all of C4's instances, not on the eligible
ones, and never against a later price); and one count run for this block
on the committed files, reading no outcome, no price value and no
forecast value: under M23's item 2, 613 of C4's instances across the nine
sets are eligible (94, 77, 74, 83, 91, 53, 60, 52 and 29 from 2026-06-21
to 2026-10-11); the entrants with at least 30 eligible instances that are
published and not flagged imputed number 61, 92, 104, 109, 124, 110, 111,
106 and 0 (2026-10-11 has 29 eligible instances, so none reaches 30); in
each of the first eight sets 20 to 32 of them are zero-shot runs shown no
freeze value, as many again were shown it, 16 to 58 are external entries
and 4 are baselines. RESULTS.md carries the block between these markers
byte for byte.

<!-- m27-registration:begin -->
1. *Instances.* C4's instances (`augur.q4.load_corpus`), each kept only
   if eligible by M23's registration, item 2: Polymarket or Manifold, the
   market's own resolution time after T14 = freeze + 14 days, and a price
   at T14 in `data/ledgers/m23-prices-14d.sqlite` dated at or before T14.
   The price is read only from the run of the instance's own set
   (`forecastbench:<set>-llm.json:prices-at-14d`), never by market id
   across sets. The outcome is C4's, as M10 and M23 score it.
2. *Entrants.* Every file of the set's extract in
   `data/forecastbench/forecast-sets/` (M10's), named as M10 names it,
   scored on each eligible instance where its forecast is published and
   not flagged imputed, in every group: unlike M10, a baseline's imputed
   rows are dropped too. Forecasts are scored as published, unclipped. An
   entrant enters a set's ranks and pairs only with at least 30 such
   instances. Augur is C4's raw forecast clipped to [0.01, 0.99], ranked
   as one more entrant in each set and kept out of the pairs.
3. *Groups.* Shown: ForecastBench's zero-shot runs with freeze values
   (`zero-shot-freeze`); not shown: its zero-shot runs without
   (`zero-shot`); external entries and baselines are classes of their
   own. A pair is *neither shown* (both not shown), *both shown*, *one
   shown* (one of each) or *other* (an external entry or a baseline in
   it).
4. *Endpoints,* per entrant forecast f on an instance: the outcome,
   (f − y)²; the 14-day price, (f − q)²; the day-0 stand-in, (f − m)²,
   with m the median of every other entrant's scored forecast on that
   instance (Augur not among them).
5. *Pairs.* Every two entrants of one set with at least 30 instances
   scored for both. On those instances D is the mean of (a − y)² −
   (b − y)² and S the mean of (a − q)² − (b − q)². The pair orders alike
   when D × S > 0 (a zero is not alike). Large: |D| ≥ 0.02; small:
   |D| < 0.02.
6. *Ranks,* within a set only: each ranked entrant's mean over its own
   scored instances under each endpoint; rank 1 is the lowest; places
   are competition ranks (1 + the entrants strictly lower), and a rise is
   the outcome rank minus the price rank. The rank correlation is
   Spearman's, with average ranks for ties, over every ranked entrant
   and Augur.
7. *Intervals.* A 90% percentile interval from 1,000 resamples of the
   set's markets (seed 20261119), with the pairs and ranked entrants held
   as in the full sample, for each set's share of pairs alike in each
   band, its rank correlation under the price and under the day-0
   stand-in, and Augur's rise. By-group shares are points with their
   counts. Pairs share models and are not independent; no percentage is
   pooled over sets.
8. *Readable.* A set is readable for P100 with at least 10 large pairs,
   for P101 with at least 10 small pairs, and for P102 to P105 with at
   least 10 ranked entrants. A prediction over sets holds when it holds
   in every set readable for it, and is "not readable" with none.

**Predictions.**

- P100: in every readable set, at least 90% of large pairs order alike.
- P101: in every readable set, at least 65% of small pairs order alike.
- P102: the rank correlation of the outcome and the price endpoints is
  at least 0.85 in every readable set.
- P103: over every (readable set, shown entrant), the median rise is at
  least 5 places.
- P104: the rank correlation of the outcome and the day-0 stand-in is at
  most 0.60 in every readable set.
- P105: Augur's rank moves by at most 10 places in every readable set.

*The decision for ports.* A port run on an open question set may name
the 14-day price as its endpoint only if P100 held and, in every set
with at least 10 large *neither shown* pairs, at least 90% of those
order alike (the port's arms are not shown the price either); otherwise
its endpoint is the outcome. RESULTS.md states which, in one sentence.

*Kept.* M23's refusal (its item 10) is unchanged: until 2027-01-11 no
`augur surrogate` command reads the ledgers of M14, M16, M18 or M21 or
anything under `data/forecastbench/m18/` or `m21/`; `--entrants` reads
only C4's nine sets and M10's extract.

**The first port, registered here** (PLAN.md's round 5 backlog, item 6:
nostreambot's diverse briefings). Behind a flag, never uploaded, never a
shadow contestant, never a default until a later registration adopts it.

9. *Set and sample.* The first ForecastBench question set released
   after this commit (expected `2026-12-20-llm.json`), fetched with
   `scripts/fetch_forecastbench.py --open` (no resolution set). Its
   Polymarket and Manifold questions, sorted by (source, id), and
   `random.Random(20261119).sample` of 60 of them (all of them if fewer).
10. *Arm D, the default.* One research pass as of each question's freeze
    instant (searchers `wikipedia,wayback`, Augur's planner and brief at
    temperature 0, seed 0), three draws on that brief (members 0 to 2,
    seed = member), the median.
11. *Arm B, briefings.* Three research passes as of the same instant
    with the same searchers, pass k (k = 0, 1, 2) planned and written at
    temperature 0.7 with seed k, and member k drawing once on brief k
    (seed k); the median of the three.
12. *Running.* Both arms on the free route
    `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free`, one ledger,
    `data/ledgers/m27-port-briefs.sqlite`, committed and scanned by
    `tests/test_leakage.py`; each question's two arms on the same UTC day;
    about 14 calls a question (840 in all), split over two days with 300
    of each day's free calls kept for the shadow job.
13. *Endpoint and rule.* The endpoint is the decision above: the 14-day
    price (recorded by `augur backtest prices --at-days 14`, instances
    eligible by M23's item 2), else the outcome from the set's published
    resolution file. B − D is the mean of Brier(B) − Brier(D) against the
    endpoint, with a 90% interval from 10,000 resamples of markets (seed
    20261119). Briefings pass only if the interval lies wholly below 0;
    otherwise the default stays. Not readable with fewer than 30 scored
    instances.
14. **P106.** The interval of B − D includes 0 (briefings do not pass).
    Read on or after 2027-01-04 under the 14-day price, or when the
    resolution file covers the sample under the outcome.
<!-- m27-registration:end -->

**Status (2026-12-09).** Built: the registration (committed first,
`3e823cb`, before any entrant was scored), `augur surrogate --entrants`
with its snapshot `data/surrogate/m27-entrants.json` re-checked by `make
eval`, and the port's two arms behind flags (`--retrieval open` on an
open set, `--briefs 3`, `--seeded-sample 60`, `make port-briefs`). Read:
P100, P101 and P105 held; P102, P103 and P104 failed; among pairs of runs
never shown the price, 2026-08-30's large pairs ordered alike in 207 of
235 (88%), so by the decision above the port's endpoint is the outcome,
not the 14-day price. Departure from the definition of done: the
registered port run cannot exist before its set (2026-12-20), so the
committed ledger holding both arms is a smoke run on 3 seeded questions
of the already-published 2026-12-06 set
(`data/ledgers/m27-port-smoke.sqlite`, scanned by `tests/test_leakage.py`,
never scored); the registered run, `make port-briefs`, and P106's reading
are under To measure with their dates.

### Review of this round (2026-12-08)

Re-run before merging: the shadow branch rebuild (43 exports, 3,636
rows), `augur floor` for both candidates (56 by both, n = 0, not yet
decidable), the refusal under `minibench-2026-11-30`, `augur anchor
--reach` (3 of 30, P85 held), the posts API (0 of 60 resolved; 3, 42 and
15 scheduled for 12-10, 12-11 and 12-12), the 2026-12-06 question set's
counts by source, the OpenRouter key ($1 limit, $0 used), `make check`
and the RESULTS.md figures quoted above all reproduce. Three corrections:
the matched count is 665 per-set rows, not 705 (an id-only join pairs the
2026-05-24 set with a later set's price), now a test in M27; entrants
number 62 to 126 a set; and the pooled +0.0222 against Imputed includes
DBnomics, which the 2026-12-06 set does not have, so the table now quotes
FRED and ACLED alone. M26 now says arm 3 reuses arm 2's draw. M27 gains
the round's first port (diverse briefings), recorded prospectively on an
open set, because the round's direction asks for the free stack to be
tested as a new arm and deferring every port left that direction
unplanned.

### Considered and not planned

- *A briefing per forecaster on C2's 64* (three briefs with one draw each
  against one brief with three draws, about 320 free calls): the scratch
  reading on the recorded draws is already +0.010 [−0.003, +0.026], an
  interval that includes 0 cannot fail at this n, and M9 measured that
  draws on one brief disagree too little to predict error (AUROC 0.507).
  It is now M27's prospective port, on an open set rather than C2.
- *The other ports as default changes* (gap-fill research, time budgets,
  the resolution-source fetcher as a searcher): frozen until the
  2026-12-14 round's forecasts are recorded, and judged by the same
  64 questions.
- *A second anchor registry with more counter families*: M24's P85 reads
  the 2026-12-14 round from the frozen, hashed registry; widening it now
  would be choosing families after seeing the titles.
- *Per-model calibration for the newer free route*: its only resolved
  history is M16's, read on 2027-01-11.
- *How much of Augur's error every entrant shares*: one table, already
  implied by M10's ranks; it joins M27's output if it costs nothing.
- *A leak signal from the forecast's shift between arms* (AUROC on Q2's
  64): too few flagged questions on the dated arm for an interval.
- *Whether the newer model remembers outcomes from before its listing*:
  about 400 free calls and a new unscored mode in the leakage gate, during
  the season's last round.
- *AskNews and sponsored frontier credits*: neither key exists in the
  build environment (the OpenRouter key's limit is $1); both stay under
  To measure.

## Milestones

**Plan changes, 2026-11-23 (M10, decided while building it).**

- *The season's final rank cannot be recorded at the release.* Fall
  FutureEval and the last two MiniBench rounds are still open, and Augur
  has no scored forecast in any round. Instead of a one-off reading, a
  `Standings` workflow re-reads the current round, the two before it and
  the FutureEval season every day and keeps each reading on the `ledger`
  branch; RESULTS.md's season table renders every snapshot committed, and
  the final ranks are under To measure. No prize.
- *The same-question row uses ForecastBench's processed forecast sets*,
  which publish every entrant's forecast per question. The datasets
  repository keeps forecast sets only for 2024-07-21; the processed archive
  on forecastbench.org has every 2026 set. A 1.2 MB extract of the rows for
  Augur's instances is committed, so `make eval` re-checks it offline.
- *The sample question ships inside the wheel*, so a dry run works from an
  installed package and in the container without a checkout.
- *No end-to-end replay of a recorded run exists for the install check*:
  every prompt carries the current minute, so a recording never matches a
  later run. The install check scores a committed ledger instead, and
  forecasts only where a local model is present.
- *The FutureEval project is a repository variable* (`AUGUR_FUTUREEVAL`),
  since Spring 2027's id is not known yet.
- *A test now holds the README and the postmortem to RESULTS.md*; at its
  first run six README numbers had drifted and were corrected.

- [x] M1: Scaffold, CI and one MiniBench question forecast end to end — `uv` project on Python 3.12, `ruff`, `mypy --strict`, `pytest`, `make check`, GitHub Actions with a dependency cache and `timeout-minutes`; the `Question` model and Metaculus client (list open questions, details, `my_forecasts` skip) against a fake server; `Provider` protocol with `ollama`, `metaculus_proxy` and `replay`; one searcher (`wikipedia`, as of an instant) and the AskNews searcher behind its credentials; the `Source` record, the leakage gate and `tests/test_leakage.py` from the first commit that stores a source; a single researcher and five forecaster draws combined by median for binary questions; the ledger schema; the comment renderer; `augur forecast --tournament minibench` (dry run without a token, on committed sample questions; real listing, binary submission and the private reasoning comment with `--submit` and a token). Done when `make check` is green, `augur forecast` on the sample questions with a local Ollama model writes questions, calls, dated sources and forecasts to the ledger and prints the forecast and comment it would post, a fake-server test covers the submit and comment calls, a test proves a source dated after the cutoff is rejected and that a ledger containing one fails, and no token ever appears in logs (tested). If `METACULUS_TOKEN` is present in the build environment, the bot also submits binary forecasts with comments in the bot-testing-area and then on the current MiniBench round, and the ledger rows are cited in the PR; otherwise the exact commands are under "To measure". (Amended 2026-11-18 by the submit floor: M1 submits in the bot-testing-area only, and the MiniBench command is under "To measure".)
- [x] M2: Model access and the submit floor on the answering model — replace `metaculus_proxy` with one generic OpenAI-compatible provider (base URL, the name of the environment variable holding its key, model; Bearer auth), so OpenRouter (the sponsored key and `:free` models), Groq, Gemini's OpenAI endpoint, GitHub Models and Ollama are configuration, not code; an ordered model list per role (a cheap model for query planning and the brief, the best answering model for the forecasts); `augur models probe`, run at the start of every run, which calls each listed model once, records which answer and measures each free tier's real limits (requests and tokens per minute, the error a limit returns) rather than assuming them; fallback to the next model on rate-limit and out-of-credit errors, with every switch in the ledger; prices and listing dates read from OpenRouter's model list instead of the hand-written registry (an unknown model must not be priced at frontier rates and trip the caps; the listing date is the conservative stand-in for the release-date gate); the submit floor (built in M1) applied to the model that actually answers each question, so a fallback below the frontier tier skips the question rather than posting. Release notes for the merge: the repository audit for going public (no secrets in the history, licence, README first screen) and the steps to make it public and list it on Metaculus as an open-source bot, done by the maintainer when M2 merges. Done when `make check` is green, a fake-server test proves a fallback below the tier never submits, the probe lists answering models with their measured limits, and a bot-testing-area run completes on a free hosted model (with `OPENROUTER_API_KEY`; otherwise the exact commands are under "To measure").
- [x] M3: Live on MiniBench (Q1 starts) — only what a live round needs: multiple choice, numeric and discrete forecasts (percentiles to a valid CDF, property-tested against Metaculus's validity rules); per-run and per-question caps, cost estimates, and a deadline per question so a run stays inside the round's window and reports its coverage (questions forecast in time, missed, skipped, and why); the scheduled workflow with the standard-library poll job, concurrency group and `AUGUR_SCHEDULE` switch, cheap while the repository is private (skip what is already forecast, cap each run); a measured check of how late GitHub's cron actually fires against the measured question windows, with a fallback trigger if it misses; the durable live ledger (each scheduled run pushes its JSONL export to the `ledger` branch). Done when every question type is accepted in the bot-testing-area, a fake-server test proves a second run never forecasts a question twice, the scheduled workflow passes a `workflow_dispatch` or `act` dry run, RESULTS.md records the open-time measurement, the cron delay measured against it and the chosen cadence with its billed minutes per month, and the bot has submitted forecasts with private comments on live MiniBench questions (only if the floor passes; otherwise the exact commands are under "To measure").
- [x] M4: Baselines, scoring and the first scored report (Q1, Q5 first reading) — the shadow template baseline (`baseline` extra) logging the real template's unpublished forecast for the same live questions; the tokenless ForecastBench number (the M1 pipeline without retrieval on `qwen2.5:7b` over at least 100 resolved ForecastBench binary questions that opened after the model's release, with a minimal loader extended in M6; Brier and Metaculus baseline score against always-50% and the set's base rate, with paired bootstrap intervals; $0); `augur resolve` appending resolutions and annulments; `augur score` with Brier, log, baseline and head-to-head scores for all question types, the question-clustered paired bootstrap and the minimum detectable effect; `augur ledger export|import` (import rebuilds the ledger from the `ledger` branch); `augur report` rendering RESULTS.md from the ledger with a test that the committed file matches a render; the first scheduled runs on `main` checked from the `ledger` branch (questions forecast, skipped, missed, minutes billed); `augur standings`: rank, average spot peer score and interval per MiniBench round from the leaderboard API, beside the best template bot, the best open-source bot and rank 1, with each missed question explained from the ledger. Done when scoring is checked against hand-computed cases and against Metaculus's own score for at least one resolved question per type, RESULTS.md holds Augur against the shadow template and against the community prediction (where the API exposes it) on every resolved live question with intervals and the detectable effect at that n,, RESULTS.md holds the tokenless ForecastBench row with its method, model and cost and the standings table with dated sources and every unfair comparison named, Q1's prediction is marked held, failed or not yet resolvable, and Q5's first reading is reported with the sample-size limits stated under Questions.
- [x] M5: Market prices, the community prior, and evaluating the bot that ships — the `markets` searcher: the Metaculus community prediction where the API exposes it, and similar questions on Polymarket, Manifold and Kalshi through their public APIs, each price taken as of the cutoff with the trade or candle timestamp as its date evidence, so `tests/test_leakage.py` covers prices too; the replay evaluation: re-forecasting resolved live questions from the sources the ledger recorded, under alternative settings (with and without market prices, research depth, number of forecasters, aggregation rule), on the hosted models actually used live, with paired bootstrap intervals and the detectable effect at its n. Done when RESULTS.md holds the replay table labelled by model, with the market searcher's effect answered against the Frontier table's survey signal (checking similar markets, r = 0.34), the live default changed only under the replacement rule in M7, and a fake-server test proving a price dated after the cutoff is rejected.
- [x] M6: The leakage-proof backtest and what leakage is worth (Q2) — the resolved-question loader (past tournaments by API, ForecastBench sets without a token) with its eligibility filters; the model registry's release dates enforced; the `wayback` searcher (capture at or before the instant; the CDX `to=` bound is inclusive of the whole day, so the capture timestamp is compared, not the query); `augur backtest` with the clock pinned to each open date; the three-arm experiment (no retrieval, as of open, as of today) on the same questions, with the prediction above; a bounded research loop in the researcher (search, read, write down a belief and what is unknown, choose the next query, stop after a fixed number of steps or the question's deadline), measured against the one-pass brief on the same backtest with its cost and latency (direction of 2026-11-20); in `augur standings`, every template bot by model, the agent-against-template difference for every model pair, and a proposed floor re-based on the latest round (a model is admitted only if its template's average is at or above 0) with the worst-case cost of a 60-question round on each admitted route, for the maintainer to approve; an LLM judge using the published 0 to 4 leakage rubric on admitted sources, with a hand-labelled sample to check the judge. Every finding is labelled with its model. Done when `tests/test_leakage.py` passes on the committed backtest ledger and fails on a planted violation of each kind (late source, undated source, model too new), RESULTS.md holds the three arms with paired intervals, the residual leak rate and the judge's agreement with the hand labels, and the published 0.242 to 0.108 gap is shown beside mine with the protocol differences stated. (Amended 2026-11-20: scoring the judge's 40-source sample by hand needs a person, which the build environment does not have. The blind sheet and a checked step that installs the filled labels are built and tested; RESULTS.md reports the judge against a provisional second-model rating, labelled as such, P9 reads "not yet tested" until the hand labels are installed, and the exact steps are under To measure.)
- [x] M7: The fleet: research depth, head count, model mix and aggregation (Q3) — the orchestrator: several research agents (query planning, sub-questions, a second pass that looks for what would change the answer), forecaster prompt variants, token-bucket limits per provider and a per-question budget, with a concurrency test on a fake provider that proves limits hold under load and a failed member does not sink the question; then the ablation on the M6 backtest and, for the factors M5 did not settle, on the replay evaluation: research depth (none, one pass, two passes with sub-questions) and number of forecasters (1, 3, 5, 9), one factor at a time. Then aggregation rules (median, trimmed mean, mean of log-odds, extremized log-odds with a fixed factor) for all question types; mixed-model fleets from the hosted models the probe found, or two local models without a token; a simulation that plants a known improvement in resampled backtest scores and reports how often each n detects it. Done when RESULTS.md holds the ablation, aggregation and model-mix tables on the same questions with paired intervals, cost and latency per variant and every row labelled by model; the power curve (questions needed to detect 2, 5 and 10 head-to-head points, and a 0.01 Brier difference, set beside FutureSearch's reported 0.010 ± 0.003 at n = 1,810); Q3's reconciled prediction answered; the live default changed only under the rule stated in this file (a variant replaces the default only if its interval against the default excludes 0, or it is no worse and cheaper); throughput under the limits measured; and a plain statement of which differences this backtest cannot resolve.
- [x] M8: Calibration learned from resolved history (Q4) — the calibrator interface, contract tests and reference oracle; a time-ordered harness in which each test question is calibrated only with questions that resolved before it opened (a test fails otherwise); reliability diagrams, calibration error and sharpness; raw against fixed extremizing, Platt and isotonic on the backtest and on the live ledger's resolved questions. Done when RESULTS.md holds the diagram and the table with intervals, the prediction about data size is answered with a learning curve (score against number of resolutions used to fit), and the live calibrator is chosen under the same replacement rule as M7.
- [x] M9: Does the fleet know when it does not know? (Q6) — disagreement measures (spread of log-odds across forecasters, across models, across research passes); AUROC of each against the final forecast's error on the backtest; shrink-toward-prior and skip policies simulated in tournament units; then the live test, pre-registered here before it starts: questions split by question id parity, the policy applied to one half, analysed after a fixed number of resolutions. Done when RESULTS.md holds the AUROC table, the simulated and live score changes with intervals, the pre-registered block byte for byte, and the verdict (adopted, rejected, or not resolvable at this n with the count needed).
- [x] M10: Release readiness and the final standing (Q5, final) — the schedule at full cadence for Spring 2027 and the standings re-read each round; the ForecastBench same-question backtest row; the Frontier table re-verified at its sources and updated with any Summer or Fall 2026 results published since; packaging as `augur-forecast` with a clean-environment install check, `release.yml` guarded by tags and trusted publishing, RELEASE.md, a Dockerfile for running the bot outside Actions, the README complete (what and why, demo with capture instructions, quickstart, architecture diagram, decisions and trade-offs, results table, roadmap), RESULTS.md complete with every number's method, cost and raw output and a "To measure" section for anything unrun, the season's final rank and any prize recorded, and a short published postmortem of the season (what carried the score, what leakage was worth), as committed on Metaculus's credits form. Done when a fresh clone runs the README quickstart as a dry run with a local model, `make check`, `make eval` and `make results` are green and byte-stable, the release workflow dry-runs, and every claim in the README traces to RESULTS.md.
- [x] M11: The unattended shadow round and the rule that decides the floor (Q1) — the rule's exact text, its proxy and its candidate committed in this file before the 2026-11-30 round opens; a shadow mode on the schedule behind its own repository variable (`AUGUR_SHADOW`), separate from `AUGUR_SUBMIT`: no `--submit` on any path, the free nemotron route, `scripts/poll.py` deciding `has_work` against the posts the shadow ledger on the `ledger` branch already holds (standard library only), `augur baseline` on the same model in the same job with the `baseline` extra installed, the ledger pushed after Augur's forecasts and again after the template's so a timeout loses neither, MiniBench first and the FutureEval project with whatever of the day's free calls remain; `augur floor --round SLUG --ledger L`, which applies the rule from the ledger and a standings snapshot and prints admitted, not admitted or not yet decidable with the head-to-head, the implied peer score, both intervals, n and the measured paired spread; `augur resolve --manual-file F` (post, value, evidence URL), refusing a partial round. Done when a fake-server test proves a second tick skips every question the shadow ledger holds with no model call and that shadow mode can never produce `--submit`; the workflow runs two consecutive ticks under `act` (the first leaves Augur and template rows, the second skips them) inside the job's timeout, with the same check on GitHub against the bot-testing-area listed for the maintainer if no credentials are present; the calls per question and the minutes per run are measured and stated beside the free allowance; RESULTS.md carries the rule byte for byte as this file has it; the pull request names every repository variable the shadow schedule needs (and never sets `AUGUR_SUBMIT`); the milestone is merged to `main` before the 2026-11-30 round opens, since a rule or a schedule that lands after the round's first question cannot test it; and the round itself, its resolution and the verdict are recorded when they exist, or under To measure with the exact commands until then.
- [x] M12: A forecast with no model in it, and one registered blend — predictions and the single primary candidate committed first; the statistical arm (`augur/statarm.py`): the price as of the cutoff where the markets searcher reads one, the walk-forward per-source base rate on other binary questions, and for numeric and discrete questions about a quoted series the last value plus the empirical distribution of the series' own past same-horizon changes through `augur/distributions.py`, from a free keyless dated source verified first (each value written to the ledger as a dated source, so the leakage gate covers it), abstaining wherever no series is found (if no such source verifies, the numeric rule abstains everywhere and RESULTS.md says so; the binary arm still ships); the primary candidate (one-third Augur, two-thirds arm, only where the arm has a price or a series) and the base-rate blend as a reported arm; the arm and both blends in M8's walk-forward harness on C4 with no model call, by source, with paired intervals, re-checked by `make eval`; `stat` and `blend` reference rows written by the shadow job before each question closes, and `augur floor --candidate blend`. Done when RESULTS.md holds the C4 table with each hypothesis marked held or failed, the series rule's coverage on a real round's question list, and the live comparison (or its To measure entry with the command), and a fake-server test proves a series value dated after the cutoff is refused.
- [x] M13: Dated news in the backtest: is the limit the evidence or the model? (Q2, Q3) — predictions committed first; the Frontier section corrected at its sources (Fall FutureEval's current count and leader, BLF as two tranches with its model-dependent loop, Hindcast, Zhang and Stadie; the Copier Line still marked not re-read) and `augur standings` printing the same-model agent-against-template pairs for the FutureEval project as well as finalized MiniBench rounds (at least 30 questions, both intervals), rendered in RESULTS.md by `make results`; a `gdelt` searcher for backtests (DOC 2.0 `artlist` with `enddatetime` at the cutoff, one request every 5 seconds with backoff, every response cached, no assumption about how far back it searches) whose article text comes only from a Wayback capture at or before the cutoff; arm G on M6's fixed 64 questions with the shared query plan, the same free model and three draws, through `make backtest-q2`; the leakage judge on the new sources. Done when RESULTS.md holds, from `make eval`, the share of questions that gained a news source dated in the 30 days before open, sources admitted per question before and after, G minus O and G minus N (paired Brier, interval, detectable effect) split into priced and unpriced questions, the judge's rate on news sources, and the result beside Hindcast, AIA and El Lahib et al. with the verdict (moved, not the limit, or unresolved with the n needed from M7's power curve); `tests/test_leakage.py` passes on the new ledger and a fake-server test proves an article seen or captured after the cutoff is refused.
- [x] M14: The pooled Q1 analysis, registered before the round opens — the registration committed in this file before the 2026-11-30 round's first question: one primary quantity (Augur's aggregate against the shadow template, pooled over the 2026-11-30 and 2026-12-14 rounds and the FutureEval shadow questions), the registered blend as secondary, one fixed analysis date, clustering by opening day with the cluster count printed and the question-level interval beside it below eight clusters, the selection of scored questions stated, and the n for +2 and +5 points at the assumed 32-point spread, recomputed once from the measured one; `augur floor --pooled` over several rounds' snapshots, which prints the pooled head-to-head, its interval, n, clusters, spread and per-round coverage and can never print a floor verdict; a seeded, labelled synthetic table of how often the one-round rule admits a no-lead candidate when re-read after one to four rounds, cumulatively and round by round; the first two-tick check on GitHub and the measured chain spacing read from the `ledger` branch if it exists, with the chain fixed first if it does not hold its spacing; the pooled report printed beside each round's `augur floor --candidate blend` line, `augur score L --mode live --cluster week`, the public nemotron template's score and the outside agent-minus-template gaps, labelled an unsubmitted shadow comparison on a below-floor model. Done when the registration was pushed to the public `origin` before the round's first question opened (GitHub's push time recorded) and the floor rule's block is byte-identical; a test proves the pooled report cannot emit an admission and that its clustering matches a hand-computed case; RESULTS.md holds the registration, the sample-size table, the synthetic table (re-checked by `make eval`) and each hypothesis marked held, failed or not yet readable; and the pooled result, the GitHub check and the chain spacing are recorded when they exist, or under To measure with the exact commands.
- [x] M15: ForecastBench's dataset half with no model — predictions committed first; a loader for dataset questions (single-series form, sets 2026-07-05 to 2026-09-27, resolved horizons, everything else counted as out of scope); the arms always 50%, the source's walk-forward base rate (outcomes dated before the due date only, 50% until 20 exist) and, on yfinance, the series arm (the share of the ticker's past same-horizon changes that were positive, closes dated at or before the freeze instant and written to the ledger first, shrunk toward the base rate with a registered weight); DBnomics, FRED, Wikipedia and ACLED on the base rate only unless a keyless endpoint with vintages verifies; `scripts/extract_forecast_sets.py` extended to the dataset instances with a small committed extract; `augur fbcompare` scoring each arm on the same instances as Naive Forecaster (primary), Imputed Forecaster, the top two entries and, where present, "stat-v1" and "undertow-mix". Done when RESULTS.md holds, from `make eval` with no model call, Brier by source and pooled for every arm and comparator, paired differences with intervals clustered by series and by resolution date and both cluster counts, coverage by source, each hypothesis marked held or failed, and the row labelled a backtest, not a Brier Index; `tests/test_leakage.py` passes on the new ledger and a fake-server test proves a close dated after the freeze instant is refused.
- [x] M16: A newer free reader on the same questions — the route rule and predictions committed before any call (the newer route becomes the Spring 2027 default only if the pooled paired interval excludes 0 in its favour, or its Brier difference's upper end is below +0.01 and its median latency is no higher; otherwise the default stays); `make backtest-reader`: `nvidia/nemotron-3.5-super-vl:free` and the current route, one draw, no retrieval, on the market questions of the ForecastBench sets that froze after 2026-10-15 (2026-11-08 and 2026-11-22; the 2026-10-25 set froze on 2026-10-09 and is excluded), forecast before their resolution sets are published, resumable, scored per set as its resolutions appear and analysed once on the registered date; a reported live arm from the 2026-12-14 round, three draws on the newer route from the brief and sources Augur's draws saw in the tick, written as a reference row after Augur, the template, `stat` and `blend`, only within what the day's free calls leave, behind its own repository variable and never the floor's candidate. Done when a fake-server test proves the arm is served last, makes no call once the day's budget is spent, reuses the tick's brief byte for byte and cannot become the floor's candidate; the release gate refuses either model on a set posed before its listing; both routes' forecasts on both qualifying sets are in a committed ledger dated before the set's resolution file was published; RESULTS.md holds the paired Brier difference on every qualifying set resolved by the merge with its interval, n and detectable effect (or states that none had resolved), calls and latency per route, the verdict under the registered rule (switched, kept or not decidable with the n needed), and the remaining sets and the live comparison under To measure with their commands; the pull request names the repository variable.
- [x] M17: The shadow round on by default (Q1) — the tournament workflow computes one mode per run (`shadow`, `forecast` or `off`) in the poll job and every later job reads it; on scheduled and chained ticks on `main` the mode is `shadow` for MiniBench whenever `METACULUS_TOKEN` and `OPENROUTER_API_KEY` are present and `AUGUR_SUBMIT` is not `true` (`AUGUR_SHADOW=false` or `AUGUR_SCHEDULE=off` turn it off; a missing secret is checked in a step, logs which one and exits 0); the 30-minute chain on by default in shadow mode on a public repository, never following a poll that reported a missing secret or an off schedule; every refusal of `--submit` in shadow mode kept, the forecast job's own `AUGUR_SUBMIT` check kept, `AUGUR_SHADOW_READER` still opt-in; the floor rule's block, `m14-registration` and `m16-registration` byte-identical. Done when the fake-server test covers the new default (with every variable unset no path can post, and a second tick skips what the shadow ledger holds); the workflow runs two consecutive default ticks under `act` with no variable set, and one with a secret missing that exits 0 and dispatches nothing; the pull request is merged before the 2026-11-30 round's first question and states that no repository variable is needed (and that `AUGUR_SUBMIT` must never be set); and RESULTS.md records, from the public `ledger` branch only (`scripts/shadow_fetch.sh`), the first two ticks on GitHub, the chain spacing (`python3 scripts/chain_spacing.py`), per day of the round the questions opened against the questions holding Augur, template, `stat` and `blend` rows, and after resolution `augur floor --round R --ledger L --candidate blend`, each when it exists and until then under To measure with its exact command; if the round is missed, the cause and the count.
- [x] M18: A day-of-year arm for temperature series, judged on outcomes that do not exist yet — the registration committed and pushed before any resolution dated after 2026-11-27 is fetched: arm S (the Laplace-smoothed share of earlier years in which the station's value within 3 days of the resolution day-of-year exceeded its value within 3 days of the freeze day-of-year), arm S′ (the share of past observations within 10 days of the resolution day-of-year above the freeze value), the control K (the sign of the station-pooled climatological change, as 0.9 or 0.1), S − K as the primary difference, the confirmatory set (the Meteo-France instances of the 2026 sets resolving from 2026-11-28 to 2027-01-11, read once on 2027-01-11, unpublished resolutions counted and left out), its strata and its clustering by (set, horizon) with the question-level interval beside it below eight clusters; a DBnomics series source for backtests (keyless v22 API; S and S′ read windows in earlier years only, every observation dated a day after its period, refused unless that date is at or before the freeze instant, and admitted through the leakage gate into a committed ledger; resumable); the extract extended to the 2026-10-11 and 2026-10-25 sets (ECB series only: M15's arms as registered, out-of-scope forms counted) and to the confirmatory instances as they resolve; S, S′ and K in `augur fbcompare` beside A, B, the Naive Forecaster, "stat-v1", "hybrid ensemble 1" and "model-4" on the same instances, pooled and DBnomics alone, with BLF's 59.1 against 50.0 quoted as a different sample and metric. Done when RESULTS.md holds, from `make eval` with no model call, the corpus row labelled a replication of a seen result (799 instances, by horizon, the 7-day stratum's loss to a coin stated), the two later sets' row, every confirmatory instance resolved by the merge as a progress reading with each hypothesis marked held, failed or not yet readable, and the 2027-01-11 reading under To measure with its command; `tests/test_leakage.py` passes on the new ledger and a fake-server test proves an observation dated after the freeze instant is refused; the pooled B-with-S gate against "stat-v1" is stated with its n and marked.
- [x] M19: What reading early costs — predictions committed first; `augur earlyread [--check]`: on C4's walk-forward instances, each set's questions ordered by when the outcome became public (`data/calibration/m8-resolution-times.json`; undated markets counted and left out), and at 10%, 25%, 50% and 75% resolved the yes share, Augur's Brier and the paired difference against the walk-forward base rate with its bootstrap interval, each against the full set's value; written to `data/earlyread/m19-c4.json`, rendered by `make results` and re-run by `make eval`; no model call. Done when RESULTS.md holds the table by fraction resolved, per set and pooled, how often the early interval covers the final value beside its nominal 90%, each hypothesis marked held or failed, and one sentence on every progress reading (M16's, and M14's and M18's when they exist) giving the fraction resolved it was read at and the measured early-read gap at that fraction; no registration block changes.
- [x] M20: The 2026-11-30 shadow round, read from outside by one command (Q1) — P70 to P72 committed and pushed first; `augur shadowread --round SLUG --branch DIR --runs RUNS.json --json data/shadow/SLUG.json [--check]` and `make shadow-read ROUND=...`, from the public `ledger` branch and the paged public Actions runs list only: the first two ticks whose `shadow` job wrote an export (the second holding none of the first's questions), the chain spacing since M17's merge (all gaps, and the gaps after a tick that forecast), per UTC day the questions opened against the questions holding Augur, template, `stat` and `blend` rows, the cause of each question without all four from `question_outcomes`, the leakage scan and the count of rows that are not dry runs; a generated RESULTS.md block from the snapshot in place of M17's stale schedule paragraph, re-checked by `make eval` against the committed copy of its inputs; a failing `shadow` job or a day behind diagnosed from the job's public steps and fixed in a small pull request the same day, with no rule or registration touched. Done when a fixture-branch test covers a clean round, a tick cut off by a timeout and a day nothing ran; RESULTS.md holds the real snapshot of the day of the merge (the ticks and the first day's coverage if the round has opened, the idle spacing if not) with P70 to P72 marked held, failed or not yet readable; and the later days, `augur floor --round ROUND --ledger L --candidate blend` after resolution and the round's public nemotron template score are recorded when they exist, or under To measure with the one command that re-reads them.
- [x] M21: One rate per question template, pinned on outcomes that do not exist yet — the registration (the template patterns, arm T, T0, the composite X, the prospective sets, the gate and the predictions) committed and pushed before any resolution dated after 2026-11-28 and before any later question set is fetched; `scripts/extract_dataset_questions.py` writing a template key per question from the raw text; arm T in `augur/fbdataset.py` (the Laplace-smoothed walk-forward yes share per template under M15's known-outcome rule, from 20 outcomes, else C, else B) and X (S on Meteo-France temperatures, T where reached, B otherwise), with B, C, P65 and P66 printed as registered; a manifest of every pinned forecast with its template, history count and SHA-256, computed only from files committed before 2026-11-29 and question sets: the 300 Wikipedia instances resolving 2026-11-29 to 2027-01-11, every ACLED and ECB instance resolving 2026-11-30 to 2027-01-11, and the other dataset instances of the 2026-11-08 and 2026-11-22 sets in that window (the two-ticker and `serpapi` templates at 0.5, counted; the 2026-11-08 set's published 7-day instances left out); `make resolve-composite`, which re-cuts the outcomes, refuses a changed manifest and reads the predictions once on 2027-01-11 (earlier: a progress reading with the fraction resolved), beside the Naive Forecaster, the Imputed Forecaster and every named entry that published on the same pinned instances. Done when RESULTS.md holds, from `make eval` with no model call, the corpus table labelled a replication of seen data (T against B and C by template, X against "stat-v1", "hybrid ensemble 1" and "model-4" on the same instances, intervals clustered by series), the manifest's counts by template and by fallback, every prediction marked not yet readable or as a progress reading, the gate (X − "stat-v1" on the pinned instances it published, at least P65's 248) stated as deciding only a blend of Augur with X, and the 2027-01-11 reading under To measure with its command; a test proves the pin reads no outcome dated on or after an instance's freeze and that a manifest edited after the pin is refused.
- [x] M22: Fall FutureEval in the shadow, read per day (Q1) — predictions committed before the first FutureEval export exists; a fake-server test of a whole tick with open questions in both projects (every MiniBench question served first, the tick inside `AUGUR_SHADOW_DAILY_CALLS`, nothing posted, a second tick skipping what the first holds), with the poll's order unchanged; `augur shadowread --round fall-futureeval-2026` and `augur floor --by-day` for a round that is not MiniBench (no P70 to P72, the per-day table from the first tick that polled FutureEval, earlier questions on one line, each miss's cause, the day's calls by project, the round's public free-model template score from the snapshot, never a floor verdict); a FutureEval snapshot with `opens_at`. Done when the test passes; a fixture-branch test covers a FutureEval round with questions before and after the switch; RESULTS.md holds the reading of the day of the merge from `make shadow-read ROUND=fall-futureeval-2026` (the per-day coverage if the maintainer has set `AUGUR_SCHEDULE=all`, the idle reading and the exact command under To measure if not) with each prediction marked held, failed or not yet readable; `m14-registration` and `m20-registration` are byte-identical; and the pull request names the repository variable.
- [x] M23: Can a market price two weeks on stand in for the outcome? — the registration committed first (the pairs, the endpoints, the hypotheses, what the scratch run on M16's set showed, and the refusal below); `augur backtest prices ... --at-days 14` recording each C4 Polymarket and Manifold instance's price as of freeze + 14 days as a dated quote in its own ledger, no model call, resumable; `augur surrogate [--check]` scoring each price-blind recorded pair (Augur's raw forecast against the walk-forward base rate on C4; C2's head-count and research-depth arms where no recorded source is a market source) against the later price and against the outcome on the instances unresolved at freeze + 14 days, clustered by market, with the price-as-source arm as a reported control; the command refuses the ledgers of M14, M16, M18 and M21 before 2027-01-11. Done when RESULTS.md holds, from `make eval`, each pair's difference under both endpoints with intervals, the interval of their gap, the ratio of per-question SDs, the n each endpoint needs for 0.01 Brier, the days saved, the instances left out by reason, and each hypothesis marked held or failed; `tests/test_leakage.py` passes on the new ledger; a test proves the refusal and that a price dated after freeze + 14 days is not read.
- [x] M24: A numeric anchor from the series a question resolves on — not started before every question of the MiniBench round that follows `minibench-2026-11-16` has closed with its shadow forecasts recorded (`make shadow-read`); the registration committed first with the hashed title registry (Yahoo closes, ALFRED vintages, and at most three counter families recurring in at least three of the 97 titles, each one page read through Wayback captures dated at or before the open; every other title counted as unreached by class); the `anchor` arm (the last value dated at or before the open plus the series' own same-horizon changes on the 201-point CDF, at least 2% outside each open bound, no tail widening, abstaining below a fixed history), credited to nostreambot in NOTICE and the README; `augur anchor [--check]` in `make eval`: reach on the 97 numeric and discrete questions of the 2026-10-19, 11-02 and 11-16 rounds labelled in-sample, and on reached questions whose outcome the source publishes the baseline score against a uniform CDF and the share inside the 10% to 90% band, labelled descriptive; an `anchor` reference row in shadow ticks, written after the tick's other rows are pushed and under a time cap, never read by Augur, `stat` or `blend`. Done when a fake-server test proves a value dated after the open is refused, that the row is written last and that a slow source cannot delay or remove another row; `tests/test_leakage.py` passes on the anchor's ledger; RESULTS.md holds the reach table by class, the scored table with its n, each hypothesis marked, and under To measure the reach on the 2026-12-14 round from the frozen registry and the `anchor` row against the shadow template's CDF there, each with its command; the floor rule and every registration block are byte-identical.
- [x] M25: The resolution file's skeleton, and the first floor verdict (Q1) — the hypotheses committed before any outcome of the 2026-11-30 round is read; `augur resolve --skeleton --standings S --ledger L --out F` (one line per question of the snapshot with the resolution text and source the shadow ledger recorded, value and evidence pre-filled only where M24's registry reads the outcome from the source itself, every other line empty); `augur floor`, `augur resolve` and `augur shadowread` accepting the round's snapshot under its dated name while its slug is still `minibench`, with the floor rule's block and code path byte-identical. Done when a test proves the skeleton holds every question of a fixture round, that a pre-filled value dated outside the question's resolution day is not written, that `--manual-file` still refuses a line without evidence and a partial round, and that a snapshot of another round is still refused; RESULTS.md holds, from the public `ledger` branch only, the counts of lines filled by the code, by hand from the question's own page and left open, and `augur floor --round minibench-2026-11-30` for `--candidate augur` and `--candidate blend` beside the round's public `metac-nemotron-3-ultra+asknews` score with each hypothesis marked held, failed or not yet readable (the verdict whichever way it falls, or under To measure with its commands if an outcome could not be read from its source); and the README's "Next decision" row states the outcome and whether 2026-12-14 is a shadow round.
- [x] M26: Three registered arms for ForecastBench's tournament (Q5) — the registration (the three arms, the fallback, the call cap and cutoff, the predictions) committed and pushed before the 2026-12-20 question set exists; `augur fbsubmit --question-set F --arm 1|2|3 --out DIR [--check]`: arm 1 with no model (the set's freeze value on market questions, M21's composite X on dataset questions at every resolution date), arm 2 with one draw of the free route blended one-third on market questions, arm 3 with the equal-weight log-odds mean of the two free routes in the model's place; a validator of ForecastBench's file format and of the share of each half covered; nothing uploaded by the build. Done when the validator runs in `make check` on a fixture and refuses a missing id, a missing resolution date and a forecast outside [0, 1]; arm 1's file for the published 2026-12-06 set is committed and re-checked by `make eval` with no resolution file fetched; RESULTS.md holds arm 1 on the resolved corpus sets beside "stat-v1", "statistical-v1", the Imputed and the Naive Forecaster on the same instances with intervals, labelled seen data, the timed dry run of arms 2 and 3 on a fixed 40-question sample (minutes, calls, the share of draws returned in time, the projection for the whole set), each hypothesis marked, and the organiser's Brier Index under To measure; RELEASE.md lists the maintainer's registration and upload steps for 2026-12-20 and 2027-01-03; a test proves a run never reads a resolution set and never changes a shadow row.
- [x] M27: Does the two-week price order a whole leaderboard? And the first port on an open set — the registration committed first (the pairs, the thresholds, the groups, what the count of matched instances showed); `augur surrogate --entrants [--check]`: every ForecastBench entrant's published, non-imputed forecasts (M10's extract) scored against the outcome and against the market's price 14 days after the freeze on M23's eligible instances, ranks within each set, pairs of entrants with at least 30 shared instances, intervals by bootstrap over markets, entrants shown the freeze price reported apart, and a day-0 stand-in (the leave-one-out entrant median) as the control. Done when RESULTS.md holds, from `make eval` with no model call, the share of pairs the two endpoints order alike above and below a 0.02 Brier outcome difference by set and group with the pair counts, the rank correlation per set, the rank shift of the entrants shown the price, Augur's rank under both endpoints, each hypothesis marked held or failed, and one sentence saying whether a port run on an open question set may be read at 14 days; a test proves the refusal of the M14, M16, M18 and M21 ledgers still holds, that an imputed forecast is never scored and that a price is scored only against its own set's forecasts; and the first port (nostreambot's diverse briefings against the default, 60 seeded market questions of the first ForecastBench set released after the registration, behind a flag, never uploaded and never a shadow contestant) is registered with its endpoint and rule before that set exists, both arms are recorded in a committed ledger that `tests/test_leakage.py` scans, and its reading is under To measure with its command and date.

**Plan changes, 2026-11-22 (M8, decided while building it).**

- *The backtest corpus is ForecastBench, nine sets, no retrieval.* A
  time-ordered fit needs questions that opened on different days; the
  committed corpora each opened on one day, past Metaculus tournaments
  show a bot token no resolutions (M6), and a with-research run of nine
  sets is about 4,000 calls. One draw a question kept the eight new sets
  inside one day's free allowance (802 of 1,000 calls).
- *The sets ran as eight processes, one per set, each with its own
  ledger*, merged afterwards with `augur ledger import`: the backtest runs
  questions one at a time, and its pinned clock is shared, so running
  questions concurrently inside one process would need a clock per
  question.
- *An outcome's date is evidence from the market, not ForecastBench's
  resolution date*, which is often the close. A review found the first
  reading's fits had seen outcomes not yet public; the market APIs'
  resolution times are committed and the harness uses the later date, as
  sources are admitted on evidence for their date.
- *Calibration is per model.* The live map carries the name of the model
  it was fitted on and leaves every other model's forecasts raw, rather
  than one map for the bot: a map fitted on a free model's history says
  nothing about a frontier model's forecasts.
- *The calibrators ship with simple, correct fits* (gradient descent for
  Platt, a restarting pool-adjacent-violators scan for isotonic), checked
  against an independent reference in the tests, with two strict expected
  failures that a second-order Platt fit and a one-pass isotonic fit
  would pass. Neither changes a reported number at C4's size.

**Plan changes, 2026-11-21 (M7, decided while building it).**

- *The ablation runs on 40 questions, not the full sample.* One key gives
  1,000 free requests a day; nine draws, the second pass and a second
  model on all 64 would need about 1,000 calls. The 40 are M6's loop
  sample, so the loop sits beside every M7 arm on the same questions.
- *Head count and model mix reuse the recorded research.* New draws are
  made on M6's one-pass briefs, rebuilt from the ledger and checked against
  the recorded request hash before any call (40 of 40 matched), so a
  forecaster comparison carries no research noise.
- *Prompt variants are built, not ablated.* The stances (outside view,
  inside view, sceptic) are a setting with tests; measuring them is a
  fifth factor the day's allowance did not cover. It is under To measure.
- *The replay evaluation on live questions (C3) still has nothing to
  replay*: no live question with research has resolved, so every Q3
  factor is measured on the backtest only.
- *A question's own cost cap now fails only that question.* With questions
  in parallel, the shared error would have stopped every later question.
- *Mixed fleets are per-member chains*, so the floor and the release gate
  judge each member's model; a below-tier member in a scored run is
  refused and the rest still forecast.

**Plan changes, 2026-11-19 (M4, decided while building it).**

- *A bot token sees no resolution.* On 80 resolved posts across two
  MiniBench rounds, Fall 2026 and Spring 2026, the API returned
  `resolution: null`, empty aggregations and no score for this account
  (`scripts/resolution_visibility.py`). So "checked against Metaculus's own
  score for a resolved question of each type" became: checked against
  Metaculus's own scoring code, `score_math.py` at a pinned commit, run on
  fixed cases of every type (`tests/test_score_vectors.py`). `augur resolve`
  counts hidden questions as hidden and also takes a resolution read by hand
  (`--manual ... --evidence`). The API check stays under To measure.
- *That check found a bug:* Augur split the 0.05 tail mass between two open
  bounds; Metaculus gives each open tail 0.05.
- *The ForecastBench number uses one draw, not five.* On a 4-core CPU,
  concurrency does not raise `qwen2.5:7b`'s throughput, and five draws on
  139 questions would take about 15 hours (five times the 3.1 h one draw took). Market questions only (dataset
  questions ask about several horizons at once; the loader grows in M6),
  from the 2026-05-24 set: 139 of 500 resolved to 0 or 1.
- *The shadow template is the real `TemplateBot`* (forecasting-tools 0.3.7)
  with every role on Augur's first forecast route; left unset, its roles
  default to paid models. Its first run had no AskNews keys, so no research.
- *Reference forecasts pool across ledgers* by question id, so the template
  can keep its own ledger.
- *MiniBench's community prediction is the bots' own aggregate*
  (`include_bots_in_aggregates`), and the leaderboard ranks three of them;
  it is reported as that, not as the human Community Prediction.
- *Not done:* the first scheduled runs on `main` could not be read (private
  repository, no credentials here); the commands are under To measure.

**Plan changes, 2026-11-18 (M3, decided while building it).**

- *Half of MiniBench is not binary.* The window measurement found 451 of 954
  questions over 16 rounds were numeric, discrete or multiple choice, so
  every type had to ship before the first live round, not after it.
- *Members combine per type*: the median (binary), the per-option median
  renormalised (multiple choice) and the mean of the members' CDFs (numeric,
  discrete). The mixture is valid by construction and keeps disagreement as
  spread; M7 compares it with the median of each percentile.
- *One token budget, 4,000, for every forecast.* Free reasoning models ran
  out at 1,500 on 5 of 25 non-binary draws and 3 of 5 binary ones on a live
  MiniBench question, and still emptied 5 of 30 calls at 2,500.
- *Deadlines are per question*, from each close, never past the run's own
  deadline, and a question too close to its close is *missed*, not started.
  Every question a run saw leaves a `question_outcomes` row (schema 4), so
  M4 can explain each missed question from the ledger.
- *The frontier tier was reviewed* against the hosted list, under a
  stated rule (an outside forecasting result must name the model): GPT-5.4
  and Claude Opus 5 were admitted and the rest of the newer hosted models
  listed but not admitted; the tier is now `frontier-2026-11b`.
- *Reasoning effort is per route* (`@high` on a route), recorded on every
  call and probe (schema 3).
- *GitHub's cron delay was measured on public repositories*, not on this
  one: it is private and no session can push to it, so its own scheduled
  runs are first measured from the `ledger` branch in M4. The measurement
  found the scheduler drops most short-interval ticks there (5% of ticks ran
  for crons every 20 minutes or less), so the workflow gained a fallback
  trigger: a self-dispatch chain (`AUGUR_CHAIN_MINUTES`), on once public.
  The cadence while private is every 90 minutes (99.25% of 3-hour windows in
  simulation, about 979 billed minutes a month).
- *Not done:* no MiniBench submission. No billed model was called (the only
  key reports a $1 limit that may not be the sponsorship), so the floor
  refused, as designed. The command is under To measure.

**Plan changes, 2026-11-18 (M2, decided while building it).**

- *Unpriced models are refused, not priced high.* M1 priced an unknown hosted
  model above frontier rates so the caps would bind; with OpenRouter's list,
  that rule would charge every free model $15/$75 per million. A model on a
  billing host with no listed price is now not called (`unpriced` in the
  ledger); free hosts and `:free` models cost $0.
- *The floor holds at three points.* `--submit` to a scored tournament
  refuses before any call unless the first forecast model is in the tier;
  the router never falls past the tier in a scored run (the question is
  skipped and the refusal is a ledger row); and the runner checks the routes
  that actually answered before posting. `augur ledger check` scans for it.
- *Tier names are matched as hosts spell them.* M1's rule matched 4 of the
  11 tier names on OpenRouter (no Claude model, written with dots there);
  dots and dashes now read alike (9 of 11), and only on hosts that serve
  these models, which closes M1's known problem of keying on the provider's
  name. The tier itself was not changed; it predates the newest models, and
  reviewing it is the maintainer's call (RELEASE.md).
- *Ollama keeps its native API* rather than its OpenAI-compatible `/v1`,
  which cannot set the context window per request (the truncation found in
  M1); a custom endpoint can still point at `/v1`.
- *`--reforecast`*, for the bot-testing-area only: its one binary question
  was forecast in M1, so a live check of the new model path had nothing to
  forecast.
- *Token budgets* rose (planner 600, brief 1,000, forecasters 1,500) after
  the first live run on a free reasoning model returned no plan and cut two
  of five forecasts off before their probability line.
- *Not done:* no frontier or billed model was called, because the only key
  available reports a $1 limit that may not be the sponsorship; Groq,
  Gemini and GitHub Models were not exercised (no keys). Both are under To
  measure in RESULTS.md. The release steps for going public are in
  RELEASE.md.

**Plan changes, 2026-11-18 (directions received during M1).** A milestone was
inserted before the live round for model access (M2), because the sponsored
proxy is gone and the credits arrive as an OpenRouter key. The old M2 was
split: what a live round needs is M3, and the shadow template and the
ForecastBench number joined scoring in M4 (with Q5's first reading from the
old M8). The market and community-prior searcher and a replay evaluation on
the hosted models were added as M5, ahead of the Wayback backtest, because
the Frontier table's strongest signals are a frontier final model and
checking similar markets (corrected in M3: the r = 0.42 is GPT-5.4 as the
final model; a frontier final model in general is +0.20). The two Q3 milestones (old M5 and M6) were merged
into M7 to keep ten. The submit floor was built in M1, so M1 finished
without a MiniBench submission.
