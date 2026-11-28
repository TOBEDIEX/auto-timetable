"""A few cases of tools/fuzz.py (planted answers, mess, impossible data) run on every test run; the long run is `python tools/fuzz.py`."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools"))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import fuzz


@pytest.mark.parametrize("seed", [2, 110, 112, 304])     # small, impossible+mess, tight+mess, impossible
def test_fuzz_cases_keep_the_promises(seed):
    tag, fails, _soft, _files, _wall = fuzz.run_case(seed, 5.0, False, None)
    assert not fails, (tag, fails)
