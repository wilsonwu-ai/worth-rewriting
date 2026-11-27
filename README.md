# worth-rewriting

Before you rewrite slow code in a faster language, see how much faster the whole program can get, then check what the rewrite really delivered.

![License: MIT](https://img.shields.io/badge/license-MIT-0A2942) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-0A2942) ![Dependencies: none](https://img.shields.io/badge/dependencies-none-0A2942)

![Flow from profiling your own script, to a forecast with a verdict shown before any code changes, to a brief for a coding agent, to a check that compares old and new and prints the measured gain next to the forecast](docs/diagram.svg)

## S: Situation

Picture a store with one slow checkout lane and a long line. Making that lane ten times faster only helps if most of the waiting happens there. Repainting the whole store would not shorten the line at all.

Code works the same way. Engineers now hand a slow function to a coding agent and ask for a rewrite in Rust or C. The rewrite takes real effort, and the program gets faster only by the share of time that function holds. This is Amdahl's law: if a function is 20% of the runtime, the whole program can get at most 1.25 times faster, even if that function took no time at all.

Three other things also shrink the win. Every call from Python into the new language has a price (the boundary cost), so a function called a million times can lose more than it gains. A program that mostly waits on the network, a disk or a sleep does not speed up when its compute gets faster. And an agent that sees every test input can write code that passes those inputs and fails on others.

## T: Task

Picture asking the store for a quote before you knock down a wall, and weighing the same shopper again after the work is done. The quote comes first, and the weighing sits right next to it.

The task is a small command line tool that does exactly that for Python programs. It must time every function in your own script, forecast the whole-program gain (boundary cost included), give a verdict per function, write a brief a coding agent can follow, and after the rewrite check that answers match and print the measured gain next to the forecast. It uses only the Python standard library, makes no network calls, sends no telemetry, and needs no keys. Everything it computes is seeded or derived from your own run, so only the timings change between runs.

## A: Action

Picture a store manager with a stopwatch at every lane. She notes which lanes have shoppers walking and which have shoppers standing still, works out the best possible result before touching anything, then times the old lane and the new lane in alternating turns with one lane measured twice, so a lucky afternoon cannot pass for an improvement.

The same steps, in order:

1. **Profile** (`profiler.py`). Run your script (or `module:function` with arguments) under `cProfile`, the profiler that ships with Python. For each function it keeps calls, own time, time including callees, and the share of the run. It also lists each function's callers, because the person doing the rewrite needs to know who calls the hot function. Giving profiling data a viewer of its own is snakeviz's idea; this one is a terminal table.
2. **Waiting** (`waiting.py`). Time inside `time.sleep`, `select`, socket and lock calls counts as waiting, and the wall clock is compared with the CPU clock. A big gap means the run is mostly waiting. Telling running time from idle time comes from py-spy, and showing wall and CPU time side by side comes from yappi. Like py-spy, the report states its blind spot: only known blocking calls are seen.
3. **Boundary** (`boundary.py`). Time one `labs` call into libc through `ctypes` and subtract a plain Python call. The difference, repeated and taken as a median, is the price of crossing into foreign code on this machine. That price goes into the forecast as a term, not a gate.
4. **Forecast** (`forecast.py`). The ceiling is `1/(1-p)` for a share `p`. The gain at a kernel speedup `s` (how many times faster the rewritten code runs) is `1/((1-p)+p/s)`. Boundary cost adds `calls x cost / total time` to the bottom of that fraction. The ceiling is printed first, as in inference-optimisation-skill, so you see the cap before any code changes. Each function gets a verdict: worth it (adjusted gain at least 1.2x by default), not worth it, or waiting on I/O. The reason for every row stays in the report, including the rejected ones, an idea taken from the same source. When the boundary cost sinks a function, its caller is named as the next candidate, since fast-anything notes that porting the outer loop crosses the boundary once.
5. **Brief** (`brief.py`). Write `REWRITE_BRIEF.md`: the function, its share, calls, callers, argument shapes seen on the first calls (a short `sys.setprofile` hook), the forecast, an equivalence command and a timing gate. It is a numbered procedure, because rust-anything gives coding agents its whole porting workflow on one page. Every fourth sampled call goes to a held-out file that the brief does not show, an idea from fast-anything.
6. **Check** (`check.py`, `inputs.py`, `timing.py`). Old and new run on the recorded inputs, the held-out ones and generated edge cases (empty and shrunk containers, longer ones, zero and negative numbers, negative zero, infinities, not-a-number). The edge-case idea is from fast-anything. Outputs, exception types and the arguments as the call left them must all match, because rust-anything's promise is a rewrite proven to behave the same. Only then does timing start. Rounds are interleaved, with the old code timed twice per round as an A/A control (fast-anything). Two runs of identical code show how far timings drift on their own. Medians are reported, and a gain inside the noise band counts as unproven, following inference-optimisation-skill. The forecast, built from the old function's share and the measured per-call speedup, prints beside the measured whole-program gain.

## R: Result

Picture the manager's notebook after a month: the quote written before the work, the weighing written after, and the two numbers side by side.

The bench forecasts four planted workloads (a hot spot, a flat profile, a mostly waiting one and a chatty one made of many tiny calls), then applies one real plain Python fix to the hot spot and sets the forecast built from its measured kernel speedup next to the measured whole-program gain. The workloads are planted by us, so the verdicts on them are close to true by construction; the comparison for the fix is the informative part.

<!-- RESULT:START -->
| workload | function | rank | own share | ceiling | forecast at 10x, no boundary | forecast at 10x, with boundary | verdict |
|---|---|---|---|---|---|---|---|
| hot spot | `count_pairs` | 1 | 99.6% | 247.96x | 9.65x | 9.65x | worth it |
| flat | `stage_6` | 1 | 10.3% | 1.11x | 1.10x | 1.10x | not worth it |
| waiting | `<built-in method time.sleep>` | 1 | 99.8% | 635.38x | 9.86x | 9.86x | waiting on I/O |
| chatty | `step` | 2 | 44.0% | 1.78x | 1.65x | 0.71x | not worth it |

| old function share | measured kernel speedup | forecast from it | measured whole-program gain | A/A drift | noise band |
|---|---|---|---|---|---|
| 99.6% | 348.76x | 149.42x | 161.36x | 0.4% | 5.0% |

In the hot spot workload, `count_pairs` holds 99.6% of own time, so the ceiling is 247.96x and the forecast at 10x with boundary cost is 9.65x (worth it). In the chatty workload, `step` is called 200000 times at a measured boundary cost of 93.3 ns per call, which moves the forecast at 10x from 1.65x to 0.71x (not worth it). The waiting workload spends 99.8% of profiled time in known blocking calls and its top row gets the verdict waiting on I/O. After a plain Python fix that matched the original on 3 recorded inputs and 22 generated edge cases, the forecast from the measured kernel speedup of 348.76x was 149.42x, and the measured whole-program gain was 161.36x, outside the noise band.

Measured with python3 bench/run_bench.py, Python 3.12.13, arm64.
<!-- RESULT:END -->

## Quickstart

```bash
git clone https://github.com/wilsonwu-ai/worth-rewriting
cd worth-rewriting
python3 -m unittest discover -s tests
python3 bench/run_bench.py

# 1. Forecast first, on a script (a path you give; this one ships in examples/)
python3 -m worth_rewriting forecast examples/hot_script.py

# 2. Write the brief for a coding agent; it also records inputs to replay
python3 -m worth_rewriting brief examples/pairs_program.py

# 3. After a rewrite exists, compare old and new and time the whole program
python3 -m worth_rewriting check pairs_slow:count_pairs pairs_fast:count_pairs \
  --inputs rewrite_brief/visible_inputs.json rewrite_brief/heldout_inputs.json \
  --program examples/pairs_program.py --path examples
```

On your own code, point the same commands at your script, or at `module:function` with its arguments:

```bash
python3 -m worth_rewriting forecast path/to/your_script.py
python3 -m worth_rewriting forecast yourmodule:main 100 --path path/to/folder
python3 -m worth_rewriting profile path/to/your_script.py --top 20
python3 -m worth_rewriting boundary
```

Read the verdict next to the top function. Useful options: `--speedup` (kernel speedup to assume, default 10), `--threshold` (default 1.2), `--basis total` (count a function together with everything it calls), `--boundary-ns` (set the boundary cost by hand instead of measuring it). Arguments for your target that start with a dash need `--` in front of them. `check` exits 0 when outputs match, 1 when they differ, and 2 on an error.

## How it works

| File | What it does |
|---|---|
| `worth_rewriting/profiler.py` | Runs a script or `module:function` under cProfile and aggregates functions, callers and shares |
| `worth_rewriting/waiting.py` | Finds time spent in known blocking calls, and compares wall time with CPU time |
| `worth_rewriting/boundary.py` | Measures one ctypes call into libc minus a plain Python call |
| `worth_rewriting/forecast.py` | Amdahl ceiling, gain, boundary term, required kernel speedup, verdicts |
| `worth_rewriting/report.py` | Plain-text tables for the profile, forecast, waiting and boundary output |
| `worth_rewriting/brief.py` | Argument sampling, held-out split, and the REWRITE_BRIEF.md text |
| `worth_rewriting/inputs.py` | Reads recorded inputs and generates edge cases |
| `worth_rewriting/timing.py` | Interleaved rounds, A/A control, noise band, and swapping a function into a program |
| `worth_rewriting/check.py` | Equivalence gate, timing, and the forecast set beside the measured gain |
| `worth_rewriting/cli.py` | The `profile`, `forecast`, `brief`, `check` and `boundary` subcommands |
| `bench/workloads.py`, `bench/run_bench.py` | Four planted workloads, one plain Python fix, and the printed tables |
| `examples/` | A hot script, and a slow and a fast version of one function with a program that calls it |

## Limits

- The forecast uses a kernel speedup that you choose (10x by default). That is an assumption. `check` is what measures the real one.
- cProfile adds a cost to every call, so a function made of many tiny calls looks heavier than it is, and the forecast leans optimistic there. It sees one process, with no per-thread view.
- The boundary cost is a ctypes call into libc, timed once on this machine. A real binding to a Rust or C library can cost more or less.
- Waiting is recognised from a list of known blocking calls and from the gap between wall and CPU time. A blocking call that is not on the list is not seen.
- The verdict is a forecast. It blocks nothing, and it says nothing about how hard the rewrite is.
- Recorded inputs keep only plain JSON values (numbers, strings, lists, dictionaries with string keys). Other arguments are described by type and size but cannot be replayed. Keyword-only parameters are not recorded.
- Edge cases and held-out inputs make a wrong rewrite more likely to be caught. They do not prove equivalence. The brief asks the author not to open the held-out file; nothing enforces that.
- Per-call timing uses the recorded inputs, which may not look like every call the program makes. Whole-program timing swaps the new function into every module namespace that holds the old one, so functions captured some other way (inside closures or class bodies) are not swapped.
- A gain within the noise band is reported as unproven. The A/A control shows drift, and it cannot remove it.
- It does not write the rewrite and it builds no Rust or C. It tells you whether to ask for one.

## Built on ideas from

| Repo | Licence | Idea we took | Code copied |
|---|---|---|---|
| [erkamyaman/rust-anything](https://github.com/erkamyaman/rust-anything) | Apache-2.0 (its README: MIT or Apache-2.0) | Prove the rewrite still behaves the same before it counts, and give a coding agent its whole workflow on one page | No |
| [EL4CTEO/fast-anything](https://github.com/EL4CTEO/fast-anything) | MIT | Time the original twice in rotated rounds as an A/A control, derive edge cases on top of the recorded calls, hold some recorded calls back from the agent doing the port, and port the outermost loop so the program crosses the boundary once | No |
| [sybil-solutions/inference-optimisation-skill](https://github.com/sybil-solutions/inference-optimisation-skill) | MIT | Work out the ceiling before any work, treat small single-run differences as noise, use medians and interleaved controls, and keep the failures with the results | No |
| [benfred/py-spy](https://github.com/benfred/py-spy) | MIT | Separate running time from idle time, and say plainly where idle detection can be wrong | No |
| [sumerc/yappi](https://github.com/sumerc/yappi) | MIT | Offer wall clock and CPU clock views, and explain the limits of the standard deterministic profiler | No |
| [jiffyclub/snakeviz](https://github.com/jiffyclub/snakeviz) | NOASSERTION (ideas only) | Give profiling data a viewer of its own (it runs in the browser); here that viewer is the ranked `profile` table | No |

## License

MIT. See [LICENSE](LICENSE).
