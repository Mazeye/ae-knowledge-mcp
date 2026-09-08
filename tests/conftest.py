import json
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def lark_pages():
    return {p.stem: json.loads(p.read_text()) for p in (FIXTURES / "lark").glob("*.json")}
