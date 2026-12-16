# Alpaca 24/5 Market Data Aggregator (SIP + Blue Ocean ATS)
This project combines Alpaca's Securities information processor (SIP) and Blue ocean after hours trading session/BOATS Business Orchestration and Automation Technologies feeds to generate continuous 24/5 market data for SPY. Currently functional for active trading sessions, though slightly buggy—still fine-tuning the weekend halt timing logic to prevent stale data or gap errors between Friday's close and Sunday's reopen.

This code uses the [Alpaca Market Data API](https://alpaca.markets/data "Alpaca Market Data API") to concatenate standard U.S. equities data from the **SIP** (`feed="sip"`) with overnight trading data from **Blue Ocean ATS** (`feed="boats"` or `feed="overnight"`), producing a continuous **24/5 market data stream**.

## Overview

By stitching together Alpaca's SIP feed (Pre-Market, Regular Trading Hours, and After-Hours) with Alpaca's Blue Ocean ATS feed (Overnight sessions), this program outputs a smooth, unified dataset running from Sunday at 8:00 PM ET through Friday at 8:00 PM ET.

### ⚠️ Data Accuracy & Caveats
While concatenating these two feeds provides an uninterrupted 24/5 timeline, **the combined output is not 100% accurate** compared to a single consolidated exchange tape:
* **Indicative Overnight Pricing:** Blue Ocean ATS operates with lower liquidity and wider bid-ask spreads than standard SIP hours. Depending on your Alpaca plan, overnight data may also reflect indicative quotes or 15-minute delayed trades adjusted to the spread.
* **Session Transition Handoffs:** Brief micro-gaps, price jumps, or overlapping ticks can occur during the 8:00 PM ET handoff (SIP After-Hours → BOATS Overnight) and the 4:00 AM ET handoff (BOATS Overnight → SIP Pre-Market).
* **Subscription Tiers:** Real-time `sip` and `boats` feeds require an **Algo Trader Plus** subscription; free Basic accounts use `iex` and delayed/indicative `overnight` feeds.

---

## Quick Start

### 1. Create your `.env` file
Generate an API key pair from your [Alpaca Dashboard](https://alpaca.markets "Alpaca Dashboard") (either Paper or Live), then create a `.env` file in the root directory of the project:

```bash
touch .env
```

Add your Alpaca credentials to the `.env` file:

```env
APCA_API_KEY_ID=your_alpaca_api_key_here
APCA_API_SECRET_KEY=your_alpaca_secret_key_here
```
*(Note: If your code explicitly reads `ALPACA_API_KEY` and `ALPACA_SECRET_KEY`, update the variable names accordingly. Always keep `.env` in your `.gitignore`.)*

### 2. Install Dependencies
Install the official `alpaca-py` SDK and `python-dotenv` to load your `.env` credentials:

```bash
pip install alpaca-py python-dotenv pandas or pip install -r requirements.txt
```

### 3. Run the Program
Execute the main script. The program will load your Alpaca keys from `.env`, fetch both the `sip` and `boats` feeds, and output the concatenated 24/5 dataset:

```bash
python main.py
```

---

## Alpaca Feed Schedule (ET)

| Session | Time Window (Eastern Time) | Alpaca Feed Parameter |
| :--- | :--- | :--- |
| **Overnight** | 8:00 PM – 4:00 AM (Sun–Fri) | `boats` (or `overnight`) |
| **Pre-Market** | 4:00 AM – 9:30 AM (Mon–Fri) | `sip` |
| **Regular Hours** | 9:30 AM – 4:00 PM (Mon–Fri) | `sip` |
| **After-Hours** | 4:00 PM – 8:00 PM (Mon–Fri) | `sip` |

