"""The crew's model adapter (crew/llm.py): one route is a plain CrewAI LLM,
several are a FailoverLLM. Needs CrewAI; the failover rules themselves are
tested without it in tests/test_llm.py."""

import pytest

pytest.importorskip("crewai")

from crew.llm import FailoverLLM, build_llm, make_llm          # noqa: E402
from esamkit.llm import EndpointError, Route                    # noqa: E402

A = Route("http://a.invalid/v1", "gpt-5.1", "ka", "chat", "primary")
B = Route("http://a.invalid/v1", "gpt-5.1", "ka", "responses", "fallback 1")


class Inner:
    def __init__(self, route, fail=None):
        self.route, self.fail, self.calls, self.stop, self.stream = route, fail, 0, [], False

    def call(self, messages, **kw):
        self.calls += 1
        if self.fail:
            raise self.fail
        return f"answer from {self.route.name}"

    def supports_function_calling(self):
        return self.route.api == "chat"

    def supports_stop_words(self):
        return True

    def supports_multimodal(self):
        return False

    def get_context_window_size(self):
        return 8000 if self.route.api == "chat" else 4000

    def get_token_usage_summary(self):
        from crewai.types.usage_metrics import UsageMetrics
        return UsageMetrics(total_tokens=10 * self.calls, successful_requests=self.calls)


def test_one_route_is_a_plain_llm_and_responses_selects_that_api():
    llm = build_llm([A])
    assert not isinstance(llm, FailoverLLM) and llm.model.endswith("gpt-5.1")
    assert getattr(make_llm(B), "api", "responses") == "responses"
    with pytest.raises(ValueError):
        build_llm([])


def test_several_routes_fail_over_and_report():
    made, lines = {}, []

    def make(route):
        made[route.name] = Inner(route, EndpointError(route.base_url, 503, "down") if route is A else None)
        return made[route.name]

    llm = FailoverLLM.over([A, B], cooldown=60, log=lines.append, make=make)
    assert llm.supports_function_calling() is True                     # the primary's, while it is up
    assert llm.call([{"role": "user", "content": "hi"}]) == "answer from fallback 1"
    assert llm.call([{"role": "user", "content": "again"}]) == "answer from fallback 1"
    assert made["primary"].calls == 1 and made["fallback 1"].calls == 2    # primary skipped while it cools down
    assert llm.supports_function_calling() is False and llm.get_context_window_size() == 4000
    assert llm.get_token_usage_summary().total_tokens == 30 and lines
    assert llm.failover_summary()


def test_an_error_that_would_repeat_anywhere_is_raised_as_it_is():
    boom = ValueError("context length exceeded")
    made = {}

    def make(route):
        made[route.name] = Inner(route, boom if route is A else None)
        return made[route.name]

    llm = FailoverLLM.over([A, B], log=lambda *_: None, make=make)
    with pytest.raises(ValueError):
        llm.call([{"role": "user", "content": "hi"}])
    assert made["fallback 1"].calls == 0


# ── The run's budget: model calls and tokens for the whole run ──────────────

def test_the_budget_counts_calls_and_tokens_for_the_whole_run():
    from crew.llm import BudgetExceeded, RunBudget

    made = {}

    def make(route):
        made[route.name] = Inner(route)
        return made[route.name]

    budget = RunBudget(max_calls=3, max_tokens=25)
    llm = FailoverLLM.over([A], make=make, budget=budget, log=lambda *_: None)
    llm.call([{"role": "user", "content": "1"}])
    llm.call([{"role": "user", "content": "2"}])
    assert budget.summary() == {"calls": 2, "max_calls": 3, "tokens": 20, "max_tokens": 25}
    llm.call([{"role": "user", "content": "3"}])            # 20 < 25 tokens: allowed, now 30
    with pytest.raises(BudgetExceeded, match="3 model calls"):
        llm.call([{"role": "user", "content": "4"}])
    assert made["primary"].calls == 3                       # the refused call never reached the endpoint

    tokens = RunBudget(max_calls=10, max_tokens=15)
    llm = FailoverLLM.over([A], make=Inner, budget=tokens, log=lambda *_: None)
    llm.call([]), llm.call([])
    with pytest.raises(BudgetExceeded, match="15 tokens, with 20 used"):
        llm.call([])


def test_a_fallback_retry_is_one_call():
    from crew.llm import RunBudget

    def make(route):
        return Inner(route, EndpointError(route.base_url, 503, "down") if route is A else None)

    budget = RunBudget(max_calls=1)
    llm = FailoverLLM.over([A, B], cooldown=60, make=make, budget=budget, log=lambda *_: None)
    assert llm.call([]) == "answer from fallback 1"
    assert budget.calls == 1


