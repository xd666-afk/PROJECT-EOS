import json
from dataclasses import replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

import pytest

from agents import historian
from agents.llm_adapter import CallBudget, LLMError, LLMSettings
from core import chronicle
from core.replay import replay_saved_actions
from core.simulation import Simulation
from core.state import GameState

ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "examples/civil_networks/save.json"


def make_campaign(state):
    state.record("war_declared", attacker="ELAR", defender="MARIS")
    state.day_index = 17
    state.record("battle", attacker="ELAR", defender="MARIS", attacker_loss=20, defender_loss=33,
                 captured=True, tile={"col": 10, "row": 10}, tribute={"share": 0.02, "days": 180})
    state.day_index = 32
    state.record("battle", attacker="MARIS", defender="ELAR", attacker_loss=5, defender_loss=7, captured=False)
    state.day_index = 35
    state.record("peace_accepted", sender="MARIS", target="ELAR")
    return next(card for card in chronicle.extract_fact_cards(state) if card.category == "campaign")


def test_campaign_groups_by_pair_and_sums_losses_by_country(state):
    card = make_campaign(state)
    assert card.metrics["casualties_by_country"] == {"ELAR": 27, "MARIS": 38}
    assert card.metrics["battles"] == 2
    assert card.metrics["tile_capture_events"] == 1
    assert card.metrics["outcome"] == "双方签订和平协议"
    assert card.metrics["recorded_tribute_terms"] == [{"share": 0.02, "days": 180}]
    assert card.start_day == 0 and card.end_day == 35
    assert card.links["tile"] == [10, 10]
    assert chronicle.extract_fact_cards(state, since_day=20)[-1] == card
    state.day_index = 140
    state.record("siege_started", attacker="MARIS", defender="ELAR", city="北城")
    state.day_index = 165
    state.record("siege_lifted", attacker="MARIS", defender="ELAR", city="北城")
    campaigns = [fact for fact in chronicle.extract_fact_cards(state) if fact.category == "campaign"]
    assert [fact.metrics["outcome"] for fact in campaigns] == ["双方签订和平协议", "记录止于解除围城"]
    assert campaigns[1].metrics["sieges"] == 1
    split = [fact for fact in chronicle.extract_fact_cards(state, campaign_gap_days=10) if fact.category == "campaign"]
    assert len(split) > len(campaigns)


def test_era_vocabulary_and_export_volumes(state):
    fact = make_campaign(state)
    bronze = chronicle.render_mock_entry(replace(fact, era_id="bronze_age"))
    industrial = chronicle.render_mock_entry(replace(fact, era_id="industrial_revolution"))
    assert "矛阵" in bronze.title and "常备军团" in industrial.title
    for entry in bronze, industrial:
        assert entry.title and entry.body.count("。") in (2, 3, 4) and entry.epilogue
        assert entry.body.endswith(fact.summary_seed)
    output = chronicle.export_chronicle_markdown([industrial, bronze], state)
    assert output.index("## 第一卷：青铜时代") < output.index("## 第六卷：第一次工业革命")
    assert output.count("### ") == 2 and output.count("> ") == 2


def test_crisis_and_era_hooks_use_historical_months_and_situations(state):
    state.record("situation_created", situation_id="first", country_id="ELAR",
                 preset_id="drought", event={"intensity": 3})
    state.day_index = 29
    state.record("food_shortage", country_id="ELAR", shortage_units=2.5, population_loss=3)
    state.record("stability_month", country_id="ELAR", population=5000, stability=70)
    state.day_index = 58
    state.record("stability_month", country_id="ELAR", population=4600, stability=50)
    state.monthly_ledger = {"month_index": 1, "start_day": 31, "end_day": 59, "countries": {
        "ELAR": {"food_shortage": 4.5, "population_loss": 10},
    }}
    state.day_index = 59
    state.record("situation_ended", situation_id="first", country_id="ELAR", reason="持续时间届满")
    state.day_index = 62
    state.record("research_completed", country_id="ELAR", node="steam_power", name="蒸汽动力")
    cards = chronicle.extract_fact_cards(state)
    shortage = next(card for card in cards if "shortage_months" in card.metrics)
    assert shortage.metrics == {"shortage_months": 2, "food_shortage": 7.0, "population_loss": 13}
    assert shortage.context_tags == ["drought_active"]
    assert shortage.start_label.endswith("1月") and shortage.end_label.endswith("2月")
    decline = next(card for card in cards if "population" in card.metrics)
    assert decline.metrics == {"stability": [70, 50], "population": [5000, 4600]}
    situations = [card for card in cards if card.category == "situation"]
    assert len(situations) == 1 and situations[0].start_day == 0
    transition = cards[-1]
    assert transition.category == "era_transition" and transition.era_id == "industrial_revolution"
    assert transition.context_tags == []


