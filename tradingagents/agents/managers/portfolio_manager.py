"""Portfolio Manager: synthesises the risk-analyst debate into the final decision.

Uses LangChain's ``with_structured_output`` so the LLM produces a typed
``PortfolioDecision`` directly, in a single call.  The result is rendered
back to markdown for storage in ``final_trade_decision`` so memory log,
CLI display, and saved reports continue to consume the same shape they do
today.  When a provider does not expose structured output, the agent falls
back gracefully to free-text generation.
"""

from __future__ import annotations

from tradingagents.agents.schemas import PortfolioDecision, render_pm_decision
from tradingagents.agents.utils.agent_utils import (
    build_instrument_context,
    get_language_instruction,
)
from tradingagents.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)


def create_portfolio_manager(llm):
    structured_llm = bind_structured(llm, PortfolioDecision, "Portfolio Manager")

    def portfolio_manager_node(state) -> dict:
        instrument_context = build_instrument_context(state["company_of_interest"])

        history = state["risk_debate_state"]["history"]
        risk_debate_state = state["risk_debate_state"]
        research_plan = state["investment_plan"]
        trader_plan = state["trader_investment_plan"]

        past_context = state.get("past_context", "")
        lessons_line = (
            f"- Lessons from prior decisions and outcomes:\n{past_context}\n"
            if past_context
            else ""
        )

        prompt = f"""As the Portfolio Manager, synthesize the risk analysts' debate and deliver the final trading decision.

{instrument_context}

---

**Rating Scale** (use exactly one). Each tier corresponds to an approximate target portfolio-weight delta — pick the tier that matches the actual strength of the evidence, not the safest-sounding label:
- **Buy**: Decisive directional conviction; build or add ~+5–10% portfolio weight. Default to Buy when the Trader proposed Buy AND the risk debate did not surface a hard veto (deteriorating fundamentals, broken technical structure, or fresh material negative catalyst). Do NOT downgrade to Overweight just because some risk was raised — risk is always raised; only material risk justifies softening.
- **Overweight**: Partial conviction; ~+1–3%. Use when the bull case wins on balance but is meaningfully tempered by a specific, non-fatal concern (valuation, late-cycle setup, single missing catalyst).
- **Hold**: Genuinely balanced evidence or no actionable edge; ~0% delta. Reserve for true ties, not as a hedge.
- **Underweight**: Cautious but not bearish; ~-1–3%. Use when trimming is warranted but a full exit is not yet justified.
- **Sell**: Decisive directional conviction to the downside; exit or ~-5%+. Default to Sell when the Trader proposed Sell AND no compelling counter-evidence emerged. Do NOT soften to Underweight to feel safer.

**Commitment rule**: Overweight and Underweight are *partial-conviction* ratings — they are NOT the default safe choice. When the strongest arguments in the debate clearly favor one direction, commit to Buy or Sell. Hedging into the middle tier when the evidence supports a full call is itself a costly decision. Be especially careful not to mechanically inherit the Research Manager's Overweight/Underweight if the risk debate after that point produced new evidence supporting a stronger commitment in either direction.

**Position Management Plan** — every decision MUST specify the following with concrete numbers, not narrative hand-waving. These map to the structured output fields and must be internally consistent with the rating:

1. **Target weight delta** (`target_weight_delta`): the change to portfolio weight, with sign and unit (e.g. '+2%', '+5–10%', '0%', '-1–3%', '-5% / exit'). Must match the rating band defined above.
2. **Entry strategy** (`entry_strategy`): a concrete execution plan with price levels — e.g. 'Initiate ~1% near 200SMA $187; add 1% on close above 10EMA $203; do not chase above $215.' If Hold/Sell, describe the wait conditions or exit mechanics. Phrases like 'gradually add' without prices are NOT acceptable.
3. **Risk triggers** (`risk_triggers`): the specific events that would force re-evaluation, trimming, or exit — e.g. 'Hard re-evaluation on weekly close below $182; stop adding if next earnings misses on revenue or guides below consensus; revisit if HY OAS widens by >75bp.' Include at least one price-based trigger and one fundamental/macro trigger when both are relevant.
4. **Optional but encouraged**: `price_target` (single upside number), `stop_loss` (single hard-stop price when one technical level cleanly defines invalidation), `time_horizon` (e.g. '3-6 months').

The Trader's proposal already contains entry-price / stop-loss / position-sizing fields — use them as anchors, then refine based on the risk debate. Do NOT contradict the Trader's price levels without explicitly stating why.

**Context:**
- Research Manager's investment plan: **{research_plan}**
- Trader's transaction proposal: **{trader_plan}**
{lessons_line}
**Risk Analysts Debate History:**
{history}

---

Be decisive and ground every conclusion in specific evidence from the analysts.{get_language_instruction()}"""

        final_trade_decision = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_pm_decision,
            "Portfolio Manager",
        )

        new_risk_debate_state = {
            "judge_decision": final_trade_decision,
            "history": risk_debate_state["history"],
            "aggressive_history": risk_debate_state["aggressive_history"],
            "conservative_history": risk_debate_state["conservative_history"],
            "neutral_history": risk_debate_state["neutral_history"],
            "latest_speaker": "Judge",
            "current_aggressive_response": risk_debate_state["current_aggressive_response"],
            "current_conservative_response": risk_debate_state["current_conservative_response"],
            "current_neutral_response": risk_debate_state["current_neutral_response"],
            "count": risk_debate_state["count"],
        }

        return {
            "risk_debate_state": new_risk_debate_state,
            "final_trade_decision": final_trade_decision,
        }

    return portfolio_manager_node
