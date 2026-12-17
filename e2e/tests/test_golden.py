"""Differential oracle: each scenario's normalised responses must equal the recorded golden.

Record once against the legacy backend:  E2E_RECORD=1 ./run.sh test
Then the identical suite runs unchanged against FastAPI; any diff is a regression or needs an accepted-diffs entry.
"""
import json
import os

from harness.golden import GOLDEN_DIR, compare


def test_matches_golden(runner, scenario):
    actual = runner.run_scenario(scenario)
    path = GOLDEN_DIR / f"{scenario['name']}.json"
    if os.environ.get("E2E_RECORD") == "1":
        GOLDEN_DIR.mkdir(exist_ok=True)
        path.write_text(json.dumps(actual, indent=2, sort_keys=True) + "\n")
        return
    assert path.exists(), f"no golden for {scenario['name']}; record with E2E_RECORD=1 against the legacy backend"
    diffs = compare(json.loads(path.read_text()), actual)
    assert not diffs, f"{len(diffs)} difference(s) vs golden:\n" + "\n".join(diffs[:40])
