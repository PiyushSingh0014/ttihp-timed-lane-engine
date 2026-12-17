"""Golden-waveform regression (Phase E3): every directed lockstep scenario, run on the model,
must reproduce its stored pad waveform in tests/golden/ exactly. The lockstep tests check the
RTL against the model on the same scenarios, so together they pin the RTL to the golden
waveforms too. To accept an intended change: python tests/golden.py --update, review the diff."""

import pytest

import golden
import test_lockstep as L


@pytest.mark.parametrize('name', list(L.SCENARIOS))
def test_golden_waveform(name):
    ins, outs = golden.record(name)
    why = golden.compare(name, ins, outs)
    if why:
        pytest.fail(why)


def test_every_scenario_has_a_golden_file():
    import os
    files = {f[:-7] for f in os.listdir(golden.GOLDEN) if f.endswith('.txt.gz')}
    assert files == set(L.SCENARIOS), (files ^ set(L.SCENARIOS))
