# Heavy Run

![A build and render start together. Tests wait 60 seconds for memory while rendering continues.](docs/overview.svg)

Plan builds, tests and renders across a mixed fleet with one JSON file. See which jobs fit now, when the rest could start and why a worker declined a job.

## Try the scheduler

Python 3.10 or newer. Standard library only. Run these commands in the checkout.

```sh
python3 heavy_run.py example.json
python3 heavy_run.py example.json --explain tests
python3 heavy_run.py example.json --json
```

```text
    0–60    s  build → mac
    0–120   s  render → gpu
   60–85    s  tests → mac
WAIT at 0 s  tests   mac: short on ram_mb | gpu: missing node
```

The build leaves two cores free on the Mac, enough for the tests. Memory is the constraint. Change the Mac's free RAM in [example.json](example.json) from 8192 to 10240 MB and both can start immediately.

## How scheduling works

1. Declare **free** resources after deducting existing work and a safety margin. Give each machine an ID, capability tags in `supports`, core count, RAM in MB and optional GPU count. Set `online` to false or `age_s` above 90 to exclude that machine for the entire plan. Omitting these assumes a fresh, online machine.
2. Give each job an ID, `requires` tags, positive `cores`, `ram_mb` and estimated `seconds`. Optional `gpus` defaults to zero on both sides. Jobs run in ascending `priority` order (default 100). Input order breaks ties.
3. Each job takes the first compatible machine with room. A waiting job leaves room for smaller jobs. Resources stay reserved through the predicted finish. All jobs finishing at the same instant release capacity together.
4. The next wave starts when a reservation expires. A job that cannot fit even after all reservations expire stays blocked.

The timeline is a deterministic estimate. Greedy placement can miss a faster arrangement. Resource requests are accounting units, not OS limits. The model assumes independent jobs and stable capacity. Refresh the snapshot before each real dispatch.

## Use in a worker

The CLI only plans. The Python API can run a single wave of explicitly registered callbacks in local threads. The example uses harmless stand-ins. Machine IDs are labels, never network addresses.

```python
import json
from pathlib import Path
from heavy_run import dispatch

snapshot = json.loads(Path("example.json").read_text())
handlers = {
    ("mac", "build"): lambda: "build accepted",
    ("gpu", "render"): lambda: "render accepted",
}
print(dispatch(snapshot, handlers))
```

Use trusted inputs and trusted callbacks. Every immediate machine/job pair needs an approved zero-argument function. The entire wave must fit the worker limit (default 4, maximum 32). Checks happen before starting any work. Callbacks run concurrently with your process privileges. An exception propagates after all submitted work finishes. There is no rollback or timeout.

This release includes no remote agent, command interpreter, cloud account integration or persistent queue. Your coordinator must handle transfers, machine locks, cancellation and completed IDs. Reusing the same snapshot can run work twice. Never connect an untrusted request directly to handlers.

## Interface and tests

Use `-` for standard input. JSON output contains the schedule, initial wait reasons and permanently blocked jobs for this snapshot. Exit codes are 0 for a feasible plan, 1 for blocked jobs and 2 for invalid input. With `--explain` the exit code reflects only the selected job.

The parser accepts up to 1 MiB, 256 jobs, 256 machines and 32 tags per row. IDs and tags use ASCII letters, digits, underscores, periods and hyphens, start with a letter or digit and fit in 64 characters. Numeric fields are nonnegative integers up to one billion. Unknown fields and duplicate keys are rejected.

```sh
python3 -B test_heavy_run.py
```
