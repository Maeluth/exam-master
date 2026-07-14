# ExamMaster v3.0.7

Telegram quiz bot with encrypted file storage and session-based exam management.

## Quick Start

```bash
pip install -r requirements.txt
# Set BOT_TOKEN environment variable
python main.py
```

## Features

- Telegram bot interface (@your_bot)
- Multiple quiz modes (exam, practice, timed)
- Encrypted file storage for exam materials
- Session management with progress tracking
- Score history and statistics

## Project Structure

```
├── main.py          # Entry point, initialization, main loop
├── config.py        # Configuration constants
├── connection.py    # ConnectionManager (reconnection, health check)
├── crypto.py        # AES file encryption/decryption
├── data.py          # PlayerStats, Reviews, Ad managers
├── games.py         # GameManager, OnlineBattleManager, questions
├── handlers.py      # All bot command handlers
└── requirements.txt # Dependencies
```

## Configuration

Set the following environment variables:
- `BOT_TOKEN` — Telegram bot token from @BotFather

## Requirements

- Python 3.8+
- `telebot`, `cryptography`, `tqdm`
