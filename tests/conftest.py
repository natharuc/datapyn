"""The tests speak English and keep nothing in the folders of the person."""

import pytest

from src.language import init_language

init_language("en-US")


@pytest.fixture(scope="session", autouse=True)
def state_away_from_the_person(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DATAPYN_RUNTIME_STATE_PATH", str(tmp_path_factory.mktemp("state")))
        yield