def test_limits_come_from_the_profile_or_the_environment(monkeypatch):
    from crew.llm import RunBudget

    profile = {"limits": {"max_llm_calls_per_run": 60, "max_tokens_per_run": 400000}}
    monkeypatch.delenv("ESAM_MAX_LLM_CALLS", raising=False)
    monkeypatch.delenv("ESAM_MAX_TOKENS_PER_RUN", raising=False)
    assert (RunBudget.from_profile(profile).max_calls, RunBudget.from_profile(profile).max_tokens) == (60, 400000)
    monkeypatch.setenv("ESAM_MAX_LLM_CALLS", "5")
    assert RunBudget.from_profile(profile).max_calls == 5
    assert RunBudget.from_profile({}).max_tokens is None                 # no limits: no budget
    assert isinstance(build_llm([A], budget=RunBudget(max_calls=5)), FailoverLLM)   # one route, but budgeted


def test_a_crew_stops_when_the_budget_runs_out(monkeypatch):
    from crewai import Agent, Crew, Process, Task

    from crew.llm import BudgetExceeded, RunBudget
    from esamkit.environment import apply_telemetry

    # A real crew, with a stand-in model: CrewAI's telemetry and trace offer off, as in every ESAM run.
    for name in ("CREWAI_DISABLE_TELEMETRY", "CREWAI_TRACING_ENABLED", "OTEL_SDK_DISABLED"):
        monkeypatch.setenv(name, "")
    apply_telemetry({"telemetry": {"crewai": "off"}})

    class ReAct(Inner):
        def call(self, messages, **kw):
            self.calls += 1
            return "Thought: I know it.\nFinal Answer: done"

        def supports_function_calling(self):
            return False

    budget = RunBudget(max_calls=1)
    llm = FailoverLLM.over([A], make=ReAct, budget=budget, log=lambda *_: None)
    agent = Agent(role="r", goal="g", backstory="b", llm=llm, verbose=False, max_iter=5)
    tasks = [Task(description=d, expected_output="x", agent=agent) for d in ("one", "two")]
    with pytest.raises(BudgetExceeded):
        Crew(agents=[agent], tasks=tasks, process=Process.sequential, verbose=False).kickoff()
    assert budget.calls == 1


def test_a_stopped_run_is_recorded_and_says_so(tmp_path):
    from crew import main
    from crew.llm import BudgetExceeded, RunBudget

    class Ledger:
        def __init__(self):
            self.rows = []

        def record(self, kind, **kw):
            self.rows.append((kind, kw))

    class Workbench:
        def __init__(self, state=None):
            self.state, self.saved = state if state is not None else {"run_id": "r1", "state": "running"}, 0

        def save(self):
            self.saved += 1

    class Stops:
        def kickoff(self, inputs):
            raise BudgetExceeded("the run reached its limit of 2 model calls")

    budget = RunBudget(max_calls=2)
    budget.calls = 2
    crew = type("C", (), {"llm": FailoverLLM.over([A], make=Inner, budget=budget, log=lambda *_: None),
                          "pipeline_crew": lambda self, *a: Stops()})()
    ledger, wb = Ledger(), Workbench()
    out = main.kickoff(crew, "author", wb, tmp_path, ledger, {})
    assert out.startswith("STOPPED: the run reached its limit of 2 model calls")
    assert wb.state["stopped"].startswith("the run reached") and wb.saved == 1
    run = [kw for kind, kw in ledger.rows if kind == "run"][0]
    assert run["detail"]["stopped"].startswith("the run reached") and run["detail"]["budget"]["calls"] == 2

    ask = Workbench(state={})                              # an ask run has no pipeline state: no state.json for it
    main.kickoff(crew, "ask", ask, tmp_path, Ledger(), {})
    assert ask.saved == 0 and "stopped" not in ask.state


def test_runs_lists_pipeline_runs_and_skips_other_folders(tmp_path, monkeypatch, capsys):
    import argparse
    import json
    from crew import main

    (tmp_path / "20261214_174202_review_STD-BRK-001").mkdir()
    (tmp_path / "20261214_174202_review_STD-BRK-001" / "state.json").write_text(json.dumps(
        {"run_id": "20261214_174202_review_STD-BRK-001", "state": "awaiting_approval", "entry": {"id": "STD-BRK-001"}}))
    (tmp_path / "20261210_120000_ask").mkdir()
    (tmp_path / "20261210_120000_ask" / "state.json").write_text(json.dumps({"stopped": "the run reached its limit"}))
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "state.json").write_text("{")
    monkeypatch.setattr(main, "RUNS", tmp_path)
    assert main.cmd_runs(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "20261214_174202_review_STD-BRK-001" in out and "awaiting_approval" in out
    assert "ask" not in out and "broken" not in out
