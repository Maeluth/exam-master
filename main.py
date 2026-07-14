import os
import sys
import time
import logging
import signal
import traceback

import telebot

from config import BOT_TOKEN, LOG_FILE
from connection import ConnectionManager
from data import PlayerStatsManager, ReviewsManager, AdManager
from games import GameManager
from handlers import init as handlers_init, register_handlers

logger = logging.getLogger(__name__)


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(LOG_FILE, encoding='utf-8'),
            logging.StreamHandler(sys.stdout)
        ]
    )


def main():
    setup_logging()
    logger.info("ExamMaster v3.0.11 starting...")

    if not BOT_TOKEN:
        logger.error("BOT_TOKEN environment variable not set!")
        sys.exit(1)

    conn = ConnectionManager(BOT_TOKEN)
    stats = PlayerStatsManager()
    reviews = ReviewsManager()
    ad = AdManager()
    game = GameManager()

    bot = telebot.TeleBot(BOT_TOKEN)

    ad.set_connection_manager(conn)
    game.set_bot(bot)

    handlers_init(bot, conn, game, ad, stats, reviews)
    register_handlers(bot)

    if not conn.connect(bot):
        logger.error("Failed to connect to Telegram API")
        sys.exit(1)
    conn.start_health_check()

    def signal_handler(signum, frame):
        logger.info(f"Received signal {signum}, shutting down...")
        conn.disconnect()
        conn.stop_health_check()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, signal_handler)

    while True:
        try:
            if not conn.is_connected or not conn.check_connection():
                logger.warning("Connection lost, reconnecting...")
                if not conn.connect():
                    logger.error("Failed to reconnect, waiting...")
                    time.sleep(30)
                    continue

            logger.info("Starting polling...")
            bot.polling(none_stop=True, timeout=30)

        except KeyboardInterrupt:
            logger.info("Stop signal received")
            break

        except Exception as e:
            logger.error(f"Unexpected error: {e}")
            logger.error(traceback.format_exc())
            time.sleep(10)
            continue

    logger.info("Bot shutdown")
    conn.disconnect()
    conn.stop_health_check()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        logger.error(f"Critical error: {e}")
        logger.error(traceback.format_exc())
