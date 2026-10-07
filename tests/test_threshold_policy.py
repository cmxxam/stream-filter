import pytest

from stream_filter.config import load_thresholds
from stream_filter.filter.threshold_policy import ThresholdPolicy


@pytest.fixture
def policy():
    return ThresholdPolicy(load_thresholds())


def test_strength_bounds(policy):
    with pytest.raises(ValueError):
        policy.set_strength(-1)
    with pytest.raises(ValueError):
        policy.set_strength(101)


def test_strength_monotonic(policy):
    previous_keep = -1.0
    previous_conf = -1.0
    for strength in range(0, 101, 10):
        policy.set_strength(strength)
        effective = policy.effective()
        assert effective["keep_min"] >= previous_keep
        assert effective["topic_min_confidence"] >= previous_conf
        previous_keep = effective["keep_min"]
        previous_conf = effective["topic_min_confidence"]


def test_fixed_thresholds_independent_of_slider(policy):
    fixed_keys = {"high_value", "action_min_confidence"}
    seen = set()
    for strength in (0, 50, 100):
        policy.set_strength(strength)
        effective = policy.effective()
        seen.add((effective["high_value"], effective["action_min_confidence"]))
    assert len(seen) == 1
    assert fixed_keys
