#!/usr/bin/env python3
"""
Nifty 50 SMA Scanner with WhatsApp Notifications

Scans all Nifty 50 stocks for the "Closing Near 20 SMA" pattern
and sends WhatsApp notifications via Meta Graph API (WABA).

Usage:
    CLI: python nifty50_sma_scan.py [--threshold N] [--notify]
    Lambda: Deployed as AWS Lambda function with EventBridge trigger
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta
from typing import Callable

import pandas as pd
import requests
import yfinance as yf
from dotenv import load_dotenv
from tabulate import tabulate

# Load environment variables from .env file (if present)
load_dotenv()

# Optional fallback providers
try:
    from nsepython import equity_history
    NSEPYTHON_AVAILABLE = True
except ImportError:
    NSEPYTHON_AVAILABLE = False

try:
    from nsemine import historical
    NSEMINE_AVAILABLE = True
except ImportError:
    NSEMINE_AVAILABLE = False

# =============================================================================
# Constants
# =============================================================================

THRESHOLD_PCT = float(os.environ.get("THRESHOLD_PCT", "3"))  # Default ±3% band
NIFTY50_WIKI_URL = "https://en.wikipedia.org/wiki/NIFTY_50"
DATA_PERIOD_DAYS = 60
SMA_WINDOW = 20

# WABA Config - from environment variables
WHATSAPP_PHONE_ID = os.environ.get("WHATSAPP_PHONE_ID", "")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN", "")
GRAPH_API_URL = "https://graph.facebook.com/v21.0"

# Phone numbers - from environment (comma-separated)
_env_phones = os.environ.get("NOTIFY_PHONES", "")
NOTIFY_PHONES = [p.strip() for p in _env_phones.split(",") if p.strip()]

# Fallback Nifty 50 symbols (as of 2024)
FALLBACK_NIFTY50_SYMBOLS = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BPCL",
    "BHARTIARTL", "BRITANNIA", "CIPLA", "COALINDIA", "DRREDDY",
    "EICHERMOT", "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE",
    "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK", "ITC",
    "INDUSINDBK", "INFY", "JSWSTEEL", "KOTAKBANK", "LT",
    "M&M", "MARUTI", "NTPC", "NESTLEIND", "ONGC",
    "POWERGRID", "RELIANCE", "SBILIFE", "SHRIRAMFIN", "SBIN",
    "SUNPHARMA", "TCS", "TATACONSUM", "TATAMOTORS", "TATASTEEL",
    "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO",
]


# =============================================================================
# Functions
# =============================================================================


def fetch_nifty50_symbols() -> list[str]:
    """
    Fetch Nifty 50 symbols from Wikipedia.
    Falls back to hardcoded list on failure.
    """
    try:
        print("Fetching Nifty 50 symbols from Wikipedia...")
        tables = pd.read_html(NIFTY50_WIKI_URL)

        # Find the table with stock symbols (usually has 'Symbol' column)
        for table in tables:
            if "Symbol" in table.columns:
                symbols = table["Symbol"].tolist()
                # Append .NS suffix for NSE
                symbols = [f"{s}.NS" for s in symbols if isinstance(s, str)]
                if len(symbols) >= 40:  # Sanity check
                    print(f"Found {len(symbols)} symbols from Wikipedia")
                    return symbols

        raise ValueError("Could not find Symbol column in Wikipedia tables")

    except Exception as e:
        print(f"Warning: Failed to fetch from Wikipedia: {e}")
        print("Using fallback symbol list...")
        return [f"{s}.NS" for s in FALLBACK_NIFTY50_SYMBOLS]


def get_stock_data_yfinance(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """
    Primary provider: yfinance batch download.
    Returns dict mapping symbol to DataFrame with Close, Open, High, Low columns.
    """
    end_date = datetime.now()
    start_date = end_date - timedelta(days=DATA_PERIOD_DAYS)

    data = yf.download(
        symbols,
        start=start_date.strftime("%Y-%m-%d"),
        end=end_date.strftime("%Y-%m-%d"),
        progress=False,
        group_by="ticker",
        threads=True,
    )

    if data.empty:
        return {}

    result = {}
    for symbol in symbols:
        try:
            if len(symbols) > 1:
                stock_df = data[symbol][["Close", "Open", "High", "Low"]].copy()
            else:
                stock_df = data[["Close", "Open", "High", "Low"]].copy()

            if not stock_df.dropna().empty:
                result[symbol] = stock_df
        except (KeyError, TypeError):
            continue

    return result


def get_stock_data_nsepython(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """
    Fallback 1: NSEPython equity_history().
    Returns dict mapping symbol to DataFrame with Close, Open, High, Low columns.
    """
    if not NSEPYTHON_AVAILABLE:
        raise ImportError("nsepython is not installed")

    end_date = datetime.now().strftime("%d-%m-%Y")
    start_date = (datetime.now() - timedelta(days=DATA_PERIOD_DAYS)).strftime("%d-%m-%Y")

    result = {}
    for symbol in symbols:
        try:
            clean_symbol = symbol.replace(".NS", "")
            df = equity_history(clean_symbol, "EQ", start_date, end_date)

            if df is None or df.empty:
                continue

            # Rename columns to match unified format
            df = df.rename(columns={
                "CH_CLOSING_PRICE": "Close",
                "CH_OPENING_PRICE": "Open",
                "CH_TRADE_HIGH_PRICE": "High",
                "CH_TRADE_LOW_PRICE": "Low"
            })

            # Ensure we have the required columns
            if "Close" in df.columns:
                result[symbol] = df[["Close", "Open", "High", "Low"]].copy()
        except Exception as e:
            print(f"  NSEPython: Failed to fetch {symbol}: {e}")
            continue

    return result


def get_stock_data_nsemine(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """
    Fallback 2: nsemine historical module.
    Returns dict mapping symbol to DataFrame with Close, Open, High, Low columns.
    """
    if not NSEMINE_AVAILABLE:
        raise ImportError("nsemine is not installed")

    end_date = datetime.now()
    start_date = end_date - timedelta(days=DATA_PERIOD_DAYS)

    result = {}
    for symbol in symbols:
        try:
            clean_symbol = symbol.replace(".NS", "")
            df = historical.get_historical_data(
                clean_symbol,
                start_date.strftime("%Y-%m-%d"),
                end_date.strftime("%Y-%m-%d")
            )

            if df is None or df.empty:
                continue

            # nsemine typically uses lowercase column names
            column_mapping = {}
            for col in df.columns:
                col_lower = col.lower()
                if "close" in col_lower:
                    column_mapping[col] = "Close"
                elif "open" in col_lower:
                    column_mapping[col] = "Open"
                elif "high" in col_lower:
                    column_mapping[col] = "High"
                elif "low" in col_lower:
                    column_mapping[col] = "Low"

            df = df.rename(columns=column_mapping)

            if "Close" in df.columns:
                cols = [c for c in ["Close", "Open", "High", "Low"] if c in df.columns]
                result[symbol] = df[cols].copy()
        except Exception as e:
            print(f"  nsemine: Failed to fetch {symbol}: {e}")
            continue

    return result


def get_stock_data_with_fallback(
    symbols: list[str],
    force_provider: str | None = None
) -> dict[str, pd.DataFrame]:
    """
    Try data providers in priority order until one succeeds.
    Returns dict mapping symbol to DataFrame with OHLC data.

    Args:
        symbols: List of stock symbols (with .NS suffix)
        force_provider: If set, only use this specific provider
    """
    providers: list[tuple[str, Callable[[list[str]], dict[str, pd.DataFrame]]]] = [
        ("yfinance", get_stock_data_yfinance),
        ("nsepython", get_stock_data_nsepython),
        ("nsemine", get_stock_data_nsemine),
    ]

    # Filter to specific provider if requested
    if force_provider:
        providers = [(name, fn) for name, fn in providers if name == force_provider]
        if not providers:
            raise ValueError(f"Unknown provider: {force_provider}")

    print(f"Downloading {len(symbols)} stocks ({DATA_PERIOD_DAYS} days of data)...")

    for name, provider_fn in providers:
        try:
            print(f"Trying {name}...")
            data = provider_fn(symbols)

            # Check if we got enough data (80% success threshold)
            if data and len(data) >= len(symbols) * 0.8:
                print(f"✓ Using {name} ({len(data)}/{len(symbols)} stocks)")
                return data
            elif data:
                print(f"  {name}: Only got {len(data)}/{len(symbols)} stocks, trying next provider...")
            else:
                print(f"  {name}: No data returned, trying next provider...")

        except ImportError as e:
            print(f"✗ {name} not available: {e}")
        except Exception as e:
            print(f"✗ {name} failed: {e}")

    raise RuntimeError("All data providers failed")


def calculate_sma20(close_prices: pd.Series) -> pd.Series:
    """
    Calculate 20-day Simple Moving Average.
    """
    return close_prices.rolling(window=SMA_WINDOW).mean()


def apply_scan_filter(close: float, sma20: float, threshold: float) -> bool:
    """
    Returns True if close price is within ±threshold% of SMA20.
    """
    if pd.isna(close) or pd.isna(sma20) or sma20 == 0:
        return False

    pct_diff = ((close - sma20) / sma20) * 100
    return abs(pct_diff) <= threshold


def send_whatsapp_notification(phone: str, message: str) -> bool:
    """
    Send WhatsApp notification via Meta Graph API.
    """
    url = f"{GRAPH_API_URL}/{WHATSAPP_PHONE_ID}/messages"

    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": phone,
        "type": "text",
        "text": {"preview_url": False, "body": message},
    }

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=30)
        response.raise_for_status()
        print(f"WhatsApp notification sent successfully to {phone}")
        return True
    except requests.exceptions.RequestException as e:
        print(f"Error sending WhatsApp notification: {e}")
        if hasattr(e, "response") and e.response is not None:
            print(f"Response: {e.response.text}")
        return False


def format_notification_message(
    passing_stocks: list[dict], threshold: float
) -> str:
    """
    Format the WhatsApp notification message.
    """
    lines = [
        f"📊 Nifty 50 SMA Alert (±{threshold}%)",
        f"{len(passing_stocks)} stocks near 20-day SMA:",
        "",
    ]

    for stock in passing_stocks:
        symbol = stock["symbol"].replace(".NS", "")
        close = stock["close"]
        sma = stock["sma20"]
        pct = stock["pct_diff"]
        sign = "+" if pct >= 0 else ""
        lines.append(f"{symbol}: ₹{close:,.2f} (SMA: ₹{sma:,.2f}, {sign}{pct:.2f}%)")

    return "\n".join(lines)


def run_scan(
    threshold: float = THRESHOLD_PCT,
    notify: bool = False,
    phones: list[str] | None = None,
    force_provider: str | None = None,
    verbose: bool = True,
) -> dict:
    """
    Run the SMA scan and optionally send notifications.

    Args:
        threshold: Percentage threshold for SMA proximity
        notify: Whether to send WhatsApp notifications
        phones: List of phone numbers for notifications (defaults to NOTIFY_PHONES)
        force_provider: Force a specific data provider
        verbose: Print progress to stdout

    Returns:
        Dict with scan results including stocks_scanned, passing_count, and passing_stocks
    """
    log = print if verbose else lambda *a, **k: None

    # Fetch symbols
    symbols = fetch_nifty50_symbols()

    # Download stock data with fallback providers
    data = get_stock_data_with_fallback(symbols, force_provider=force_provider)

    if not data:
        raise RuntimeError("No data downloaded")

    # Process each stock
    results = []
    for symbol, stock_df in data.items():
        try:
            close_prices = stock_df["Close"]

            # Skip if insufficient data
            if close_prices.dropna().shape[0] < SMA_WINDOW:
                log(f"Warning: Insufficient data for {symbol}, skipping...")
                continue

            # Calculate SMA20
            sma20 = calculate_sma20(close_prices)

            # Get latest values
            latest_close = close_prices.iloc[-1]
            latest_sma20 = sma20.iloc[-1]

            if pd.isna(latest_close) or pd.isna(latest_sma20):
                log(f"Warning: Missing data for {symbol}, skipping...")
                continue

            # Calculate percentage difference
            pct_diff = ((latest_close - latest_sma20) / latest_sma20) * 100

            # Apply filter
            passes = apply_scan_filter(latest_close, latest_sma20, threshold)

            results.append(
                {
                    "symbol": symbol,
                    "close": float(latest_close),
                    "sma20": float(latest_sma20),
                    "pct_diff": float(pct_diff),
                    "passes": passes,
                }
            )

        except KeyError:
            log(f"Warning: No data found for {symbol}, skipping...")
        except Exception as e:
            log(f"Warning: Error processing {symbol}: {e}")

    if not results:
        raise RuntimeError("No stocks processed successfully")

    # Sort by absolute percentage difference
    results.sort(key=lambda x: abs(x["pct_diff"]))

    # Filter passing stocks
    passing_stocks = [r for r in results if r["passes"]]

    # Send notifications if requested
    notifications_sent = 0
    if notify and passing_stocks:
        # Validate required environment variables
        if not WHATSAPP_PHONE_ID or not WHATSAPP_TOKEN:
            log("Error: WHATSAPP_PHONE_ID and WHATSAPP_TOKEN must be set in environment")
            log("Create a .env file or set environment variables. See .env.example")
        else:
            recipients = phones if phones else NOTIFY_PHONES
            if not recipients:
                log("Error: No phone numbers configured. Set NOTIFY_PHONES or use --phone")
            else:
                message = format_notification_message(passing_stocks, threshold)
                for recipient in recipients:
                    log(f"Sending WhatsApp notification to {recipient}...")
                    if send_whatsapp_notification(recipient, message):
                        notifications_sent += 1

    return {
        "stocks_scanned": len(results),
        "passing_count": len(passing_stocks),
        "passing_stocks": passing_stocks,
        "all_results": results,
        "notifications_sent": notifications_sent,
        "timestamp": datetime.now().isoformat(),
    }


def lambda_handler(event, context):
    """
    AWS Lambda entry point.

    Environment variables:
        WHATSAPP_PHONE_ID: WhatsApp Business API phone ID
        WHATSAPP_TOKEN: WhatsApp Business API token
        NOTIFY_PHONES: Comma-separated list of phone numbers
        THRESHOLD_PCT: Percentage threshold (default: 3)
        ENABLE_NOTIFY: Whether to send notifications (default: true)

    Returns:
        Dict with statusCode and body containing scan results
    """
    try:
        threshold = float(os.environ.get("THRESHOLD_PCT", "3"))
        enable_notify = os.environ.get("ENABLE_NOTIFY", "true").lower() == "true"

        print(f"Starting scan with threshold={threshold}%, notify={enable_notify}")

        result = run_scan(
            threshold=threshold,
            notify=enable_notify,
            verbose=True,
        )

        print(f"Scan complete: {result['passing_count']}/{result['stocks_scanned']} stocks passing")

        return {
            "statusCode": 200,
            "body": json.dumps({
                "message": "Scan completed successfully",
                "stocks_scanned": result["stocks_scanned"],
                "passing_count": result["passing_count"],
                "passing_stocks": [s["symbol"].replace(".NS", "") for s in result["passing_stocks"]],
                "notifications_sent": result["notifications_sent"],
                "timestamp": result["timestamp"],
            }),
        }

    except Exception as e:
        print(f"Error during scan: {e}")
        return {
            "statusCode": 500,
            "body": json.dumps({
                "error": str(e),
                "timestamp": datetime.now().isoformat(),
            }),
        }


def main():
    parser = argparse.ArgumentParser(
        description="Scan Nifty 50 stocks for closing near 20-day SMA"
    )
    parser.add_argument(
        "--threshold",
        type=float,
        default=THRESHOLD_PCT,
        help=f"Percentage threshold for SMA proximity (default: {THRESHOLD_PCT}%%)",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        help="Send WhatsApp notification if stocks found",
    )
    parser.add_argument(
        "--phone",
        type=str,
        action="append",
        default=None,
        help=(
            "Phone number for WhatsApp notification (with country code, e.g., "
            "919876543210). Can be passed multiple times to notify multiple "
            "numbers. Defaults to the built-in NOTIFY_PHONES list."
        ),
    )
    parser.add_argument(
        "--provider",
        type=str,
        choices=["yfinance", "nsepython", "nsemine"],
        default=None,
        help="Force a specific data provider (default: auto-fallback chain)",
    )

    args = parser.parse_args()

    # Run the scan
    try:
        result = run_scan(
            threshold=args.threshold,
            notify=args.notify,
            phones=args.phone,
            force_provider=args.provider,
            verbose=True,
        )
    except RuntimeError as e:
        print(f"Error: {e}")
        sys.exit(1)

    results = result["all_results"]
    passing_stocks = result["passing_stocks"]

    # Prepare table data for full results
    full_table = []
    for r in results:
        status = "✓ PASS" if r["passes"] else "✗ FAIL"
        sign = "+" if r["pct_diff"] >= 0 else ""
        full_table.append(
            [
                r["symbol"].replace(".NS", ""),
                f"{r['close']:.2f}",
                f"{r['sma20']:.2f}",
                f"{sign}{r['pct_diff']:.2f}%",
                status,
            ]
        )

    # Print full results
    print(f"\n{'=' * 60}")
    print(f"=== FULL SCAN RESULTS ({len(results)} stocks) ===")
    print(f"{'=' * 60}\n")
    print(
        tabulate(
            full_table,
            headers=["Symbol", "Close", "SMA20", "% Diff", "Status"],
            tablefmt="simple",
        )
    )

    # Print passing stocks
    print(f"\n{'=' * 60}")
    print(f"=== PASSING STOCKS ({len(passing_stocks)} found) ===")
    print(f"{'=' * 60}\n")

    if passing_stocks:
        passing_table = []
        for r in passing_stocks:
            sign = "+" if r["pct_diff"] >= 0 else ""
            passing_table.append(
                [
                    r["symbol"].replace(".NS", ""),
                    f"{r['close']:.2f}",
                    f"{r['sma20']:.2f}",
                    f"{sign}{r['pct_diff']:.2f}%",
                ]
            )

        print(
            tabulate(
                passing_table,
                headers=["Symbol", "Close", "SMA20", "% Diff"],
                tablefmt="simple",
            )
        )
    else:
        print(f"No stocks found within ±{args.threshold}% of 20-day SMA")

    print(f"\nScan completed at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")


if __name__ == "__main__":
    main()
