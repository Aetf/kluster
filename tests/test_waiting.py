"""What a case may rely on in a wait: it never passes for want of its condition, and lateness alone never fails it."""

import pytest
import waiting


def test_a_condition_that_never_comes_fails_the_wait_naming_it_and_what_was_read() -> None:
    """A stop-loss of zero is past at the first look, so the case waits for nothing."""
    with pytest.raises(AssertionError) as failed:
        _ = waiting.until(lambda: 'still starting', 'the store listens', within=0, holds=lambda said: said == 'up')

    assert 'the store listens' in str(failed.value)
    assert 'still starting' in str(failed.value)


def test_a_condition_that_holds_once_the_stop_loss_is_past_is_still_taken() -> None:
    """A machine stalled past the stop-loss has its last reading judged before it is given up on."""
    assert waiting.until(lambda: 'up', 'the store listens', within=-1, holds=lambda said: said == 'up') == 'up'
