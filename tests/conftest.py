import json
from pathlib import Path

import pytest


@pytest.fixture
def scene():
    return json.loads((Path(__file__).parents[1] / "examples/buried_pipe.json").read_text("utf-8"))
