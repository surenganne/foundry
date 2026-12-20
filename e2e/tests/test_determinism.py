"""A scenario run twice on the same stack must normalise to identical recordings.

If this fails, a volatile value (timestamp, id, ordering) leaked through the normaliser or a scenario does
not clean up after itself; fix that before trusting any golden diff.
"""
from harness.golden import diff
from harness.reset import reset


def test_scenario_is_deterministic(runner, scenario):
    first = runner.run_scenario(scenario)
    reset()  # same starting state for both runs
    second = runner.run_scenario(scenario)
    assert not diff(first, second), "\n".join(diff(first, second)[:40])
