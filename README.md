# Price Alert Telegram Bot

[![Tests](https://github.com/leandrososa/stock-alerts/actions/workflows/tests.yml/badge.svg)](https://github.com/leandrososa/stock-alerts/actions/workflows/tests.yml)

**English** | [Español](README.es.md)

A free, self-hosted Telegram bot that notifies you when US stocks, Argentine stocks (BYMA), cryptocurrencies or Argentine dollar rates cross a price you choose.

## Features

- Up to 100 active alerts per user by default (`MAX_ALERTS_PER_USER`), on any number of assets
- Four markets: US stocks, Argentina (BYMA), crypto and Argentine dollar rates (MEP, CCL, blue...)
- "Above" and "below" alerts, several at once in a single command
- Repeating alerts that notify you every time the price crosses the target
- Push notifications through Telegram, with buttons to re-arm, set the next level or check the price
- BYMA prices also shown in US dollars at the MEP rate
- Manage alerts from Telegram or from the command line
- Free data sources: Yahoo Finance, CoinGecko and DolarApi
- Single process with a SQLite database, no extra services needed

## Supported Assets

| Market | Example symbols | Source |
|--------|-----------------|--------|
| 🇺🇸 US stocks | `AAPL`, `TSLA`, `NVDA` | Yahoo Finance |
| 🇦🇷 Argentina | `GGAL.BA`, `YPFD.BA`, `PAMP.BA` | Yahoo Finance |
| 🪙 Crypto | `$BTC`, `$ETH`, `$SOL` | CoinGecko |
| 💵 Argentine dollar | `USD.MEP`, `USD.CCL`, `USD.BLUE`, `USD.OFICIAL`, `USD.MAYORISTA`, `USD.CRIPTO`, `USD.TARJETA` | [DolarApi](https://dolarapi.com) |

Prefix crypto symbols with `$`. Without it, a ticker of up to five letters is always a US stock, even when a coin shares it: `LTC` is LTC Properties and `BTC` is the Grayscale Bitcoin Mini Trust ETF. Full coin names such as `BITCOIN` work without the prefix. Common coins are recognized by ticker (`$BTC`, `$HBAR`, ...). For any other coin, use its CoinGecko ID, the last part of its CoinGecko URL (for example `$render-token`).

Dollar rates need the `USD.` prefix (`DOLAR.MEP` also works), because names like `CCL` are also US tickers. Alerts on dollar rates use the sell price, in ARS.

## Quick Start

### Requirements

- Python 3.10 or newer, or Docker
- A Telegram account

### 1. Create a Telegram bot

1. Open Telegram and start a chat with [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the instructions.
3. Copy the **bot token** (it looks like `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`).

### 2. Run locally

```bash
git clone https://github.com/leandrososa/stock-alerts.git
cd stock-alerts

python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # then set TELEGRAM_BOT_TOKEN in .env
python -m bot.main
```

Open your bot in Telegram and send `/start`.

### 3. Run with Docker

```bash
docker build -t price-alert-bot .
docker run -d \
  --name alert-bot \
  --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/storage:/app/storage" \
  price-alert-bot
```

The database is stored in `./storage`, so alerts survive container restarts and rebuilds. To back it up, stop the bot first and copy every `alerts.db*` file: SQLite keeps recent changes in `alerts.db-wal` until it folds them into `alerts.db`.

The bot runs as an unprivileged user (UID 10001). On startup the container gives it `/app/storage`, including files that older root-run images left there, so on the host `./storage` ends up owned by UID 10001.

## Bot Commands

| Command | Description | Example |
|---------|-------------|---------|
| `/start` | Welcome message | `/start` |
| `/help` | Show all commands | `/help` |
| `/add` | Create one or more alerts | `/add AAPL above 150` |
| `/list` (`/alerts`) | Show your active alerts | `/list` |
| `/listgroup` | Show your alerts grouped by asset | `/listgroup` |
| `/remove` (`/delete`) | Delete an alert by ID | `/remove 5` |
| `/clear` | Delete all your alerts | `/clear` |
| `/price` (`/p`) | Check the current price | `/price TSLA` |
| `/dolar` (`/usd`) | Argentine dollar rates | `/dolar` |
| `/stats` | Bot statistics | `/stats` |

### Examples

```text
/add AAPL above 180                  # US stock
/add GGAL.BA below 500               # Argentine stock (price in ARS)
/add $BTC above 50000                # Bitcoin
/add $ETH below 3000                 # Ethereum
/add AAPL 140 160                    # Range: below 140 and above 160
/add $BTC above 52000 below 48000    # Range with explicit directions
/add GGAL below 33.5 30 above 45     # Three alerts: each direction applies to the prices after it
/add $BTC above 100000 repeat        # Notify every time Bitcoin crosses $100k
/add USD.MEP above 1600              # Dollar MEP above 1600 ARS
/price $HBAR                         # Less common crypto
/price NVDA                          # NVIDIA price
/price GGAL.BA                       # Price in ARS and its USD value at the MEP rate
```

### Repeating alerts and buttons

A normal alert fires once and is then deactivated. Add `repeat` to keep it: after it fires, it waits until the price moves back past the target by `REARM_MARGIN_PERCENT` (1% by default) and then fires again the next time the price crosses. The margin avoids a flood of messages when the price hovers around the target. Use `/remove` to stop a repeating alert.

Every alert message has buttons:

- **🔁 Re-arm**: turn a fired alert back on. Like a repeating alert, it waits for the price to move back first.
- **📈 New at +5%** / **📉 New at -5%**: create the next alert 5% beyond the target, or beyond the current price if it has gone further.
- **🗑 Delete**: stop a repeating alert.
- **💰 Price**: show the current price.

In `/list`, 🔁 marks repeating alerts and "waiting to re-arm" marks alerts that fired and wait for the price to move back.

## Command Line

You can also manage alerts from the terminal. The CLI writes to the same database as the bot, so the running bot picks up new alerts and sends the notifications to Telegram.

Set `TELEGRAM_CHAT_ID` to your Telegram user ID (you can get it from [@userinfobot](https://t.me/userinfobot)), or pass `--chat-id`:

```bash
python -m bot.cli add AAPL above 180
python -m bot.cli add '$BTC' 48000 52000    # quote $ symbols in the shell
python -m bot.cli add GGAL below 33.5 30 above 45 repeat
python -m bot.cli list
python -m bot.cli remove 5
python -m bot.cli --chat-id 123456789 list
```

With Docker, run the same commands inside the container:

```bash
docker exec alert-bot python -m bot.cli --chat-id 123456789 add GGAL.BA below 500
```

## Configuration

Settings are read from environment variables or from a `.env` file (see [.env.example](.env.example)).

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `TELEGRAM_BOT_TOKEN` | Yes | – | Bot token from BotFather |
| `TELEGRAM_CHAT_ID` | No | – | Default chat ID for the CLI |
| `ALLOWED_USER_IDS` | No | – | Telegram user IDs allowed to use the bot, separated by commas. Unset: anyone who finds the bot can use it. Anyone else gets a message with their own user ID |
| `MAX_ALERTS_PER_USER` | No | `100` | Most active alerts one user can have. `0` for no limit |
| `CHECK_INTERVAL_SECONDS` | No | `120` | How often prices are checked, in seconds |
| `DATABASE_PATH` | No | `alerts.db` | SQLite database path (`/app/storage/alerts.db` in Docker) |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `REARM_MARGIN_PERCENT` | No | `1` | How far (in %) the price must move back past the target before a fired alert can fire again |
| `COINGECKO_API_KEY` | No | – | CoinGecko API key for higher rate limits |
| `COINGECKO_API_BASE_URL` | No | – | CoinGecko API URL. Use `https://api.coingecko.com/api/v3` for Demo keys |
| `COINGECKO_API_KEY_TYPE` | No | `auto` | `demo`, `pro` or `auto` |

The bot works without a CoinGecko key. A free [Demo key](https://www.coingecko.com/en/api) gives you more reliable rate limits.

## Deployment

The bot uses long polling, so it needs a machine that stays on all the time but no public ports or domain. The best free option is the [Oracle Cloud Always Free](https://www.oracle.com/cloud/free/) tier: since mid-2026 it includes up to 2 ARM cores and 12 GB of RAM (down from 4 cores and 24 GB), which is far more than this bot needs. It never sleeps and keeps the SQLite database on a persistent disk. Oracle may reclaim Always Free instances that sit almost idle for a week; upgrading the account to Pay As You Go removes that risk, and you are still not charged while you stay within the free limits. If you'd rather avoid Oracle's sign-up and capacity issues, a small paid VPS (such as Hetzner, about €4/month) runs the same Docker setup. Free platforms that put apps to sleep, like Render's free tier, will miss alerts.

See [DEPLOY_ORACLE.md](DEPLOY_ORACLE.md) for a step-by-step guide.

## How It Works

```text
┌──────────────┐        ┌────────────────────┐        ┌─────────────────────┐
│   Telegram   │ ◀────▶ │     Python bot     │ ◀────▶ │     Price APIs      │
│ (your phone) │        │ - Command handlers │        │ - Yahoo (US, AR)    │
└──────────────┘        │ - Alert checker    │        │ - CoinGecko (crypto)│
                        │ - SQLite database  │        │ - DolarApi (dollar) │
                        └────────────────────┘        └─────────────────────┘
```

Every `CHECK_INTERVAL_SECONDS`, the bot fetches the prices of all assets with active alerts. When an alert is triggered, it sends you a Telegram message and marks the alert as done, or, for repeating alerts, waits for the price to move back before it can fire again.

Alerts and their state (fired, waiting to re-arm, message not sent yet) are stored in the SQLite database, so nothing is lost when the bot restarts. If a message can't be sent, for example because the bot was stopped or Telegram was unreachable at that moment, it is sent on a later check, marked as delayed, for up to 24 hours. After a restart the bot checks prices right away. The startup log shows the database path and how many active alerts it loaded.

## Data Freshness

| Market | Typical delay |
|--------|---------------|
| US stocks | ~15 minutes |
| Argentina | ~15 minutes |
| Crypto | ~1–5 minutes |
| Dollar rates | A few minutes during market hours |

Real-time stock data requires paid subscriptions. For personal price alerts, the free data is usually enough.

## Limitations

- Yahoo Finance data is unofficial and may be delayed or briefly unavailable.
- CoinGecko's free API has rate limits (about 30 calls per minute with a Demo key).
- Alerts are only checked while the bot is running.

## Development

```bash
pip install -r requirements-dev.txt

# Run the tests (no network access or Telegram token needed)
pytest

# Run the bot with debug logging
LOG_LEVEL=DEBUG python -m bot.main
```

Tests run automatically on GitHub Actions for every push and pull request.

Project layout:

```text
bot/       Telegram handlers, alert checker, database and CLI
data/      Price fetchers and symbol detection
tests/     Test suite (pytest)
config.py  Settings loaded from the environment
```

## License

[MIT](LICENSE)
