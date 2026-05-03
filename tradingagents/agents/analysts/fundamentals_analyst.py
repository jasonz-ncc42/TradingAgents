from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from tradingagents.agents.utils.agent_utils import (
    build_instrument_context,
    get_balance_sheet,
    get_cashflow,
    get_estimate_revisions,
    get_fundamentals,
    get_income_statement,
    get_insider_transactions,
    get_language_instruction,
)
from tradingagents.dataflows.config import get_config
from tradingagents.dataflows.instrument_meta import is_etf
from tradingagents.dataflows.interface import route_to_vendor


def _preflight_estimate_revisions(ticker: str) -> str:
    """Fetch analyst revisions deterministically so the LLM sees them as
    ground-truth context. Past runs showed the model frequently skipped the
    tool despite prompt nudges."""
    try:
        return route_to_vendor("get_estimate_revisions", ticker, 30)
    except Exception as e:
        return f"(estimate revisions fetch failed: {type(e).__name__}: {e})"


def create_fundamentals_analyst(llm):
    def fundamentals_analyst_node(state):
        current_date = state["trade_date"]
        ticker = state["company_of_interest"]
        instrument_context = build_instrument_context(ticker)
        ticker_is_etf = is_etf(ticker)

        # Branch tool list + pre-flight context based on instrument type.
        # ETF wrappers don't have IS/BS/CF or company-level analyst estimates,
        # so calling those tools wastes vendor quota and pollutes the analyst's
        # context with empty responses (see 2026-05-03 SOXX run logs).
        if ticker_is_etf:
            tools = [get_fundamentals]
            preflight_context = (
                f"\n\n## INSTRUMENT TYPE: {ticker} is an ETF.\n"
                "Financial statements (balance sheet, cash flow, income statement) and "
                "company-level analyst estimate revisions do not apply to ETF wrappers — "
                "those tools have been removed from your tool list. Focus on:\n"
                "  - ETF-level metrics from `get_fundamentals` (returns, beta, volatility, "
                "expense ratio, AUM)\n"
                "  - Sector / cycle positioning given the macro regime context\n"
                "  - The ETF's top constituents if you need company-level depth (you can "
                "request the news_analyst's report for that)\n"
            )
        else:
            tools = [
                get_fundamentals,
                get_balance_sheet,
                get_cashflow,
                get_income_statement,
                get_estimate_revisions,
                get_insider_transactions,
            ]
            revisions = _preflight_estimate_revisions(ticker)
            preflight_context = (
                f"\n\n## ANALYST ESTIMATE REVISIONS for {ticker} (auto-loaded — read for sell-side conviction direction):\n"
                + revisions
            )

        system_message = (
            "You are a researcher tasked with analyzing fundamental information over the past week about a company. Please write a comprehensive report of the company's fundamental information such as financial documents, company profile, basic company financials, and company financial history to gain a full view of the company's fundamental information to inform traders. Make sure to include as much detail as possible. Provide specific, actionable insights with supporting evidence to help traders make informed decisions."
            + " SCOPE: this framework targets US-listed equities (single names like NVDA, INTC, TSLA) and US sector / industry ETFs (SOXX, XLE, XLK) at a months-pace horizon. Non-US tickers are not first-class — data coverage drops off sharply outside US markets."
            + " Pay particular attention to analyst estimate revision direction — for mega-caps and sector ETF constituents this is one of the strongest months-pace alpha signals. A positive net upward revision count alongside upward consensus drift over 30/60/90 days indicates rising sell-side conviction; the inverse warns of multiple compression."
            + preflight_context
            + "\n\n Make sure to append a Markdown table at the end of the report to organize key points in the report, organized and easy to read."
            + get_language_instruction()
        )

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a helpful AI assistant, collaborating with other assistants."
                    " Use the provided tools to progress towards answering the question."
                    " If you are unable to fully answer, that's OK; another assistant with different tools"
                    " will help where you left off. Execute what you can to make progress."
                    " If you or any other assistant has the FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL** or deliverable,"
                    " prefix your response with FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL** so the team knows to stop."
                    " You have access to the following tools: {tool_names}.\n{system_message}"
                    "For your reference, the current date is {current_date}. {instrument_context}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in tools]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        chain = prompt | llm.bind_tools(tools)

        result = chain.invoke(state["messages"])

        report = ""

        if len(result.tool_calls) == 0:
            report = result.content

        return {
            "messages": [result],
            "fundamentals_report": report,
        }

    return fundamentals_analyst_node
