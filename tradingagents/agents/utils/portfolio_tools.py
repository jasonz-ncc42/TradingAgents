"""Personal portfolio @tools — wraps the portfolio vendor for LLM consumption.

Personal-use feature: lets the trader and risk-management agents see the
user's actual holdings when forming a recommendation.
"""
from langchain_core.tools import tool
from typing import Annotated

from tradingagents.dataflows.interface import route_to_vendor


@tool
def get_my_portfolio(
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """
    Retrieve the user's full personal portfolio: cash, holdings, market value,
    unrealized P&L, concentration. Read from ~/.tradingagents/portfolio.yaml.

    Use this when sizing decisions need awareness of the broader portfolio
    (concentration risk, cash on hand, sector tilt).

    Args:
        curr_date (str | None): Current date in yyyy-mm-dd format (informational)
    Returns:
        str: Markdown summary with totals + per-holding breakdown.
    """
    return route_to_vendor("get_my_portfolio", curr_date)


@tool
def get_my_position(
    ticker: Annotated[str, "ticker symbol"],
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """
    Retrieve the user's existing position in a specific ticker (or note that
    no position exists). Includes shares, cost basis, current value,
    unrealized P&L, and % of portfolio.

    Use this BEFORE recommending BUY/HOLD/SELL — a recommendation that
    doubles a 12% concentration deserves different framing than one that
    opens a fresh 1% position.

    Args:
        ticker (str): Ticker symbol of the company / ETF being analyzed
        curr_date (str | None): Current date in yyyy-mm-dd format (informational)
    Returns:
        str: Markdown summary of position vs portfolio context.
    """
    return route_to_vendor("get_my_position", ticker, curr_date)
