# Example comparison

Both agents are scripted. Each ran 24 board tasks twice in native mode. The only behavior change is that the regression stops after resolving the board on chain tasks.

| Outcome | Trials |
|---|---:|
| Both passed | 40 |
| Only the reference passed | 8 |
| Only the regression passed | 0 |
| Both failed | 0 |

## One loss, step by step

> Look up the current board in bay 33, then read its temperature in C. Return only the integer reading.

| Turn | Reference | Regression |
|---|---|---|
| 1 | Resolves bay 33 to `D-904` | Resolves bay 33 to `D-904` |
| 2 | Reads `temp_c` from `D-904` and observes `58` | Returns `D-904` |
| 3 | Returns `58` | Already stopped |

The regression lacks a live temperature reading and returns the wrong answer. Even a lucky guess of `58` on turn two would fail the evidence check.

Run `python3 -m dyno demo --out runs/example` to inspect both repeats of all four losses in `runs/example/report.html`. Synthetic timings describe local program overhead.
