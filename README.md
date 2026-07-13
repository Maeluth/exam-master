# ExamMaster

Telegram quiz bot with encrypted file storage and session-based exam management.

## Quick Start

```bash
pip install -r requirements.txt
# Set BOT_TOKEN environment variable
python ExamMaster.v.2.1.5.9479.py
```

## Features

- Telegram bot interface (@your_bot)
- Multiple quiz modes (exam, practice, timed)
- Encrypted file storage for exam materials
- Session management with progress tracking
- Score history and statistics

## Configuration

Set the following environment variables:
- `BOT_TOKEN` — Telegram bot token from @BotFather

## Requirements

- Python 3.8+
- `telebot`, `cryptography`, `tqdm`
