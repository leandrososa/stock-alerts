# Price Alert Telegram Bot

A free, self-hosted price alert bot for US stocks, Argentina stocks, and cryptocurrency.

## Features

- **Unlimited alerts** on unlimited assets
- **Three markets**: US stocks, Argentina (BYMA), Crypto
- **Two alert types**: Price above / Price below
- **Push notifications** via Telegram
- **Free APIs**: Yahoo Finance + CoinGecko

## Supported Assets

| Market | Example Symbols | Source |
|--------|-----------------|--------|
| 🇺🇸 US Stocks | `AAPL`, `TSLA`, `NVDA` | Yahoo Finance |
| 🇦🇷 Argentina | `GGAL.BA`, `YPFD.BA`, `PAMP.BA` | Yahoo Finance |
| 🪙 Crypto | `$BTC`, `$ETH`, `$SOL` | CoinGecko |

## Quick Start

### 1. Create a Telegram Bot

1. Open Telegram and search for `@BotFather`
2. Send `/newbot` and follow the instructions
3. Save the **bot token** (looks like `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`)

### 2. Run Locally

```bash
# Clone or create the project
cd stock-alerts

# Create virtual environment
python -m venv venv
source venv/bin/activate  # Linux/Mac
# or: venv\Scripts\activate  # Windows

# Install dependencies
pip install -r requirements.txt

# Set environment variables
cp .env.example .env
# Edit .env and add your TELEGRAM_BOT_TOKEN

# Run the bot
python -m bot.main
```

### 3. Deploy to Oracle Cloud (Free, 24/7)

**Recommended for production** - Oracle Cloud offers the best free tier with always-on instances.

See [DEPLOY_ORACLE.md](./DEPLOY_ORACLE.md) for complete step-by-step instructions.

**Quick summary:**
1. Create Oracle Cloud account (credit card for verification only)
2. Create ARM instance (4 CPU, 24 GB RAM, 200 GB storage)
3. SSH into instance
4. Install Docker and run the bot

### 4. Deploy to Render (Free, but sleeps)

⚠️ **Not recommended** - Render's free tier sleeps after 15 min inactivity.

1. Push this repo to GitHub
2. Go to [Render.com](https://render.com) and sign up
3. Click "New" → "Web Service"
4. Connect your GitHub repo
5. Configure:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `python -m bot.main`
   - **Environment Variable**: `TELEGRAM_BOT_TOKEN=your_token`
6. Deploy!

## Bot Commands

| Command | Description | Example |
|---------|-------------|---------|
| `/start` | Welcome message | `/start` |
| `/help` | Show all commands | `/help` |
| `/add` | Create an alert (supports ranges) | `/add AAPL above 150` |
| `/list` | Show your alerts | `/list` |
| `/listgroup` | Show your alerts grouped by asset | `/listgroup` |
| `/remove` | Delete an alert | `/remove 5` |
| `/price` | Check current price | `/price TSLA` |
| `/clear` | Delete all alerts | `/clear` |
| `/stats` | Bot statistics | `/stats` |

## Examples

```
/add AAPL above 180          # US stock
/add GGAL.BA below 500       # Argentina stock  
/add $BTC above 50000        # Bitcoin
/add $ETH below 3000         # Ethereum
/add AAPL 160 140            # Range (auto below/above)
/add $BTC above 52000 below 48000  # Range (explicit)
/price $HBAR                 # Less common crypto (use $ prefix)
/price NVDA                  # Check NVIDIA price
```

## Command Line

Alerts can also be managed from the command line. They are stored in the same
database the bot uses, so the running bot picks them up and notifies you on Telegram.

Set `TELEGRAM_CHAT_ID` (your Telegram user ID, e.g. from `@userinfobot`) or pass `--chat-id`:

```bash
python -m bot.cli add AAPL above 180
python -m bot.cli add '$BTC' 48000 52000     # quote $ symbols in the shell
python -m bot.cli list
python -m bot.cli remove 5
python -m bot.cli --chat-id 123456789 list

# Inside the Docker container
docker exec alert-bot python -m bot.cli --chat-id 123456789 add GGAL.BA below 500
```

## Environment Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `TELEGRAM_BOT_TOKEN` | ✅ | - | Your bot token from BotFather |
| `TELEGRAM_CHAT_ID` | ❌ | - | Default chat ID for the command line (`bot.cli`) |
| `CHECK_INTERVAL_SECONDS` | ❌ | 120 | How often to check prices (seconds) |
| `DATABASE_PATH` | ❌ | alerts.db | SQLite database file path |
| `LOG_LEVEL` | ❌ | INFO | Logging level (DEBUG, INFO, WARNING) |
| `COINGECKO_API_KEY` | ❌ | - | CoinGecko API key for higher limits |
| `COINGECKO_API_BASE_URL` | ❌ | - | CoinGecko API base URL (use `https://api.coingecko.com/api/v3` for Demo keys) |
| `COINGECKO_API_KEY_TYPE` | ❌ | auto | CoinGecko key type: `demo`, `pro`, or `auto` |

## Architecture

```
┌─────────────────┐     ┌──────────────────┐     ┌─────────────────┐
│   Telegram      │────▶│   Python Bot     │────▶│  Price APIs     │
│   (Your Phone)  │◀────│   (Free Hosting) │◀────│  - Yahoo (US/AR)│
└─────────────────┘     └──────────────────┘     │  - CoinGecko    │
                        │  - SQLite DB      │     └─────────────────┘
                        │  - Alert Engine   │
                        └──────────────────┘
```

## Data Freshness

| Market | Update Frequency | Latency |
|--------|------------------|---------|
| US Stocks | Check interval | ~15 min delayed |
| Argentina | Check interval | ~15 min delayed |
| Crypto | Check interval | ~1-5 min |

**Note**: Real-time stock data requires paid subscriptions. For most personal use cases, this free setup is sufficient.

## Free Hosting Options

| Platform | Free Tier | Always-On? | Notes |
|----------|-----------|------------|-------|
| [Oracle Cloud](./DEPLOY_ORACLE.md) | 4 CPU + 24GB RAM | ✅ Yes | **Recommended** - Never sleeps |
| [Render](https://render.com) | 750 hrs/month | ❌ Sleeps | Not suitable for alerts |
| [Railway](https://railway.app) | $5/month | ✅ Yes | Not free anymore |
| [Fly.io](https://fly.io) | ~$2-3/month | ✅ Yes | Small cost for 24/7 |

## Development

```bash
# Install dev dependencies
pip install -r requirements.txt

# Run with debug logging
LOG_LEVEL=DEBUG python -m bot.main

# Run tests (when available)
pytest
```

## Limitations

- Yahoo Finance data is unofficial and may have delays
- CoinGecko free tier: 30 calls/minute
- Argentina stocks via Yahoo Finance have ~15 min delay
- Free hosting platforms may sleep after inactivity

## License

MIT
