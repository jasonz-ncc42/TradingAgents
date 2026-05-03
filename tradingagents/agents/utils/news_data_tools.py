from langchain_core.tools import tool
from typing import Annotated
from tradingagents.dataflows.interface import route_to_vendor

@tool
def get_news(
    ticker: Annotated[str, "Ticker symbol"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    """
    Retrieve news data for a given ticker symbol.
    Uses the configured news_data vendor.
    Args:
        ticker (str): Ticker symbol
        start_date (str): Start date in yyyy-mm-dd format
        end_date (str): End date in yyyy-mm-dd format
    Returns:
        str: A formatted string containing news data
    """
    return route_to_vendor("get_news", ticker, start_date, end_date)

@tool
def get_global_news(
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int, "Number of days to look back"] = 7,
    limit: Annotated[int, "Maximum number of articles to return"] = 5,
) -> str:
    """
    Retrieve global news data.
    Uses the configured news_data vendor.
    Args:
        curr_date (str): Current date in yyyy-mm-dd format
        look_back_days (int): Number of days to look back (default 7)
        limit (int): Maximum number of articles to return (default 5)
    Returns:
        str: A formatted string containing global news data
    """
    return route_to_vendor("get_global_news", curr_date, look_back_days, limit)

@tool
def get_insider_transactions(
    ticker: Annotated[str, "ticker symbol"],
) -> str:
    """
    Retrieve insider transaction information about a company.
    Uses the configured news_data vendor.
    Args:
        ticker (str): Ticker symbol of the company
    Returns:
        str: A report of insider transaction data
    """
    return route_to_vendor("get_insider_transactions", ticker)


@tool
def get_insider_sentiment(
    ticker: Annotated[str, "ticker symbol"],
) -> str:
    """
    Retrieve insider sentiment (Monthly Share Purchase Ratio) over the
    last 90 days. Uses the configured news_data vendor (Finnhub).
    Args:
        ticker (str): Ticker symbol of the company
    Returns:
        str: A report of insider sentiment with monthly net-change and MSPR.
    """
    return route_to_vendor("get_insider_sentiment", ticker)


@tool
def get_institutional_ownership(
    ticker: Annotated[str, "ticker symbol"],
) -> str:
    """
    Retrieve 13F institutional ownership ("whale" holdings) for a company.
    Uses the configured alternative_data vendor (Finnhub).
    Args:
        ticker (str): Ticker symbol of the company
    Returns:
        str: A report of the largest institutional holders, share counts,
             quarter-over-quarter change, and portfolio weight.
    """
    return route_to_vendor("get_institutional_ownership", ticker)


@tool
def get_congressional_trading(
    ticker: Annotated[str, "ticker symbol"],
) -> str:
    """
    Retrieve recent US Congressional trades in a company's stock.
    Uses the configured alternative_data vendor (Finnhub).
    Args:
        ticker (str): Ticker symbol of the company
    Returns:
        str: A report of disclosed Congress member transactions including
             chamber, transaction type, amount range, and ownership type.
    """
    return route_to_vendor("get_congressional_trading", ticker)


@tool
def get_etf_holdings(
    ticker: Annotated[str, "ETF ticker symbol"],
    top_n: Annotated[int, "max number of holdings to return"] = 25,
) -> str:
    """
    Retrieve the top constituent holdings of an ETF.
    Uses the configured alternative_data vendor (Finnhub).

    Use this when the analyzed ticker is an ETF (e.g. SOXX, QQQ, SPY) so
    that insider, MSPR, 13F, congressional-trading, and news tools can be
    re-run on the largest constituents and aggregated.

    Args:
        ticker (str): ETF ticker symbol
        top_n (int): Max number of holdings to return (default 25)
    Returns:
        str: A report of the largest holdings with weight, share count,
             and market value.
    """
    return route_to_vendor("get_etf_holdings", ticker, top_n)