def test_legacy_reconstruction_does_not_touch_state_or_replay(tmp_path):
    state = GameState.load(LEGACY)
    before = json.dumps(state.to_dict(), ensure_ascii=False)
    fingerprint = state.fingerprint()
    cards = chronicle.extract_fact_cards(state)
    assert cards, "the legacy opening contains at least one city or research record"
    assert [chronicle.render_mock_entry(card) for card in cards] == [
        chronicle.render_mock_entry(card) for card in chronicle.extract_fact_cards(state)
    ]
    assert json.dumps(state.to_dict(), ensure_ascii=False) == before
    assert state.fingerprint() == fingerprint

    simulation = Simulation.load(LEGACY)
    simulation.step_months()
    saved = simulation.state.save(tmp_path / "replayed.json")
    chronicle.extract_fact_cards(simulation.state)
    assert replay_saved_actions(saved).fingerprint() == simulation.state.fingerprint()


def _model_response(copy):
    return {"choices": [{"message": {"content": json.dumps(copy)}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 4}}


def _settings():
    return LLMSettings("test", "test", "http://localhost", "HISTORIAN_TEST_KEY")


def test_llm_accepts_only_prechecked_prose_and_preserves_continuity(state, monkeypatch):
    card = make_campaign(state)
    options = chronicle.grounded_copy(card)
    chosen = {key: values[-1] for key, values in options.items()}
    monkeypatch.setenv("HISTORIAN_TEST_KEY", "test")
    seen = []

    def post(settings, request):
        seen.append(json.loads(request["messages"][-1]["content"]))
        return _model_response(chosen)

    monkeypatch.setattr(historian, "post_chat_completion", post)
    narrator = historian.HistorianNarrator(_settings(), CallBudget(2, 1))
    entry = narrator.narrate(card, previous_summary="前一条大事记。")
    assert entry.source_mode == "llm" and entry.body == chosen["body"]
    assert seen[0]["previous_summary"] == "前一条大事记。"
    assert seen[0]["FactCard"]["metrics"] == card.metrics
    chosen["body"] += "新王国在十年前吞并了另一座城。"
    assert narrator.narrate(card).source_mode == "mock"
    assert narrator.budget.calls == 2


@pytest.mark.parametrize("mode", ["budget", "network", "invalid_json", "minor", "offline"])
def test_llm_errors_fall_back_to_deterministic_entry(state, monkeypatch, mode):
    fact = make_campaign(state)
    calls = []

    def post(*args):
        calls.append(True)
        if mode == "invalid_json":
            return {"choices": [{"message": {"content": "{bad"}}]}
        raise LLMError("network failed")

    monkeypatch.setattr(historian, "post_chat_completion", post)
    monkeypatch.setenv("HISTORIAN_TEST_KEY", "test")
    if mode == "minor":
        fact = replace(fact, importance="minor")
    if mode == "offline":
        monkeypatch.delenv("HISTORIAN_TEST_KEY")
        monkeypatch.delenv("EOS_API_KEY", raising=False)
    narrator = historian.HistorianNarrator(_settings(), CallBudget(0 if mode == "budget" else 1, 1))
    assert narrator.narrate(fact) == chronicle.render_mock_entry(fact)
    assert len(calls) == (1 if mode in {"network", "invalid_json"} else 0)


def test_http_filter_and_export_are_read_only_and_compile_cache_survives_save(tmp_path, monkeypatch):
    import live_server

    monkeypatch.setattr(live_server, "SAVE_DIR", tmp_path / "slots")
    monkeypatch.setenv("HISTORIAN_TEST_KEY", "test")
    model = historian.HistorianNarrator(_settings(), CallBudget(2, 1))
    session = live_server.LiveSession(paused=True, historian=model)
    state = session.simulation.state
    card = make_campaign(state)
    chosen = {key: values[0] for key, values in chronicle.grounded_copy(card).items()}
    monkeypatch.setattr(historian, "post_chat_completion", lambda *_: _model_response(chosen))
    before = json.dumps(state.to_dict(), ensure_ascii=False)
    fingerprint = state.fingerprint()

    class Handler(live_server.Handler):
        def log_message(self, *_args):
            pass

    Handler.session = session
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"

    def post(path, body):
        return urlopen(Request(base + path, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"}), timeout=5)

    try:
        with urlopen(base + "/api/chronicle?country_id=ELAR&importance=major") as response:
            payload = json.load(response)
        assert [row["fact"]["fact_id"] for row in payload["records"]] == [card.fact_id]
        assert payload["records"][0]["entry"]["source_mode"] == "mock"
        with post("/api/chronicle/export", {"era": card.era_id}) as response:
            assert response.headers.get_content_type() == "text/markdown"
            assert "attachment" in response.headers["Content-Disposition"]
            assert card.summary_seed in response.read().decode()
        assert model.budget.calls == 0
        assert json.dumps(state.to_dict(), ensure_ascii=False) == before
        for _ in range(2):
            with post("/api/chronicle/compile", {"fact_id": card.fact_id}) as response:
                assert json.load(response)["entry"]["source_mode"] == "llm"
        assert model.budget.calls == 1 and session.budget.calls == 0
        assert state.fingerprint() == fingerprint
        saved = GameState.load(state.save(tmp_path / "cached.json"))
        entry = chronicle.render_saved_entry(card, saved.chronicle_entries[0])
        assert entry.source_mode == "llm"
        assert chronicle.render_saved_entry(replace(card, summary_seed="日志已更新。"), saved.chronicle_entries[0]).source_mode == "mock"
    finally:
        server.shutdown()
        server.server_close()
        session.stop()
