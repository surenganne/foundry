import os

import pytest

from harness.client import Runner
from harness.golden import constants, scenarios
from harness.reset import reset


def pytest_generate_tests(metafunc):
    if "scenario" in metafunc.fixturenames:
        all_scenarios = scenarios()
        metafunc.parametrize("scenario", all_scenarios, ids=[s["name"] for s in all_scenarios])


@pytest.fixture(autouse=True)
def fresh_state():
    """Every test starts from the seed: recordings must not depend on scenario order."""
    reset()


@pytest.fixture(scope="session")
def runner():
    missing = [k for k in ("E2E_API_KEY", "E2E_ADMIN_PASSWORD") if not os.environ.get(k)]
    if missing:
        pytest.skip(f"missing env {missing}; run via e2e/run.sh (it sources the generated .e2e.env)")
    return Runner(
        base_url=os.environ.get("E2E_BASE_URL", "http://localhost:18637"),
        api_key=os.environ["E2E_API_KEY"],
        admin_password=os.environ["E2E_ADMIN_PASSWORD"],
        constants=constants(),
    )
