import pytest

from newtalk.voice.barge_in import BargeInPolicy, Decision, is_backchannel


@pytest.mark.parametrize("text", ["hmm", "haan", "ok", "uh", "umm hmm", "achha ok", "ठीक है", "yeah", "mm-hmm"])
def test_backchannels(text):
    assert is_backchannel(text)


@pytest.mark.parametrize("text", ["ruko", "next", "what is FII", "ok go on", "dobara bolo", "hmm but why"])
def test_not_backchannels(text):
    assert not is_backchannel(text)


def test_filler_alone_never_interrupts_and_final_is_dismissed():
    p = BargeInPolicy(vad_hold_s=0.8)
    p.on_vad_start(0.0)
    assert p.on_interim("hmm", 0.2) is Decision.HOLD
    assert p.tick(0.5) is Decision.HOLD
    assert p.on_final("hmm", 0.6) is Decision.DISMISS
    assert not p.active


def test_real_word_interrupts_once():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_interim("ruko", 0.3) is Decision.INTERRUPT
    assert p.on_interim("ruko ek minute", 0.5) is Decision.HOLD  # already interrupted
    assert p.on_final("ruko ek minute", 0.9) is Decision.HOLD


def test_vad_without_words_interrupts_after_hold():
    p = BargeInPolicy(vad_hold_s=0.8)
    p.on_vad_start(1.0)
    assert p.tick(1.5) is Decision.HOLD
    assert p.tick(1.81) is Decision.INTERRUPT
    assert p.tick(2.5) is Decision.HOLD  # only once per utterance


def test_final_with_words_but_no_interim_interrupts():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_final("what is FII", 0.4) is Decision.INTERRUPT


def test_filler_then_real_words_interrupts():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    assert p.on_interim("ok", 0.2) is Decision.HOLD
    assert p.on_interim("ok but why", 0.5) is Decision.INTERRUPT


def test_new_utterance_resets_state():
    p = BargeInPolicy()
    p.on_vad_start(0.0)
    p.on_interim("ruko", 0.1)
    p.on_final("ruko", 0.5)
    p.on_vad_start(3.0)
    assert p.on_interim("next", 3.2) is Decision.INTERRUPT
