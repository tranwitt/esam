"""
The crew's model, with fallback endpoints and the Responses API.

A role in the profile has a primary endpoint and optional fallbacks
(config/environments/<name>.yaml; the rules are in esamkit/llm.py).

With one route and no budget the crew gets a plain CrewAI `LLM`. Otherwise
it gets a `FailoverLLM`: a thin CrewAI BaseLLM that holds one `LLM` per
route and gives each call to the first route that is up. When a call fails in a way
another endpoint could fix (esamkit.llm.should_failover), the same call goes
to the next route, and the failed route is skipped for the cooldown. An
error that would repeat anywhere (context too long, content filtered) is
raised as it is, so CrewAI's own handling still works.

The agents notice nothing: tool calling, stop words and token counts are
those of the route that answered. Which routes served a run, and what
failed, is written to the usage ledger and printed at the end of the run.

Budget. The profile's `limits` (max_llm_calls_per_run, max_tokens_per_run;
ESAM_MAX_LLM_CALLS and ESAM_MAX_TOKENS_PER_RUN override them) are for the
whole run, every agent and task together. Before each call the RunBudget
checks them; once one is used up the call raises BudgetExceeded, which stops
the crew, and crew.main records the run as stopped. A fallback retry of the
same call is not counted twice.
"""

import os

from typing import Any

from crewai import LLM, BaseLLM
from crewai.types.usage_metrics import UsageMetrics
from pydantic import PrivateAttr

from esamkit.llm import Failover, Route


def make_llm(route: Route) -> Any:
    """A CrewAI LLM for one route, over any OpenAI-compatible endpoint
    (OpenAI on the laptop, the IL5 API Gateway on the pilot)."""
    kwargs: dict[str, Any] = {"model": f"openai/{route.model}", "base_url": route.base_url, "api_key": route.api_key}
    if route.api == "responses":
        kwargs["api"] = "responses"           # CrewAI's native OpenAI provider: POST <base_url>/responses
    return LLM(**kwargs)


class BudgetExceeded(RuntimeError):
    """The run has used the model calls or tokens its profile allows."""


class RunBudget:
    """Model calls and tokens for one run, across all its agents and tasks."""

    def __init__(self, max_calls: int | None = None, max_tokens: int | None = None):
        self.max_calls, self.max_tokens = max_calls or None, max_tokens or None
        self.calls = self.tokens = 0

    @classmethod
    def from_profile(cls, profile: dict) -> "RunBudget":
        limits = profile.get("limits") or {}

        def limit(variable: str, key: str) -> int | None:
            value = os.environ.get(variable) or limits.get(key)
            return int(value) if value not in (None, "") else None
        return cls(limit("ESAM_MAX_LLM_CALLS", "max_llm_calls_per_run"),
                   limit("ESAM_MAX_TOKENS_PER_RUN", "max_tokens_per_run"))

    def before_call(self) -> None:
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetExceeded(f"the run reached its limit of {self.max_calls} model calls "
                                 "(max_llm_calls_per_run, or ESAM_MAX_LLM_CALLS)")
        if self.max_tokens is not None and self.tokens >= self.max_tokens:
            raise BudgetExceeded(f"the run reached its limit of {self.max_tokens:,} tokens, with {self.tokens:,} "
                                 "used (max_tokens_per_run, or ESAM_MAX_TOKENS_PER_RUN)")
        self.calls += 1

    def summary(self) -> dict:
        return {"calls": self.calls, "max_calls": self.max_calls, "tokens": self.tokens, "max_tokens": self.max_tokens}


class FailoverLLM(BaseLLM):
    """Several CrewAI LLMs behind one: calls go to the first route that works,
    within the run's budget when it has one."""

    llm_type: str = "esam_failover"

    _inner: dict = PrivateAttr(default_factory=dict)
    _failover: Any = PrivateAttr(default=None)
    _budget: Any = PrivateAttr(default=None)

    @classmethod
    def over(cls, routes: list[Route], cooldown: float = 300.0, log=print, make=make_llm,
             budget: RunBudget | None = None) -> "FailoverLLM":
        primary = routes[0]
        self = cls(model=primary.model, base_url=primary.base_url, provider="openai")
        self._inner = {r.name: make(r) for r in routes}
        self._failover = Failover(routes, cooldown=cooldown, log=log)
        self._budget = budget
        return self

    def _charged(self, attempt):
        """Run one call within the budget, and count the tokens it used."""
        if self._budget is None:
            return attempt()
        self._budget.before_call()
        try:
            return attempt()
        finally:
            self._budget.tokens = self.get_token_usage_summary().total_tokens

    # the route whose capabilities the agents are told about: the one that would serve the next call
    def _current(self) -> Any:
        return self._inner[self._failover.order()[0].name]

    def _prepared(self, route: Route) -> Any:
        """The route's LLM, carrying whatever CrewAI set on this object for the call."""
        inner = self._inner[route.name]
        inner.stop = list(self.stop_sequences)
        stream = self._effective_stream()
        if stream is not None:
            inner.stream = stream
        return inner

    def call(self, messages, tools=None, callbacks=None, available_functions=None, from_task=None,
             from_agent=None, response_model=None):
        return self._charged(lambda: self._failover.run(lambda route: self._prepared(route).call(
            messages, tools=tools, callbacks=callbacks, available_functions=available_functions,
            from_task=from_task, from_agent=from_agent, response_model=response_model)))

    async def acall(self, messages, tools=None, callbacks=None, available_functions=None, from_task=None,
                    from_agent=None, response_model=None):
        if self._budget is not None:
            self._budget.before_call()
        try:
            return await self._failover.arun(lambda route: self._prepared(route).acall(
                messages, tools=tools, callbacks=callbacks, available_functions=available_functions,
                from_task=from_task, from_agent=from_agent, response_model=response_model))
        finally:
            if self._budget is not None:
                self._budget.tokens = self.get_token_usage_summary().total_tokens

    def supports_function_calling(self) -> bool:
        return bool(self._current().supports_function_calling())

    def supports_stop_words(self) -> bool:
        return bool(self._current().supports_stop_words())

    def supports_multimodal(self) -> bool:
        return bool(self._current().supports_multimodal())

    def get_context_window_size(self) -> int:
        return min(inner.get_context_window_size() for inner in self._inner.values())

    def get_token_usage_summary(self) -> UsageMetrics:
        total = UsageMetrics()
        for inner in self._inner.values():
            total.add_usage_metrics(inner.get_token_usage_summary())
        return total

    def failover_summary(self) -> dict:
        return self._failover.summary()

    def budget_summary(self) -> dict | None:
        return self._budget.summary() if self._budget is not None else None


def build_llm(routes: list[Route], cooldown: float = 300.0, log=print, budget: RunBudget | None = None) -> Any:
    """One route and no budget: a plain CrewAI LLM. Otherwise a FailoverLLM over them."""
    if not routes:
        raise ValueError("no model endpoint is configured for the crew")
    if len(routes) == 1 and budget is None:
        return make_llm(routes[0])
    return FailoverLLM.over(routes, cooldown, log, budget=budget)
