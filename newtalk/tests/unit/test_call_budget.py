from newtalk.composer.user_briefing import assemble_user_briefing
from newtalk.config.jiya_i18n import PHRASES
from newtalk.db.repository import NewTalkRepository
from newtalk.tests.unit.helpers import FakeLLM, seed_cluster


def make(repo, n):
    for i in range(n):
        seed_cluster(repo, f"Tech story number {i} about chips", source="TechCrunch", score=8.0 - i * 0.2)
    user = repo.create_user(auth_provider="invite")
    repo.upsert_profile(user.id, call_name="Asha", interests=["tech"], language="en", call_time="07:30")
    return user


def test_briefing_is_trimmed_to_the_time_budget():
    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = make(repo, 6)
    full = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=6, target_seconds=10_000)
    tight = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=6, target_seconds=50)
    assert full["story_count"] > tight["story_count"] >= 1
    assert repo.get_briefing(tight["briefing_id"]).duration_estimate_sec <= 50


def test_at_least_one_story_survives_an_impossible_budget():
    repo = NewTalkRepository("sqlite:///:memory:")
    repo.create_tables()
    user = make(repo, 3)
    out = assemble_user_briefing(user.id, repo, llm=FakeLLM(), max_stories=3, target_seconds=1)
    assert out["story_count"] == 1


def test_new_phrases_exist_for_every_language():
    for lang, phrases in PHRASES.items():
        for key in ("wrapup", "idle_prompt", "idle_goodbye", "stop_ack"):
            assert phrases[key].strip(), (lang, key)
        assert "{name}" in phrases["wrapup"] and "{name}" in phrases["idle_goodbye"]
