import time
import logging
import threading

import telebot
from telebot import apihelper

from config import CONNECTION_TIMEOUT, MAX_RECONNECT_ATTEMPTS, RECONNECT_DELAY, HEALTH_CHECK_INTERVAL

logger = logging.getLogger(__name__)


class ConnectionManager:
    def __init__(self, bot_token: str):
        self.bot_token = bot_token
        self.bot = None
        self.is_connected = False
        self.reconnect_attempts = 0
        self.last_health_check = time.time()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._health_check_thread = None

    def create_bot(self):
        try:
            bot = telebot.TeleBot(self.bot_token)
            apihelper.SESSION_TIMEOUT = CONNECTION_TIMEOUT
            apihelper.READ_TIMEOUT = CONNECTION_TIMEOUT
            return bot
        except Exception as e:
            logger.error(f"Error creating bot: {e}")
            return None

    def check_connection(self) -> bool:
        with self._lock:
            try:
                if not self.bot:
                    return False
                self.bot.get_me()
                return True
            except Exception as e:
                logger.warning(f"Connection check failed: {e}")
                return False

    def connect(self, existing_bot=None) -> bool:
        with self._lock:
            try:
                if existing_bot:
                    self.bot = existing_bot
                elif not self.bot:
                    self.bot = self.create_bot()
                    if not self.bot:
                        return False

                if self.check_connection():
                    self.is_connected = True
                    self.reconnect_attempts = 0
                    logger.info("Successfully connected to Telegram API")
                    return True
                else:
                    self.is_connected = False
                    return False

            except Exception as e:
                logger.error(f"Connection error: {e}")
                self.is_connected = False
                return False

    def reconnect(self) -> bool:
        with self._lock:
            if self.reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                logger.error("Max reconnection attempts reached")
                return False

            self.reconnect_attempts += 1
            delay = RECONNECT_DELAY * (2 ** (self.reconnect_attempts - 1))
            delay = min(delay, 300)

            logger.info(f"Reconnection attempt {self.reconnect_attempts}/{MAX_RECONNECT_ATTEMPTS} in {delay}s...")
            time.sleep(delay)

            return self.connect()

    def start_health_check(self):
        def health_check_loop():
            while not self._stop_event.is_set():
                try:
                    if not self.check_connection():
                        logger.warning("Connection to Telegram API lost")
                        self.is_connected = False
                        if not self.reconnect():
                            logger.error("Failed to restore connection")
                    else:
                        self.is_connected = True
                        self.reconnect_attempts = 0

                    self.last_health_check = time.time()

                except Exception as e:
                    logger.error(f"Health check error: {e}")

                self._stop_event.wait(HEALTH_CHECK_INTERVAL)

        if not self._health_check_thread or not self._health_check_thread.is_alive():
            self._health_check_thread = threading.Thread(target=health_check_loop, daemon=True)
            self._health_check_thread.start()
            logger.info("Health check monitor started")

    def stop_health_check(self):
        self._stop_event.set()
        if self._health_check_thread and self._health_check_thread.is_alive():
            self._health_check_thread.join(timeout=5)
        logger.info("Health check monitor stopped")

    def disconnect(self):
        with self._lock:
            try:
                if self.bot:
                    self.bot.stop_polling()
                self.is_connected = False
                logger.info("Disconnected from Telegram API")
            except Exception as e:
                logger.error(f"Disconnect error: {e}")

    def _safe_send(self, send_fn, chat_id, content, **kwargs):
        max_retries = 3
        for attempt in range(max_retries):
            try:
                if not self.is_connected or not self.check_connection():
                    logger.warning("Connection lost, attempting reconnection...")
                    if not self.reconnect():
                        logger.error("Failed to reconnect")
                        return None
                return send_fn(chat_id, content, **kwargs)
            except Exception as e:
                logger.warning(f"Network error (attempt {attempt + 1}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                else:
                    logger.error("Failed to send after all attempts")
                    return None
        return None

    def safe_send_message(self, chat_id: int, text: str, **kwargs):
        with self._lock:
            bot = self.bot
        if not bot:
            return None
        return self._safe_send(bot.send_message, chat_id, text, **kwargs)

    def safe_send_photo(self, chat_id: int, photo: str, **kwargs):
        with self._lock:
            bot = self.bot
        if not bot:
            return None
        return self._safe_send(bot.send_photo, chat_id, photo, **kwargs)
