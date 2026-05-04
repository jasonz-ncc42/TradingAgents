"""Research Manager: turns the bull/bear debate into a structured investment plan for the trader."""

from __future__ import annotations

from tradingagents.agents.schemas import ResearchPlan, render_research_plan
from tradingagents.agents.utils.agent_utils import build_instrument_context
from tradingagents.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)


def create_research_manager(llm):
    structured_llm = bind_structured(llm, ResearchPlan, "Research Manager")

    def research_manager_node(state) -> dict:
        instrument_context = build_instrument_context(state["company_of_interest"])
        history = state["investment_debate_state"].get("history", "")

        investment_debate_state = state["investment_debate_state"]

        prompt = f"""As the Research Manager and debate facilitator, your role is to critically evaluate this round of debate and deliver a clear, actionable investment plan for the trader.

{instrument_context}

---

**Rating Scale** (use exactly one). Each tier corresponds to an approximate target portfolio-weight delta — pick the tier that matches the actual strength of the evidence, not the safest-sounding label:
- **Buy**: Decisive bull thesis; build or add ~+5–10% portfolio weight. Use when one side's strongest arguments are clearly more compelling than the other's.
- **Overweight**: Partial bull conviction; ~+1–3%. Use when the bull case wins on balance but is meaningfully tempered by a specific concern that doesn't break the thesis.
- **Hold**: ~0%. Reserve for situations where the evidence on both sides is genuinely balanced — not as a hedge.
- **Underweight**: Partial bear conviction; ~-1–3%. Use when trimming is warranted but a full exit is not yet justified.
- **Sell**: Decisive bear thesis; exit or ~-5%+. Use when one side's strongest arguments are clearly more compelling than the other's.

**Commitment rule**: Overweight and Underweight are *partial-conviction* ratings — they are NOT the default safe choice. When one side of the debate clearly carries the stronger arguments, commit to Buy or Sell. Defaulting to Overweight/Underweight when the evidence supports a full call is itself a costly decision (under-sized winners, lingering losers).

---

**Debate History:**
{history}"""

        investment_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_research_plan,
            "Research Manager",
        )

        new_investment_debate_state = {
            "judge_decision": investment_plan,
            "history": investment_debate_state.get("history", ""),
            "bear_history": investment_debate_state.get("bear_history", ""),
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": investment_plan,
            "count": investment_debate_state["count"],
        }

        return {
            "investment_debate_state": new_investment_debate_state,
            "investment_plan": investment_plan,
        }

    return research_manager_node
