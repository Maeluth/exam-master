from telebot import apihelper, types
import random
import time
import os
import json
import logging
import hashlib
from io import BytesIO
from tqdm import tqdm
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.backends import default_backend
from typing import Dict, Any, Optional
import threading
import uuid
from datetime import datetime
import re
import requests
import socket
from urllib3.exceptions import NewConnectionError, MaxRetryError
import urllib3
from requests.exceptions import ConnectionError, Timeout, RequestException
import signal
import sys
import traceback

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)
logger = logging.getLogger(__name__)

# Конфигурация
BOT_TOKEN = os.getenv('BOT_TOKEN')
AD_IMAGE_URL = 'https://imgfoto.host/i/xy8wnL'
AD_COUNTDOWN_SECONDS_ACTIVE = 8  # Время рекламы для активных игроков
AD_COUNTDOWN_SECONDS_PASSIVE = 0  # Реклама не исчезает для пассивных игроков
QUESTION_TIMEOUT = 45  # Таймер на 45 секунд для ответа

# Настройки переподключения
MAX_RECONNECT_ATTEMPTS = 10
RECONNECT_DELAY = 5  # секунд
CONNECTION_TIMEOUT = 30
HEALTH_CHECK_INTERVAL = 60  # секунд

# Настройки системы рекламы
AD_SCALE_MAX = 100  # Максимальная шкала рекламы (100%)
AD_SCALE_COMMAND_INCREMENT = 5  # Прирост шкалы за команду
AD_SCALE_PASSIVE_INCREMENT = 1  # Прирост шкалы раз в 14:24 для пассивных
AD_PASSIVE_INTERVAL = 864  # 14 минут 24 секунды (1/100 от 24 часов)
AD_PASSIVE_TIMEOUT = 900  # 15 минут неактивности для перехода в пассивный режим

# Константы для шифрования
MAX_FILE_SIZE = 1 * 1024 * 1024 * 1024  # 1 GB
CHUNK_SIZE = 4 * 1024 * 1024  # 4 MB
FILE_SIGNATURE = b'CRYPTED6'

SUPPORTED_EXTENSIONS = {
    'images': ['jpg', 'jpeg', 'png', 'gif'],
    'documents': ['pdf', 'doc', 'docx', 'txt', 'rtf'],
    'archives': ['zip', 'rar', '7z'],
    'audio': ['mp3', 'wav', 'ogg'],
    'video': ['mp4', 'mov', 'avi', 'mkv']
}

FILE_SIGNATURES = {
    # Изображения
    b'\xFF\xD8\xFF': 'jpg',
    b'\x89PNG': 'png',
    b'GIF87a': 'gif',
    b'GIF89a': 'gif',
    # Документы
    b'\x25\x50\x44': 'pdf',
    b'\xD0\xCF\x11\xE0': 'doc',
    b'\xEF\xBB\xBF': 'txt',
    b'{\\rtf': 'rtf',
    # Архивы
    b'\x50\x4B\x03\x04': 'zip',
    b'\x52\x61\x72\x21': 'rar',
    b'\x37\x7A\xBC\xAF': '7z',
    # Аудио
    b'\x49\x44\x33': 'mp3',
    b'\x57\x41\x56\x45': 'wav',
    b'\x4F\x67\x67': 'ogg',
    # Видео
    b'\x66\x74\x79\x70\x69\x73\x6F\x6D': 'mp4',
    b'\x1A\x45\xDF\xA3': 'mkv',
    b'\x00\x00\x00\x18': 'mov'
}

# Менеджер соединения с автоматическим переподключением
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
        """Создать экземпляр бота с настройками"""
        try:
            bot = telebot.TeleBot(self.bot_token)
            # Настройка таймаутов
            apihelper.SESSION_TIMEOUT = CONNECTION_TIMEOUT
            apihelper.READ_TIMEOUT = CONNECTION_TIMEOUT
            return bot
        except Exception as e:
            logger.error(f"Ошибка создания бота: {e}")
            return None
    
    def check_connection(self) -> bool:
        """Проверить соединение с Telegram API"""
        try:
            if not self.bot:
                return False
            
            # Простая проверка через getMe
            self.bot.get_me()
            return True
        except (ConnectionError, Timeout, RequestException, 
                NewConnectionError, MaxRetryError, 
                telebot.apihelper.ApiTelegramException) as e:
            logger.warning(f"Проверка соединения не удалась: {e}")
            return False
        except Exception as e:
            logger.error(f"Неожиданная ошибка при проверке соединения: {e}")
            return False
    
    def connect(self) -> bool:
        """Подключиться к Telegram API"""
        with self._lock:
            try:
                if self.bot:
                    self.bot.stop_polling()
                
                self.bot = self.create_bot()
                if not self.bot:
                    return False
                
                # Проверяем соединение
                if self.check_connection():
                    self.is_connected = True
                    self.reconnect_attempts = 0
                    logger.info("Успешное подключение к Telegram API")
                    return True
                else:
                    self.is_connected = False
                    return False
                    
            except Exception as e:
                logger.error(f"Ошибка подключения: {e}")
                self.is_connected = False
                return False
    
    def reconnect(self) -> bool:
        """Переподключиться с экспоненциальной задержкой"""
        with self._lock:
            if self.reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                logger.error("Достигнуто максимальное количество попыток переподключения")
                return False
            
            self.reconnect_attempts += 1
            delay = RECONNECT_DELAY * (2 ** (self.reconnect_attempts - 1))  # Экспоненциальная задержка
            delay = min(delay, 300)  # Максимум 5 минут
            
            logger.info(f"Попытка переподключения {self.reconnect_attempts}/{MAX_RECONNECT_ATTEMPTS} через {delay} секунд...")
            time.sleep(delay)
            
            return self.connect()
    
    def start_health_check(self):
        """Запустить мониторинг соединения"""
        def health_check_loop():
            while not self._stop_event.is_set():
                try:
                    if not self.check_connection():
                        logger.warning("Потеряно соединение с Telegram API")
                        self.is_connected = False
                        if not self.reconnect():
                            logger.error("Не удалось восстановить соединение")
                    else:
                        self.is_connected = True
                        self.reconnect_attempts = 0
                    
                    self.last_health_check = time.time()
                    
                except Exception as e:
                    logger.error(f"Ошибка в health check: {e}")
                
                # Ждем до следующей проверки
                self._stop_event.wait(HEALTH_CHECK_INTERVAL)
        
        if not self._health_check_thread or not self._health_check_thread.is_alive():
            self._health_check_thread = threading.Thread(target=health_check_loop, daemon=True)
            self._health_check_thread.start()
            logger.info("Запущен мониторинг соединения")
    
    def stop_health_check(self):
        """Остановить мониторинг соединения"""
        self._stop_event.set()
        if self._health_check_thread and self._health_check_thread.is_alive():
            self._health_check_thread.join(timeout=5)
        logger.info("Остановлен мониторинг соединения")
    
    def disconnect(self):
        """Отключиться от Telegram API"""
        with self._lock:
            try:
                if self.bot:
                    self.bot.stop_polling()
                self.is_connected = False
                logger.info("Отключение от Telegram API")
            except Exception as e:
                logger.error(f"Ошибка отключения: {e}")
    
    def safe_send_message(self, chat_id: int, text: str, **kwargs):
        """Безопасная отправка сообщения с переподключением"""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                if not self.is_connected or not self.check_connection():
                    logger.warning(f"Соединение потеряно, попытка переподключения...")
                    if not self.reconnect():
                        logger.error("Не удалось переподключиться")
                        return None
                
                return self.bot.send_message(chat_id, text, **kwargs)
                
            except (ConnectionError, Timeout, RequestException, 
                    NewConnectionError, MaxRetryError) as e:
                logger.warning(f"Ошибка сети при отправке сообщения (попытка {attempt + 1}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)  # Экспоненциальная задержка
                    continue
                else:
                    logger.error("Не удалось отправить сообщение после всех попыток")
                    return None
                    
            except telebot.apihelper.ApiTelegramException as e:
                logger.error(f"Telegram API ошибка: {e}")
                return None
                
            except Exception as e:
                logger.error(f"Неожиданная ошибка при отправке сообщения: {e}")
                return None
        
        return None
    
    def safe_send_photo(self, chat_id: int, photo: str, **kwargs):
        """Безопасная отправка фото с переподключением"""
        max_retries = 3
        for attempt in range(max_retries):
            try:
                if not self.is_connected or not self.check_connection():
                    logger.warning(f"Соединение потеряно, попытка переподключения...")
                    if not self.reconnect():
                        logger.error("Не удалось переподключиться")
                        return None
                
                return self.bot.send_photo(chat_id, photo, **kwargs)
                
            except (ConnectionError, Timeout, RequestException, 
                    NewConnectionError, MaxRetryError) as e:
                logger.warning(f"Ошибка сети при отправке фото (попытка {attempt + 1}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                else:
                    logger.error("Не удалось отправить фото после всех попыток")
                    return None
                    
            except telebot.apihelper.ApiTelegramException as e:
                logger.error(f"Telegram API ошибка: {e}")
                return None
                
            except Exception as e:
                logger.error(f"Неожиданная ошибка при отправке фото: {e}")
                return None
        
        return None

# Инициализация менеджера соединения
connection_manager = ConnectionManager(BOT_TOKEN)

# Инициализация бота
bot = telebot.TeleBot(BOT_TOKEN)

# Файлы для хранения данных
STATS_FILE = 'player_stats.json'
REVIEWS_FILE = 'reviews.json'

def is_valid_nickname(nickname: str) -> bool:
    """Проверка валидности никнейма (только латиница или кириллица, 3-20 символов)"""
    if not nickname or len(nickname) < 3 or len(nickname) > 20:
        return False
    
    # Проверяем, что никнейм содержит только буквы латиницы или кириллицы, цифры и подчеркивания
    pattern = r'^[a-zA-Zа-яА-ЯёЁ0-9_]+$'
    return bool(re.match(pattern, nickname))

def is_nickname_unique(nickname: str, current_user_id: int, stats_manager) -> bool:
    """Проверка уникальности никнейма"""
    for user_id, user_stats in stats_manager.stats.items():
        if user_stats.get('custom_nickname') == nickname and int(user_id) != current_user_id:
            return False
    return True

class AdManager:
    def __init__(self):
        self.user_ad_scales: Dict[int, int] = {}  # chat_id -> процент заполнения шкалы
        self.user_last_activity: Dict[int, float] = {}  # chat_id -> timestamp последней активности
        self.user_in_game: Dict[int, bool] = {}  # chat_id -> находится ли в игре
        self.passive_timers: Dict[int, threading.Timer] = {}  # Таймеры для пассивной рекламы
        self.ad_messages: Dict[int, int] = {}  # chat_id -> message_id активной рекламы
        
    def update_activity(self, chat_id: int):
        """Обновить время последней активности пользователя"""
        self.user_last_activity[chat_id] = time.time()
        
        # Сбрасываем пассивный таймер
        if chat_id in self.passive_timers:
            self.passive_timers[chat_id].cancel()
            del self.passive_timers[chat_id]
        
        # Запускаем новый пассивный таймер
        timer = threading.Timer(AD_PASSIVE_TIMEOUT, self._start_passive_mode, args=[chat_id])
        timer.start()
        self.passive_timers[chat_id] = timer
    
    def _start_passive_mode(self, chat_id: int):
        """Запуск пассивного режима для пользователя"""
        if chat_id not in self.user_in_game or not self.user_in_game[chat_id]:
            # Запускаем пассивное накопление рекламы
            self._start_passive_ad_accumulation(chat_id)
    
    def _start_passive_ad_accumulation(self, chat_id: int):
        """Запуск накопления рекламы в пассивном режиме"""
        def passive_increment():
            if chat_id in self.user_ad_scales:
                self.user_ad_scales[chat_id] = min(AD_SCALE_MAX, 
                                                 self.user_ad_scales.get(chat_id, 0) + AD_SCALE_PASSIVE_INCREMENT)
                
                # Проверяем, нужно ли показать рекламу
                if self.user_ad_scales[chat_id] >= AD_SCALE_MAX:
                    self._show_passive_ad(chat_id)
                else:
                    # Планируем следующее накопление
                    timer = threading.Timer(AD_PASSIVE_INTERVAL, passive_increment)
                    timer.start()
                    self.passive_timers[chat_id] = timer
        
        # Запускаем первое накопление
        timer = threading.Timer(AD_PASSIVE_INTERVAL, passive_increment)
        timer.start()
        self.passive_timers[chat_id] = timer
    
    def _show_passive_ad(self, chat_id: int):
        """Показать пассивную рекламу (не исчезает)"""
        try:
            ad_text = (
                "📺 ПАССИВНАЯ РЕКЛАМА\n\n"
                "🎯 ExamMaster - ваш помощник в обучении!\n"
                "📈 Улучшайте знания каждый день\n"
                "🔗 Подписывайтесь: https://t.me/ExamMasterNews\n\n"
                "💰 Здесь могла быть ВАША реклама!\n"
                "📞 Свяжитесь с нами для размещения\n\n"
                "⚡ Начните игру, чтобы убрать это сообщение"
            )
            
            try:
                # Удаляем предыдущую рекламу если есть
                if chat_id in self.ad_messages:
                    try:
                        if connection_manager.bot:
                            connection_manager.bot.delete_message(chat_id, self.ad_messages[chat_id])
                    except:
                        pass
                
                ad_message = connection_manager.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
                if ad_message:
                    self.ad_messages[chat_id] = ad_message.message_id
                    self.user_ad_scales[chat_id] = 0  # Сбрасываем шкалу
                
            except Exception as e:
                logger.error(f"Ошибка отправки пассивной рекламы: {e}")
                
        except Exception as e:
            logger.error(f"Ошибка в пассивной рекламе: {e}")
    
    def set_in_game(self, chat_id: int, in_game: bool):
        """Установить статус нахождения в игре"""
        self.user_in_game[chat_id] = in_game
        
        if in_game:
            # Игрок начал игру - убираем пассивную рекламу
            if chat_id in self.ad_messages:
                try:
                    connection_manager.bot.delete_message(chat_id, self.ad_messages[chat_id])
                    del self.ad_messages[chat_id]
                except:
                    pass
            
            # Отменяем пассивные таймеры
            if chat_id in self.passive_timers:
                self.passive_timers[chat_id].cancel()
                del self.passive_timers[chat_id]
        else:
            # Игрок закончил игру - проверяем нужна ли реклама
            if self.user_ad_scales.get(chat_id, 0) >= AD_SCALE_MAX:
                self._show_active_ad(chat_id)
    
    def add_command_usage(self, chat_id: int):
        """Добавить использование команды (увеличить шкалу рекламы)"""
        if chat_id not in self.user_ad_scales:
            self.user_ad_scales[chat_id] = 0
        
        self.user_ad_scales[chat_id] = min(AD_SCALE_MAX, 
                                         self.user_ad_scales[chat_id] + AD_SCALE_COMMAND_INCREMENT)
        
        self.update_activity(chat_id)
    
    def should_show_ad(self, chat_id: int) -> bool:
        """Проверить, нужно ли показать рекламу"""
        return (self.user_ad_scales.get(chat_id, 0) >= AD_SCALE_MAX and 
                not self.user_in_game.get(chat_id, False))
    
    def _show_active_ad(self, chat_id: int):
        """Показать активную рекламу (исчезает через 8 секунд)"""
        try:
            ad_text = (
                "🎯 АКТИВНАЯ РЕКЛАМА\n\n"
                "🎮 Отличная игра! Продолжайте развиваться!\n"
                "📈 ExamMaster - лучший способ учиться\n"
                "🔗 Новости: https://t.me/ExamMasterNews\n\n"
                "💰 Здесь могла быть ВАША реклама!\n"
                "📞 Реклама@ExamMaster.bot\n\n"
                f"⏰ Реклама исчезнет через {AD_COUNTDOWN_SECONDS_ACTIVE} секунд..."
            )
            
            try:
                ad_message = connection_manager.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
                if not ad_message:
                    return
                    
                self.user_ad_scales[chat_id] = 0  # Сбрасываем шкалу
                
                # Анимированный обратный отсчёт
                for i in range(AD_COUNTDOWN_SECONDS_ACTIVE, 0, -1):
                    time.sleep(1)
                    try:
                        new_caption = ad_text.replace(f"⏰ Реклама исчезнет через {AD_COUNTDOWN_SECONDS_ACTIVE} секунд...", 
                                                    f"⏰ Осталось {i} секунд...")
                        if connection_manager.bot:
                            connection_manager.bot.edit_message_caption(
                                chat_id=chat_id,
                                message_id=ad_message.message_id,
                                caption=new_caption
                            )
                    except:
                        pass
                
                # Удаление рекламного сообщения
                try:
                    if connection_manager.bot:
                        connection_manager.bot.delete_message(chat_id, ad_message.message_id)
                except:
                    pass
                    
            except Exception as e:
                logger.error(f"Ошибка отправки активной рекламы: {e}")
                
        except Exception as e:
            logger.error(f"Ошибка в активной рекламе: {e}")
    
    def show_ad_if_needed(self, chat_id: int):
        """Показать рекламу если нужно"""
        if self.should_show_ad(chat_id):
            self._show_active_ad(chat_id)
    
    def get_ad_scale_status(self, chat_id: int) -> str:
        """Получить статус шкалы рекламы"""
        scale = self.user_ad_scales.get(chat_id, 0)
        filled_blocks = scale // 10
        empty_blocks = 10 - filled_blocks
        
        bar = "█" * filled_blocks + "░" * empty_blocks
        return f"📊 Шкала рекламы: {bar} {scale}%"

# Создание экземпляра менеджера рекламы
ad_manager = AdManager()

class PlayerStatsManager:
    def __init__(self):
        self.stats = self._load_stats()
    
    def _load_stats(self) -> Dict:
        """Загрузка статистики из файла"""
        try:
            if os.path.exists(STATS_FILE):
                with open(STATS_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Ошибка загрузки статистики: {e}")
        
        return {}
    
    def _save_stats(self):
        """Сохранение статистики в файл"""
        try:
            with open(STATS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.stats, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Ошибка сохранения статистики: {e}")
    
    def get_player_stats(self, user_id: int, username: str) -> Dict:
        """Получить статистику игрока"""
        user_id_str = str(user_id)
        
        if user_id_str not in self.stats:
            self.stats[user_id_str] = {
                'username': username,
                'custom_nickname': None,  # Кастомный никнейм игрока
                'online_wins': 0,
                'online_battles': 0,
                'marathons_completed': 0,  # Количество марафонов пройденных на 100/100
                'best_marathon_score': 0,   # Максимальный результат в марафоне
                'last_updated': datetime.now().isoformat()
            }
            self._save_stats()
        else:
            # Обновляем username если изменился
            if self.stats[user_id_str]['username'] != username:
                self.stats[user_id_str]['username'] = username
                self._save_stats()
            
            # Добавляем поле custom_nickname если его нет (для совместимости со старыми данными)
            if 'custom_nickname' not in self.stats[user_id_str]:
                self.stats[user_id_str]['custom_nickname'] = None
                self._save_stats()
        
        return self.stats[user_id_str]
    
    def get_display_name(self, user_id: int, username: str) -> str:
        """Получить отображаемое имя игрока (кастомный никнейм или username)"""
        stats = self.get_player_stats(user_id, username)
        return stats.get('custom_nickname') or username
    
    def set_custom_nickname(self, user_id: int, username: str, nickname: str) -> bool:
        """Установить кастомный никнейм"""
        stats = self.get_player_stats(user_id, username)
        stats['custom_nickname'] = nickname
        stats['last_updated'] = datetime.now().isoformat()
        self._save_stats()
        return True
    
    def remove_custom_nickname(self, user_id: int, username: str) -> bool:
        """Удалить кастомный никнейм"""
        stats = self.get_player_stats(user_id, username)
        stats['custom_nickname'] = None
        stats['last_updated'] = datetime.now().isoformat()
        self._save_stats()
        return True
    
    def add_online_battle_result(self, user_id: int, username: str, won: bool):
        """Добавить результат онлайн батла"""
        stats = self.get_player_stats(user_id, username)
        stats['online_battles'] += 1
        
        if won:
            stats['online_wins'] += 1
        
        stats['last_updated'] = datetime.now().isoformat()
        self._save_stats()
    
    def add_marathon_result(self, user_id: int, username: str, score: int, total: int):
        """Добавить результат марафона"""
        stats = self.get_player_stats(user_id, username)
        
        # Если марафон пройден на 100%
        if score == total:
            stats['marathons_completed'] += 1
        else:
            # Обновляем лучший результат, если он больше текущего
            if score > stats['best_marathon_score']:
                stats['best_marathon_score'] = score
        
        stats['last_updated'] = datetime.now().isoformat()
        self._save_stats()
    
    def get_online_battles_leaderboard(self, limit: int = 10) -> list:
        """Получить топ игроков по онлайн баталиям"""
        players = []
        for user_id, stats in self.stats.items():
            if stats['online_battles'] > 0:
                win_rate = (stats['online_wins'] / stats['online_battles']) * 100
                display_name = stats.get('custom_nickname') or stats['username']
                players.append({
                    'user_id': user_id,
                    'username': stats['username'],
                    'display_name': display_name,
                    'wins': stats['online_wins'],
                    'battles': stats['online_battles'],
                    'win_rate': win_rate
                })
        
        # Сортируем по количеству побед, затем по проценту побед
        players.sort(key=lambda x: (x['wins'], x['win_rate']), reverse=True)
        return players[:limit]
    
    def get_marathon_leaderboard(self, limit: int = 10) -> list:
        """Получить топ игроков по марафонам"""
        players = []
        for user_id, stats in self.stats.items():
            if stats['marathons_completed'] > 0 or stats['best_marathon_score'] > 0:
                display_name = stats.get('custom_nickname') or stats['username']
                players.append({
                    'user_id': user_id,
                    'username': stats['username'],
                    'display_name': display_name,
                    'completed': stats['marathons_completed'],
                    'best_score': stats['best_marathon_score']
                })
        
        # Сортируем по количеству завершенных марафонов, затем по лучшему результату
        players.sort(key=lambda x: (x['completed'], x['best_score']), reverse=True)
        return players[:limit]

class ReviewsManager:
    def __init__(self):
        self.reviews = self._load_reviews()
    
    def _load_reviews(self) -> Dict:
        """Загрузка отзывов из файла"""
        try:
            if os.path.exists(REVIEWS_FILE):
                with open(REVIEWS_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Ошибка загрузки отзывов: {e}")
        
        return {}
    
    def _save_reviews(self):
        """Сохранение отзывов в файл"""
        try:
            with open(REVIEWS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.reviews, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Ошибка сохранения отзывов: {e}")
    
    def add_review(self, user_id: int, username: str, rating: int, text: str) -> bool:
        """Добавить отзыв"""
        user_id_str = str(user_id)
        
        if user_id_str in self.reviews:
            return False  # Пользователь уже оставлял отзыв
        
        review_id = str(uuid.uuid4())[:8]
        display_name = stats_manager.get_display_name(user_id, username)
        
        self.reviews[user_id_str] = {
            'review_id': review_id,
            'user_id': user_id,
            'username': username,
            'display_name': display_name,
            'rating': rating,
            'text': text,
            'date': datetime.now().isoformat(),
            'approved': True  # По умолчанию отзывы одобрены
        }
        
        self._save_reviews()
        return True
    
    def update_review(self, user_id: int, username: str, rating: int, text: str) -> bool:
        """Обновить существующий отзыв"""
        user_id_str = str(user_id)
        
        if user_id_str not in self.reviews:
            return False
        
        display_name = stats_manager.get_display_name(user_id, username)
        
        self.reviews[user_id_str].update({
            'username': username,
            'display_name': display_name,
            'rating': rating,
            'text': text,
            'date': datetime.now().isoformat()
        })
        
        self._save_reviews()
        return True
    
    def get_user_review(self, user_id: int) -> Optional[Dict]:
        """Получить отзыв пользователя"""
        return self.reviews.get(str(user_id))
    
    def get_all_reviews(self, approved_only: bool = True) -> list:
        """Получить все отзывы"""
        reviews_list = []
        for review in self.reviews.values():
            if not approved_only or review.get('approved', True):
                reviews_list.append(review)
        
        # Сортируем по дате (новые сначала)
        reviews_list.sort(key=lambda x: x['date'], reverse=True)
        return reviews_list
    
    def delete_review(self, user_id: int) -> bool:
        """Удалить отзыв"""
        user_id_str = str(user_id)
        
        if user_id_str in self.reviews:
            del self.reviews[user_id_str]
            self._save_reviews()
            return True
        
        return False
    
    def get_stats(self) -> Dict:
        """Получить статистику отзывов"""
        approved_reviews = [r for r in self.reviews.values() if r.get('approved', True)]
        
        if not approved_reviews:
            return {
                'total_reviews': 0,
                'average_rating': 0,
                'rating_distribution': {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
            }
        
        total_reviews = len(approved_reviews)
        ratings = [r['rating'] for r in approved_reviews]
        average_rating = sum(ratings) / len(ratings)
        
        rating_distribution = {i: 0 for i in range(1, 6)}
        for rating in ratings:
            rating_distribution[rating] += 1
        
        return {
            'total_reviews': total_reviews,
            'average_rating': average_rating,
            'rating_distribution': rating_distribution
        }

# Создание экземпляров менеджеров
stats_manager = PlayerStatsManager()
reviews_manager = ReviewsManager()

def generate_key(password: str, salt: bytes) -> bytes:
    """Генерация ключа с использованием PBKDF2-HMAC-SHA256"""
    return hashlib.pbkdf2_hmac(
        'sha256',
        password.encode('utf-8'),
        salt,
        100000,
        32
    )

def detect_file_extension(data: bytes) -> str:
    """Определение расширения файла по сигнатуре"""
    for sig, ext in FILE_SIGNATURES.items():
        if data.startswith(sig):
            return ext
    return 'bin'

def stream_encrypt(file_stream: BytesIO, password: str, original_ext: str) -> BytesIO:
    """Шифрование с сохранением расширения файла"""
    salt = os.urandom(16)
    iv = os.urandom(16)
    key = generate_key(password, salt)
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).encryptor()
    padder = padding.PKCS7(128).padder()
    
    output = BytesIO()
    output.write(FILE_SIGNATURE + salt + iv + original_ext.ljust(32, '\0').encode('utf-8'))
    
    try:
        file_stream.seek(0)
        file_data = file_stream.read()
        
        # Добавляем padding и шифруем
        padded_data = padder.update(file_data) + padder.finalize()
        encrypted_data = cipher.update(padded_data) + cipher.finalize()
        output.write(encrypted_data)
        
        output.seek(0)
    except Exception as e:
        logger.error(f"Encryption error: {str(e)}", exc_info=True)
        raise
    
    return output

def stream_decrypt(file_stream: BytesIO, password: str) -> tuple:
    """Дешифрование с определением типа файла"""
    try:
        header = file_stream.read(72)
        if len(header) < 72 or not header.startswith(FILE_SIGNATURE):
            raise ValueError("❌ Неверный формат файла или файл поврежден")
        
        salt = header[8:24]
        iv = header[24:40]
        file_ext = header[40:72].decode('utf-8', errors='ignore').split('\x00', 1)[0]
        
        key = generate_key(password, salt)
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).decryptor()
        unpadder = padding.PKCS7(128).unpadder()
        
        # Читаем зашифрованные данные
        file_stream.seek(72)
        encrypted_data = file_stream.read()
        
        # Дешифруем
        decrypted_data = cipher.update(encrypted_data) + cipher.finalize()
        
        try:
            # Убираем padding
            unpadded_data = unpadder.update(decrypted_data) + unpadder.finalize()
        except ValueError as e:
            raise ValueError("❌ Неверный пароль или файл поврежден") from e
        
        output = BytesIO(unpadded_data)
        output.seek(0)
        
        # Определяем расширение файла
        detected_ext = detect_file_extension(unpadded_data[:16])
        final_ext = detected_ext if detected_ext != 'bin' else file_ext
        
        return output, final_ext
    except Exception as e:
        logger.error(f"Decryption error: {str(e)}", exc_info=True)
        raise

class OnlineBattleManager:
    def __init__(self):
        self.waiting_players: Dict[str, Dict] = {}  # ID игры -> данные игры
        self.active_battles: Dict[str, Dict] = {}  # ID батла -> данные батла
        self.player_in_battle: Dict[int, str] = {}  # chat_id -> battle_id
    
    def add_waiting_player(self, chat_id: int, username: str) -> str:
        """Добавить игрока в очередь ожидания"""
        game_id = str(uuid.uuid4())[:8]
        self.waiting_players[game_id] = {
            'chat_id': chat_id,
            'username': username,
            'timestamp': time.time()
        }
        return game_id
    
    def find_opponent(self, current_chat_id: int) -> Optional[Dict]:
        """Найти противника для игры"""
        for game_id, player_data in list(self.waiting_players.items()):
            if player_data['chat_id'] != current_chat_id:
                opponent = self.waiting_players.pop(game_id)
                return opponent
        return None
    
    def create_battle(self, player1: Dict, player2: Dict, mode: str = 'battle') -> str:
        """Создать новый батл"""
        battle_id = str(uuid.uuid4())[:8]
        
        # Определяем количество вопросов в зависимости от режима
        num_questions = 5 if mode == 'battle' else 10 if mode == 'marathon' else 5
        
        self.active_battles[battle_id] = {
            'players': {
                player1['chat_id']: {
                    'username': player1['username'],
                    'score': 0,
                    'answered': False
                },
                player2['chat_id']: {
                    'username': player2['username'],
                    'score': 0,
                    'answered': False
                }
            },
            'current_question': 0,
            'questions': [],
            'status': 'active',
            'mode': mode,
            'question_timers': {}  # Для таймеров вопросов
        }
        
        self.player_in_battle[player1['chat_id']] = battle_id
        self.player_in_battle[player2['chat_id']] = battle_id
        
        return battle_id
    
    def get_battle(self, chat_id: int) -> Optional[Dict]:
        """Получить данные батла игрока"""
        battle_id = self.player_in_battle.get(chat_id)
        if battle_id and battle_id in self.active_battles:
            return self.active_battles[battle_id]
        return None
    
    def end_battle(self, battle_id: str):
        """Завершить батл"""
        if battle_id in self.active_battles:
            battle = self.active_battles[battle_id]
            
            # Отменяем активные таймеры
            for timer in battle.get('question_timers', {}).values():
                if timer and timer.is_alive():
                    timer.cancel()
            
            for chat_id in battle['players'].keys():
                if chat_id in self.player_in_battle:
                    del self.player_in_battle[chat_id]
            del self.active_battles[battle_id]

class GameManager:
    def __init__(self):
        self.games: Dict[int, Dict[str, Any]] = {}
        self.messages_to_delete: Dict[int, int] = {}
        self.user_states: Dict[int, str] = {}  # Для отслеживания состояний пользователей
        self.user_data: Dict[int, Dict[str, Any]] = {}  # Для хранения данных пользователей
        self.questions = self._load_questions()
        self.online_battle = OnlineBattleManager()
        self.question_timers: Dict[int, threading.Timer] = {}  # Таймеры для локальных игр
    
    def _load_questions(self):
        """Загрузка вопросов с вариантами ответов"""
        return [
            {
                "question": "Какая планета самая большая в Солнечной системе?",
                "options": ["Юпитер", "Сатурн", "Нептун", "Уран"],
                "correct": 0
            },
            {
                "question": "Сколько дней в неделе?",
                "options": ["6", "7", "8", "5"],
                "correct": 1
            },
            {
                "question": "Кто написал роман «Война и мир»?",
                "options": ["Достоевский", "Лев Толстой", "Пушкин", "Гоголь"],
                "correct": 1
            },
            {
                "question": "Какая река самая длинная в мире?",
                "options": ["Нил", "Амазонка", "Волга", "Миссисипи"],
                "correct": 1
            },
            {
                "question": "В каком году была принята Декларация независимости США?",
                "options": ["1775", "1776", "1777", "1778"],
                "correct": 1
            },
            {
                "question": "Что означает аббревиатура ООН?",
                "options": ["Объединение Общих Наций", "Организация Объединённых Наций", "Общество Объединённых Народов", "Орган Общих Наций"],
                "correct": 1
            },
            {
                "question": "Как называется процесс, при котором растения преобразуют свет в энергию?",
                "options": ["Дыхание", "Фотосинтез", "Метаболизм", "Гликолиз"],
                "correct": 1
            },
            {
                "question": "Кто создал теорию эволюции путём естественного отбора?",
                "options": ["Мендель", "Чарльз Дарвин", "Ламарк", "Уоллес"],
                "correct": 1
            },
            {
                "question": "В каком городе находится Эйфелева башня?",
                "options": ["Лондон", "Берлин", "Париж", "Рим"],
                "correct": 2
            },
            {
                "question": "Как называется самая маленькая планета в Солнечной системе?",
                "options": ["Венера", "Марс", "Меркурий", "Плутон"],
                "correct": 2
            },
            {
                "question": "Какое озеро является самым большим по площади в мире?",
                "options": ["Байкал", "Каспийское море", "Виктория", "Мичиган"],
                "correct": 1
            },
            {
                "question": "В каком году началась Первая мировая война?",
                "options": ["1913", "1914", "1915", "1916"],
                "correct": 1
            },
            {
                "question": "Кто написал картину «Звёздная ночь»?",
                "options": ["Пикассо", "Моне", "Винсент Ван Гог", "Да Винчи"],
                "correct": 2
            },
            {
                "question": "Как называется процесс, при котором вода превращается в пар?",
                "options": ["Конденсация", "Испарение", "Сублимация", "Кристаллизация"],
                "correct": 1
            },
            {
                "question": "В каком городе находится Колизей?",
                "options": ["Афины", "Рим", "Флоренция", "Неаполь"],
                "correct": 1
            },
            {
                "question": "Кто написал роман «1984»?",
                "options": ["Олдос Хаксли", "Джордж Оруэлл", "Рэй Брэдбери", "Айзек Азимов"],
                "correct": 1
            },
            {
                "question": "Какая птица может летать назад?",
                "options": ["Орёл", "Колибри", "Ястреб", "Сокол"],
                "correct": 1
            },
            {
                "question": "Кто открыл пенициллин?",
                "options": ["Луи Пастер", "Александр Флеминг", "Мария Кюри", "Роберт Кох"],
                "correct": 1
            },
            {
                "question": "Кто открыл законы движения планет?",
                "options": ["Галилей", "Ньютон", "Иоганн Кеплер", "Коперник"],
                "correct": 2
            },
            {
                "question": "Какое море самое солёное в мире?",
                "options": ["Чёрное море", "Мёртвое море", "Красное море", "Средиземное море"],
                "correct": 1
            },
            {
                "question": "Кто изобрел телефон?",
                "options": ["Томас Эдисон", "Александр Белл", "Никола Тесла", "Генри Форд"],
                "correct": 1
            },
            {
                "question": "Сколько континентов на Земле?",
                "options": ["5", "6", "7", "8"],
                "correct": 2
            },
            {
                "question": "Какой химический элемент обозначается символом Au?",
                "options": ["Серебро", "Золото", "Алюминий", "Железо"],
                "correct": 1
            },
            {
                "question": "В каком году закончилась Вторая мировая война?",
                "options": ["1944", "1945", "1946", "1947"],
                "correct": 1
            },
            {
                "question": "Кто написал «Гамлета»?",
                "options": ["Кристофер Марло", "Уильям Шекспир", "Бен Джонсон", "Джон Мильтон"],
                "correct": 1
            },
            {
                "question": "Какая самая высокая гора в мире?",
                "options": ["К2", "Эверест", "Канченджанга", "Лхоцзе"],
                "correct": 1
            },
            {
                "question": "Сколько струн у стандартной гитары?",
                "options": ["4", "5", "6", "7"],
                "correct": 2
            },
            {
                "question": "Какая планета ближайшая к Солнцу?",
                "options": ["Венера", "Меркурий", "Марс", "Земля"],
                "correct": 1
            },
            {
                "question": "Кто был первым человеком в космосе?",
                "options": ["Нил Армстронг", "Юрий Гагарин", "Алан Шепард", "Валентина Терешкова"],
                "correct": 1
            },
            {
                "question": "В каком веке жил Леонардо да Винчи?",
                "options": ["14-й", "15-й", "15-16-й", "16-й"],
                "correct": 2
            },
            {
                "question": "Какой орган человека производит инсулин?",
                "options": ["Печень", "Поджелудочная железа", "Почки", "Желудок"],
                "correct": 1
            },
            {
                "question": "Сколько зубов у взрослого человека?",
                "options": ["28", "30", "32", "34"],
                "correct": 2
            },
            {
                "question": "Какая скорость света в вакууме?",
                "options": ["299,792,458 м/с", "300,000,000 м/с", "299,000,000 м/с", "301,000,000 м/с"],
                "correct": 0
            },
            {
                "question": "Кто написал «Преступление и наказание»?",
                "options": ["Лев Толстой", "Фёдор Достоевский", "Антон Чехов", "Иван Тургенев"],
                "correct": 1
            },
            {
                "question": "Какая валюта используется в Японии?",
                "options": ["Вон", "Юань", "Иена", "Доллар"],
                "correct": 2
            },
            {
                "question": "Сколько костей в теле взрослого человека?",
                "options": ["196", "206", "216", "226"],
                "correct": 1
            },
            {
                "question": "Какая кровь у большинства людей?",
                "options": ["O+", "A+", "B+", "AB+"],
                "correct": 1
            },
            {
                "question": "Какой самый большой океан на Земле?",
                "options": ["Атлантический", "Тихий", "Индийский", "Северный Ледовитый"],
                "correct": 1
            },
            {
                "question": "Кто изобрел лампочку?",
                "options": ["Никола Тесла", "Томас Эдисон", "Александр Белл", "Генри Форд"],
                "correct": 1
            },
            {
                "question": "Какая самая маленькая страна в мире?",
                "options": ["Монако", "Ватикан", "Лихтенштейн", "Сан-Марино"],
                "correct": 1
            },
            {
                "question": "Сколько игроков в футбольной команде на поле?",
                "options": ["9", "10", "11", "12"],
                "correct": 2
            },
            {
                "question": "Какой газ составляет большую часть атмосферы Земли?",
                "options": ["Кислород", "Азот", "Углекислый газ", "Аргон"],
                "correct": 1
            },
            {
                "question": "В каком году была основана Москва?",
                "options": ["1147", "1156", "1157", "1167"],
                "correct": 0
            },
            {
                "question": "Кто создал социальную сеть Facebook?",
                "options": ["Билл Гейтс", "Стив Джобс", "Марк Цукерберг", "Ларри Пейдж"],
                "correct": 2
            },
            {
                "question": "Какая самая длинная река в России?",
                "options": ["Волга", "Лена", "Енисей", "Обь"],
                "correct": 0
            },
            {
                "question": "Сколько планет в Солнечной системе?",
                "options": ["7", "8", "9", "10"],
                "correct": 1
            },
            {
                "question": "Какой металл самый легкий?",
                "options": ["Алюминий", "Литий", "Магний", "Титан"],
                "correct": 1
            },
            {
                "question": "В каком году упал Берлинский стена?",
                "options": ["1987", "1988", "1989", "1990"],
                "correct": 2
            },
            {
                "question": "Кто написал «Анну Каренину»?",
                "options": ["Лев Толстой", "Фёдор Достоевский", "Антон Чехов", "Иван Тургенев"],
                "correct": 0
            },
            {
                "question": "Какая самая быстрая птица в мире?",
                "options": ["Орел", "Сапсан", "Стриж", "Альбатрос"],
                "correct": 1
            },
            {
                "question": "Сколько сердец у осьминога?",
                "options": ["1", "2", "3", "4"],
                "correct": 2
            },
            {
                "question": "Какой элемент имеет символ H?",
                "options": ["Гелий", "Водород", "Ртуть", "Галлий"],
                "correct": 1
            },
            {
                "question": "В каком году была изобретена World Wide Web?",
                "options": ["1989", "1990", "1991", "1992"],
                "correct": 0
            },
            {
                "question": "Какая самая высокая гора в Африке?",
                "options": ["Килиманджаро", "Кения", "Элгон", "Рувензори"],
                "correct": 0
            },
            {
                "question": "Сколько минут в сутках?",
                "options": ["1440", "1400", "1460", "1480"],
                "correct": 0
            },
            {
                "question": "Какой витамин производится кожей под воздействием солнца?",
                "options": ["Витамин A", "Витамин C", "Витамин D", "Витамин E"],
                "correct": 2
            },
            {
                "question": "Кто был первым президентом США?",
                "options": ["Томас Джефферсон", "Джордж Вашингтон", "Джон Адамс", "Бенджамин Франклин"],
                "correct": 1
            },
            {
                "question": "Какая самая большая пустыня в мире?",
                "options": ["Сахара", "Гоби", "Калахари", "Антарктида"],
                "correct": 3
            },
            {
                "question": "Сколько цветов в радуге?",
                "options": ["6", "7", "8", "9"],
                "correct": 1
            },
            {
                "question": "Какой самый твердый природный материал?",
                "options": ["Графит", "Алмаз", "Кварц", "Топаз"],
                "correct": 1
            },
            {
                "question": "В каком году была основана компания Apple?",
                "options": ["1975", "1976", "1977", "1978"],
                "correct": 1
            },
            {
                "question": "Какая самая большая железа в человеческом теле?",
                "options": ["Щитовидная", "Печень", "Поджелудочная", "Надпочечники"],
                "correct": 1
            },
            {
                "question": "Сколько чемпионатов мира по футболу выиграла Бразилия?",
                "options": ["4", "5", "6", "7"],
                "correct": 1
            },
            {
                "question": "Какой самый распространенный элемент во Вселенной?",
                "options": ["Гелий", "Водород", "Кислород", "Углерод"],
                "correct": 1
            },
            {
                "question": "В каком году была основана ООН?",
                "options": ["1944", "1945", "1946", "1947"],
                "correct": 1
            },
            {
                "question": "Какая самая глубокая точка в океане?",
                "options": ["Марианская впадина", "Пуэрто-Риканская впадина", "Японская впадина", "Перуанская впадина"],
                "correct": 0
            },
            {
                "question": "Сколько камер в сердце человека?",
                "options": ["2", "3", "4", "5"],
                "correct": 2
            },
            {
                "question": "Какой самый большой остров в мире?",
                "options": ["Мадагаскар", "Гренландия", "Новая Гвинея", "Борнео"],
                "correct": 1
            },
            {
                "question": "В каком году началась Великая Отечественная война?",
                "options": ["1940", "1941", "1942", "1943"],
                "correct": 1
            },
            {
                "question": "Какая самая быстрая скорость, которую может развить гепард?",
                "options": ["80 км/ч", "90 км/ч", "100 км/ч", "110 км/ч"],
                "correct": 3
            },
            {
                "question": "Сколько лет длилась Столетняя война?",
                "options": ["100", "116", "110", "120"],
                "correct": 1
            },
            {
                "question": "Какой самый большой водопад в мире?",
                "options": ["Ниагарский", "Виктория", "Анхель", "Игуасу"],
                "correct": 2
            },
            {
                "question": "В каком городе находится штаб-квартира ООН?",
                "options": ["Женева", "Нью-Йорк", "Париж", "Лондон"],
                "correct": 1
            },
            {
                "question": "Какая самая маленькая единица жизни?",
                "options": ["Атом", "Молекула", "Клетка", "Ткань"],
                "correct": 2
            },
            {
                "question": "Сколько олимпийских колец?",
                "options": ["4", "5", "6", "7"],
                "correct": 1
            },
            {
                "question": "Какой самый большой мамин в мире?",
                "options": ["Африканский слон", "Синий кит", "Жираф", "Белый медведь"],
                "correct": 1
            },
            {
                "question": "В каком году человек впервые высадился на Луне?",
                "options": ["1968", "1969", "1970", "1971"],
                "correct": 1
            },
            {
                "question": "Какая самая длинная кость в человеческом теле?",
                "options": ["Плечевая", "Большеберцовая", "Бедренная", "Лучевая"],
                "correct": 2
            },
            {
                "question": "Сколько струн у скрипки?",
                "options": ["3", "4", "5", "6"],
                "correct": 1
            },
            {
                "question": "Какой самый большой внутренний орган человека?",
                "options": ["Легкие", "Печень", "Мозг", "Сердце"],
                "correct": 1
            },
            {
                "question": "В каком веке была изобретена печать?",
                "options": ["13-й", "14-й", "15-й", "16-й"],
                "correct": 2
            },
            {
                "question": "Какая самая холодная планета в Солнечной системе?",
                "options": ["Нептун", "Уран", "Плутон", "Марс"],
                "correct": 1
            },
            {
                "question": "Сколько секунд в часе?",
                "options": ["3600", "3500", "3700", "3800"],
                "correct": 0
            },
            {
                "question": "Какой самый большой хищник на суше?",
                "options": ["Лев", "Тигр", "Белый медведь", "Бурый медведь"],
                "correct": 2
            },
            {
                "question": "В каком году была основана Google?",
                "options": ["1996", "1997", "1998", "1999"],
                "correct": 2
            },
            {
                "question": "Какая самая долгоживущая птица?",
                "options": ["Орел", "Попугай", "Альбатрос", "Сова"],
                "correct": 1
            },
            {
                "question": "Сколько граней у куба?",
                "options": ["4", "6", "8", "12"],
                "correct": 1
            },
            {
                "question": "Какой самый быстрый наземный транспорт?",
                "options": ["Самолет", "Поезд", "Автомобиль", "Мотоцикл"],
                "correct": 1
            },
            {
                "question": "В каком году была изобретена первая печатная машинка?",
                "options": ["1867", "1868", "1869", "1870"],
                "correct": 2
            },
            {
                "question": "Какая самая большая рыба в мире?",
                "options": ["Большая белая акула", "Китовая акула", "Тунец", "Меч-рыба"],
                "correct": 1
            },
            {
                "question": "Сколько букв в русском алфавите?",
                "options": ["32", "33", "34", "35"],
                "correct": 1
            },
            {
                "question": "Какой самый большой вулкан в мире?",
                "options": ["Везувий", "Этна", "Мауна-Лоа", "Фудзияма"],
                "correct": 2
            },
            {
                "question": "В каком году была принята Декларация прав человека?",
                "options": ["1946", "1947", "1948", "1949"],
                "correct": 2
            },
            {
                "question": "Какая самая быстрая рыба в мире?",
                "options": ["Тунец", "Парусник", "Марлин", "Акула"],
                "correct": 1
            },
            {
                "question": "Сколько ног у паука?",
                "options": ["6", "8", "10", "12"],
                "correct": 1
            },
            {
                "question": "Какой самый большой остров в Средиземном море?",
                "options": ["Корсика", "Сардиния", "Сицилия", "Крит"],
                "correct": 2
            },
            {
                "question": "В каком году была основана Википедия?",
                "options": ["2000", "2001", "2002", "2003"],
                "correct": 1
            },
            {
                "question": "Какая самая высокая точка в Европе?",
                "options": ["Монблан", "Эльбрус", "Маттерхорн", "Монте-Роза"],
                "correct": 1
            },
            {
                "question": "Сколько хромосом у человека?",
                "options": ["44", "46", "48", "50"],
                "correct": 1
            },
            {
                "question": "Какой самый большой спутник в Солнечной системе?",
                "options": ["Луна", "Ганимед", "Титан", "Ио"],
                "correct": 1
            },
            {
                "question": "В каком году была основана Microsoft?",
                "options": ["1974", "1975", "1976", "1977"],
                "correct": 1
            },
            {
                "question": "Какая самая глубокая шахта в мире?",
                "options": ["Кольская", "Таутона", "Мпоненг", "Киддер"],
                "correct": 2
            },
            {
                "question": "Сколько часовых поясов в России?",
                "options": ["9", "10", "11", "12"],
                "correct": 2
            },
            {
                "question": "Какой самый большой айсберг был зафиксирован?",
                "options": ["B-15", "A23A", "C-19", "A68"],
                "correct": 0
            }
        ]
    
    def start_game(self, chat_id: int, num_players: int = 2, mode: str = 'local') -> None:
        """Начать новую игру"""
        shuffled_questions = self.questions.copy()
        random.shuffle(shuffled_questions)
        
        # Определяем количество вопросов в зависимости от режима
        if mode == 'marathon':
            num_questions = 100
        else:
            num_questions = 10  # Стандартный режим
        
        self.games[chat_id] = {
            'current_player': 1,
            'score': {f'Игрок {i+1}': 0 for i in range(num_players)},
            'current_question_index': 0,
            'num_players': num_players,
            'questions': shuffled_questions[:num_questions],
            'answered_correctly': False,
            'mode': mode,
            'question_start_time': None
        }
    
    def get_game(self, chat_id: int) -> Optional[Dict[str, Any]]:
        """Получить игру по chat_id"""
        return self.games.get(chat_id)
    
    def delete_game(self, chat_id: int) -> None:
        """Удалить игру"""
        if chat_id in self.games:
            # Отменяем таймер если он есть
            if chat_id in self.question_timers:
                self.question_timers[chat_id].cancel()
                del self.question_timers[chat_id]
            del self.games[chat_id]
    
    def safe_delete_message(self, chat_id: int, message_id: int) -> None:
        """Безопасное удаление сообщения"""
        try:
            connection_manager.bot.delete_message(chat_id, message_id)
        except telebot.apihelper.ApiTelegramException as e:
            if 'message to delete not found' not in str(e):
                logger.warning(f"Не удалось удалить сообщение: {e}")
    
    def cleanup_previous_message(self, chat_id: int) -> None:
        """Очистка предыдущих сообщений"""
        if chat_id in self.messages_to_delete:
            self.safe_delete_message(chat_id, self.messages_to_delete[chat_id])

# Создание экземпляра менеджера игр
game_manager = GameManager()

def show_start_ad(chat_id: int):
    """Показать стартовую рекламу (только при первом запуске)"""
    try:
        ad_messages = [
            "🎯 ДОБРО ПОЖАЛОВАТЬ В EXAMMASTER! 🎯",
            "📺 Подписывайтесь на ExamMasterNews!",
            "🔗 https://t.me/ExamMasterNews",
            "💡 Здесь могла быть ВАША реклама!",
            "📞 Свяжитесь с нами для размещения",
            f"⏰ Осталось {AD_COUNTDOWN_SECONDS_ACTIVE} секунд..."
        ]
        
        ad_text = "\n\n".join(ad_messages)
        ad_message = connection_manager.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
        
        if not ad_message:
            return
        
        # Анимированный обратный отсчёт
        for i in range(AD_COUNTDOWN_SECONDS_ACTIVE, 0, -1):
            time.sleep(1)
            try:
                new_caption = ad_text.replace(f"⏰ Осталось {AD_COUNTDOWN_SECONDS_ACTIVE} секунд...", f"⏰ Осталось {i} секунд...")
                if connection_manager.bot:
                    connection_manager.bot.edit_message_caption(
                        chat_id=chat_id,
                        message_id=ad_message.message_id,
                        caption=new_caption
                    )
            except:
                pass
        
        # Удаление рекламного сообщения
        try:
            if connection_manager.bot:
                connection_manager.bot.delete_message(chat_id, ad_message.message_id)
        except:
            pass
        
    except Exception as e:
        logger.error(f"Ошибка при отправке стартовой рекламы: {e}")

@bot.message_handler(commands=['start'])
def start(message):
    """Обработчик команды /start"""
    chat_id = message.chat.id
    
    # Добавляем команду в систему рекламы
    ad_manager.add_command_usage(chat_id)
    
    # Показываем стартовую рекламу только при первом использовании
    if chat_id not in ad_manager.user_ad_scales or ad_manager.user_ad_scales[chat_id] == AD_SCALE_COMMAND_INCREMENT:
        show_start_ad(chat_id)
    
    # Отправка основного меню
    menu_text = (
        "🎓 Добро пожаловать в ExamMaster!\n\n"
        "🧠 ИНТЕЛЛЕКТУАЛЬНЫЕ ИГРЫ:\n"
        "🏠 /local_battle [игроки] — локальная викторина (1-10 игроков)\n"
        "🌐 /online_battle — найти противника онлайн\n"
        "🏃‍♂️ /marathon — интеллектуальный марафон (100 вопросов)\n"
        "✏️ /answer <номер> — ответить на вопрос (например: /answer 1)\n"
        "📊 /score — посмотреть текущий счёт\n"
        "🏁 /end_game — завершить игру\n\n"
        "🏆 РЕЙТИНГИ И СТАТИСТИКА:\n"
        "🥇 /rating — общий рейтинг игроков\n"
        "📈 /my_stats — моя статистика\n"
        "🏅 /top_battles — топ по онлайн баталиям\n"
        "🏃 /top_marathons — топ по марафонам\n\n"
        "👤 ПРОФИЛЬ ИГРОКА:\n"
        "🔧 /profile — мой профиль\n"
        "✏️ /set_nickname <имя> — установить никнейм\n"
        "🗑️ /remove_nickname — удалить никнейм\n\n"
        "💬 ОТЗЫВЫ О БОТЕ:\n"
        "⭐ /leave_review — оставить отзыв\n"
        "📖 /reviews — просмотреть отзывы\n"
        "📊 /review_stats — статистика отзывов\n"
        "✏️ /my_review — мой отзыв\n"
        "🗑️ /delete_review — удалить мой отзыв\n\n"
        "🔐 ДОПОЛНИТЕЛЬНО - ШИФРОВАНИЕ ФАЙЛОВ:\n"
        "🔒 /encrypt — зашифровать файл\n"
        "🔓 /decrypt — расшифровать файл\n"
        "📋 /formats — показать поддерживаемые форматы\n\n"
        f"📚 В базе данных: {len(game_manager.questions)} вопросов\n"
        f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд\n\n"
        f"{ad_manager.get_ad_scale_status(chat_id)}\n\n"
        "❓ /help — показать эту справку"
    )
    
    connection_manager.safe_send_message(chat_id, menu_text)

@bot.message_handler(commands=['help'])
def help_command(message):
    """Обработчик команды /help"""
    ad_manager.add_command_usage(message.chat.id)
    start(message)

@bot.message_handler(commands=['formats'])
def show_formats(message):
    """Показать поддерживаемые форматы файлов"""
    extensions_list = "\n".join(
        f"• {category.capitalize()}: {', '.join(formats)}"
        for category, formats in SUPPORTED_EXTENSIONS.items()
    )
    
    formats_text = (
        "📋 *Поддерживаемые форматы файлов:*\n\n"
        f"{extensions_list}\n\n"
        "⚠️ *Ограничения:*\n"
        "- Максимальный размер: 1 ГБ\n"
        "- Пароль должен содержать минимум 8 символов"
    )
    
    connection_manager.safe_send_message(message.chat.id, formats_text, parse_mode="Markdown")

@bot.message_handler(commands=['encrypt'])
def encrypt_command(message):
    """Команда шифрования"""
    chat_id = message.chat.id
    game_manager.user_states[chat_id] = 'waiting_encrypt_file'
    game_manager.user_data[chat_id] = {}
    
    connection_manager.safe_send_message(
        chat_id,
        "🔒 *Шифрование файла*\n\n"
        "📤 Отправьте файл для шифрования (до 1 ГБ)\n"
        "Используйте /formats для просмотра поддерживаемых форматов",
        parse_mode="Markdown"
    )

@bot.message_handler(commands=['decrypt'])
def decrypt_command(message):
    """Команда дешифрования"""
    chat_id = message.chat.id
    game_manager.user_states[chat_id] = 'waiting_decrypt_file'
    game_manager.user_data[chat_id] = {}
    
    connection_manager.safe_send_message(
        chat_id,
        "🔓 *Дешифрование файла*\n\n"
        "📤 Отправьте зашифрованный файл (.crypt)",
        parse_mode="Markdown"
    )

@bot.message_handler(content_types=['document', 'photo', 'video', 'audio'])
def handle_file(message):
    """Обработка файлов"""
    chat_id = message.chat.id
    user_state = game_manager.user_states.get(chat_id)
    
    if user_state not in ['waiting_encrypt_file', 'waiting_decrypt_file']:
        connection_manager.safe_send_message(chat_id, "❌ Используйте /encrypt или /decrypt перед отправкой файла")
        return
    
    try:
        file = None
        file_name = "file"
        file_ext = "bin"
        
        if message.document:
            file = message.document
            file_name = file.file_name or "file"
            if '.' in file_name:
                file_ext = file_name.split('.')[-1].lower()
        elif message.photo:
            file = message.photo[-1]
            file_name = f"photo_{file.file_unique_id}.jpg"
            file_ext = 'jpg'
        elif message.video:
            file = message.video
            file_name = file.file_name or "video"
            if '.' in file_name:
                file_ext = file_name.split('.')[-1].lower()
        elif message.audio:
            file = message.audio
            file_name = file.file_name or "audio"
            if '.' in file_name:
                file_ext = file_name.split('.')[-1].lower()
        
        if not file:
            connection_manager.safe_send_message(chat_id, "❌ Неподдерживаемый тип файла")
            return
        
        # Проверка поддерживаемых форматов
        if user_state == 'waiting_decrypt_file':
            supported = file_ext == 'crypt'
            if not supported:
                connection_manager.safe_send_message(
                    chat_id,
                    "❌ Для расшифровки отправьте файл с расширением .crypt\n"
                    "Это зашифрованный файл, созданный с помощью команды /encrypt"
                )
                return
        else:
            supported = any(file_ext in exts for exts in SUPPORTED_EXTENSIONS.values())
        
        if not supported:
            connection_manager.safe_send_message(
                chat_id,
                f"❌ Формат .{file_ext} не поддерживается\n"
                "📋 Используйте /formats для просмотра доступных форматов"
            )
            return
        
        if file.file_size > MAX_FILE_SIZE:
            connection_manager.safe_send_message(chat_id, "❌ Файл слишком большой! Максимум 1 ГБ")
            return
        
        # Скачивание файла
        status_msg = connection_manager.safe_send_message(chat_id, "⏳ Загрузка файла...")
        
        file_info = bot.get_file(file.file_id)
        downloaded_file = bot.download_file(file_info.file_path)
        file_stream = BytesIO(downloaded_file)
        
        connection_manager.bot.delete_message(chat_id, status_msg.message_id)
        
        # Сохранение данных
        game_manager.user_data[chat_id] = {
            'file_stream': file_stream,
            'file_name': file_name,
            'file_ext': file_ext,
            'action': 'encrypt' if user_state == 'waiting_encrypt_file' else 'decrypt'
        }
        
        game_manager.user_states[chat_id] = 'waiting_password'
        connection_manager.safe_send_message(chat_id, "🔑 Введите пароль (минимум 8 символов):")
        
    except Exception as e:
        logger.error(f"File error: {str(e)}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Ошибка загрузки файла")

@bot.message_handler(func=lambda message: game_manager.user_states.get(message.chat.id) == 'waiting_password')
def handle_password(message):
    """Обработка пароля для шифрования/дешифрования"""
    chat_id = message.chat.id
    password = message.text
    
    if len(password) < 8:
        connection_manager.safe_send_message(chat_id, "❌ Пароль должен содержать минимум 8 символов")
        return
    
    try:
        user_data = game_manager.user_data.get(chat_id, {})
        action = user_data.get('action')
        file_stream = user_data.get('file_stream')
        original_name = user_data.get('file_name', 'file')
        file_ext = user_data.get('file_ext', 'bin')
        
        if not file_stream:
            connection_manager.safe_send_message(chat_id, "❌ Файл не найден. Начните заново с /encrypt или /decrypt")
            return
        
        status_msg = connection_manager.safe_send_message(chat_id, "🔄 Обработка файла...")
        
        if action == 'encrypt':
            # Шифрование
            encrypted = stream_encrypt(file_stream, password, file_ext)
            encrypted.name = f"{original_name}.crypt"
            
            connection_manager.bot.delete_message(chat_id, status_msg.message_id)
            bot.send_document(
                chat_id,
                encrypted,
                caption="🔒 Файл успешно зашифрован!"
            )
        else:
            # Дешифрование
            try:
                decrypted, final_ext = stream_decrypt(file_stream, password)
                decrypted_name = f"{original_name.rsplit('.', 1)[0]}_decrypted.{final_ext}"
                decrypted.name = decrypted_name
                
                connection_manager.bot.delete_message(chat_id, status_msg.message_id)
                bot.send_document(
                    chat_id,
                    decrypted,
                    caption=f"🔓 Файл успешно расшифрован как: {final_ext.upper()}"
                )
            except ValueError as e:
                connection_manager.bot.delete_message(chat_id, status_msg.message_id)
                error_msg = str(e)
                if "Неверный пароль" in error_msg:
                    connection_manager.safe_send_message(
                        chat_id, 
                        "❌ Неверный пароль!\n\n"
                        "💡 Убедитесь, что:\n"
                        "• Пароль введен правильно\n"
                        "• Файл действительно зашифрован этим ботом\n"
                        "• Файл не поврежден"
                    )
                else:
                    connection_manager.safe_send_message(chat_id, f"❌ Ошибка расшифровки: {error_msg}")
            except Exception as decrypt_error:
                connection_manager.bot.delete_message(chat_id, status_msg.message_id)
                logger.error(f"Ошибка расшифровки: {decrypt_error}", exc_info=True)
                connection_manager.safe_send_message(
                    chat_id, 
                    "❌ Критическая ошибка при расшифровке файла.\n\n"
                    "Возможные причины:\n"
                    "• Файл поврежден\n"
                    "• Неверный формат файла\n"
                    "• Файл зашифрован другой программой"
                )
        
        # Очистка состояния пользователя
        if chat_id in game_manager.user_states:
            del game_manager.user_states[chat_id]
        if chat_id in game_manager.user_data:
            del game_manager.user_data[chat_id]
            
    except Exception as e:
        logger.error(f"Crypto error: {str(e)}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Критическая ошибка обработки файла")

@bot.message_handler(commands=['local_battle'])
def start_local_game_command(message):
    """Обработчик команды локального батла"""
    chat_id = message.chat.id
    
    # Добавляем команду в систему рекламы
    ad_manager.add_command_usage(chat_id)
    
    try:
        # Парсинг количества игроков
        parts = message.text.split()
        num_players = int(parts[1]) if len(parts) > 1 else 2
        
        # Валидация количества игроков
        if num_players < 1 or num_players > 10:
            connection_manager.safe_send_message(chat_id, "❌ Количество игроков должно быть от 1 до 10!")
            return
        
        # Устанавливаем статус "в игре"
        ad_manager.set_in_game(chat_id, True)
        
        # Начало игры
        game_manager.start_game(chat_id, num_players, 'local')
        
        success_msg = (
            f"🎉 Локальный батл начался с {num_players} игрок(ами)!\n\n"
            f"📚 Вопросов: 10\n"
            f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд\n\n"
            "Отвечайте на вопросы, нажимая кнопки с вариантами ответов или используя команду /answer.\n"
            "Удачи! 🍀"
        )
        connection_manager.safe_send_message(chat_id, success_msg)
        
        send_next_question(chat_id)
        
    except ValueError:
        connection_manager.safe_send_message(chat_id, "❌ Неверный формат. Используйте: /local_battle <число>")
    except Exception as e:
        logger.error(f"Ошибка при начале игры: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при запуске игры.")

@bot.message_handler(commands=['marathon'])
def start_marathon_command(message):
    """Обработчик команды марафона"""
    chat_id = message.chat.id
    
    # Добавляем команду в систему рекламы
    ad_manager.add_command_usage(chat_id)
    
    try:
        # Устанавливаем статус "в игре"
        ad_manager.set_in_game(chat_id, True)
        
        # Начало марафона
        game_manager.start_game(chat_id, 1, 'marathon')  # Только 1 игрок в марафоне
        
        success_msg = (
            "🏃‍♂️ Интеллектуальный марафон начался!\n\n"
            f"📚 Вопросов: 100\n"
            f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд\n\n"
            "Это испытание на выносливость! Отвечайте правильно и быстро.\n"
            "Удачи в марафоне! 🔥"
        )
        connection_manager.safe_send_message(chat_id, success_msg)
        
        send_next_question(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при начале марафона: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при запуске марафона.")

@bot.message_handler(commands=['online_battle'])
def start_online_battle_command(message):
    """Обработчик команды онлайн батла"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"Игрок_{user_id}"
    display_name = stats_manager.get_display_name(user_id, username)
    
    # Добавляем команду в систему рекламы
    ad_manager.add_command_usage(chat_id)
    
    try:
        # Проверяем, не в игре ли уже пользователь
        if chat_id in game_manager.online_battle.player_in_battle:
            connection_manager.safe_send_message(chat_id, "❌ Вы уже участвуете в онлайн батле!")
            return
        
        # Устанавливаем статус "в игре"
        ad_manager.set_in_game(chat_id, True)
        
        # Ищем противника
        opponent = game_manager.online_battle.find_opponent(chat_id)
        
        if opponent:
            # Найден противник, создаем батл
            battle_id = game_manager.online_battle.create_battle(
                {'chat_id': chat_id, 'username': display_name},
                opponent,
                'battle'
            )
            
            # Подготавливаем вопросы
            battle = game_manager.online_battle.active_battles[battle_id]
            questions = random.sample(game_manager.questions, 5)  # 5 вопросов для онлайн батла
            battle['questions'] = questions
            
            # Уведомляем обоих игроков
            for player_chat_id in battle['players'].keys():
                # Устанавливаем статус "в игре" для обоих игроков
                ad_manager.set_in_game(player_chat_id, True)
                
                player_name = battle['players'][player_chat_id]['username']
                opponent_name = [p['username'] for p_id, p in battle['players'].items() if p_id != player_chat_id][0]
                
                message_text = (
                    "⚔️ Онлайн батл начался!\n\n"
                    f"👤 Вы: {player_name}\n"
                    f"🆚 Противник: {opponent_name}\n\n"
                    f"🎯 Отвечайте быстрее противника!\n"
                    f"📚 Всего вопросов: {len(questions)}\n"
                    f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд"
                )
                
                connection_manager.safe_send_message(player_chat_id, message_text)
            
            # Отправляем первый вопрос
            send_online_question(battle_id, 0)
        else:
            # Добавляем в очередь ожидания
            game_id = game_manager.online_battle.add_waiting_player(chat_id, display_name)
            
            message_text = (
                "🔍 Поиск противника...\n\n"
                f"👤 Ваш ID: {game_id}\n"
                f"🎭 Игровое имя: {display_name}\n"
                "⏳ Ожидание другого игрока...\n\n"
                "Используйте /cancel_search для отмены"
            )
            
            connection_manager.safe_send_message(chat_id, message_text)
            
    except Exception as e:
        logger.error(f"Ошибка в онлайн батле: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при запуске онлайн батла. Попробуйте снова.")

@bot.message_handler(commands=['cancel_search'])
def cancel_search_command(message):
    """Отмена поиска противника"""
    chat_id = message.chat.id
    
    # Удаляем из очереди ожидания
    for game_id, player_data in list(game_manager.online_battle.waiting_players.items()):
        if player_data['chat_id'] == chat_id:
            del game_manager.online_battle.waiting_players[game_id]
            connection_manager.safe_send_message(chat_id, "❌ Поиск противника отменен")
            return
    
    connection_manager.safe_send_message(chat_id, "❌ Вы не находитесь в поиске противника")

def question_timeout_handler(chat_id: int, is_online: bool = False, battle_id: str = None):
    """Обработчик истечения времени на вопрос"""
    try:
        if is_online and battle_id:
            # Онлайн батл
            battle = game_manager.online_battle.active_battles.get(battle_id)
            if not battle:
                return
            
            # Если игрок не ответил, засчитываем неправильный ответ
            if not battle['players'][chat_id]['answered']:
                battle['players'][chat_id]['answered'] = True
                connection_manager.safe_send_message(chat_id, "⏰ Время истекло! Засчитан неправильный ответ.")
                
                # Проверяем, ответили ли все игроки
                all_answered = all(p['answered'] for p in battle['players'].values())
                
                if all_answered:
                    # Показываем результаты раунда
                    result_text = "📊 Результаты раунда:\n\n"
                    for player_id, player_data in battle['players'].items():
                        result_text += f"👤 {player_data['username']}: {player_data['score']} очков\n"
                    
                    for player_id in battle['players'].keys():
                        connection_manager.safe_send_message(player_id, result_text)
                    
                    # Переходим к следующему вопросу
                    battle['current_question'] += 1
                    
                    if battle['current_question'] < len(battle['questions']):
                        threading.Timer(3.0, send_online_question, args=[battle_id, battle['current_question']]).start()
                    else:
                        # Батл завершен
                        threading.Timer(3.0, end_online_battle, args=[battle_id]).start()
        else:
            # Локальная игра
            game = game_manager.get_game(chat_id)
            if not game or game['answered_correctly']:
                return
            
            current_player = game['current_player']
            player_key = list(game['score'].keys())[current_player - 1]
            
            game_manager.cleanup_previous_message(chat_id)
            
            response_text = (
                f"⏰ Время истекло, {player_key}!\n\n"
                "Переходим к следующему игроку."
            )
            msg = connection_manager.safe_send_message(chat_id, response_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
            
            # Переход к следующему игроку
            game['current_player'] = (current_player % game['num_players']) + 1
            
            # Если все игроки не ответили, переходим к следующему вопросу
            if game['current_player'] == 1:  # Круг завершен
                game['current_question_index'] += 1
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            else:
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
                
    except Exception as e:
        logger.error(f"Ошибка в обработчике таймаута: {e}", exc_info=True)

def send_online_question(battle_id: str, question_index: int):
    """Отправка вопроса в онлайн батле"""
    try:
        battle = game_manager.online_battle.active_battles.get(battle_id)
        if not battle or question_index >= len(battle['questions']):
            logger.warning(f"Батл {battle_id} не найден или вопрос {question_index} вне диапазона")
            return
        
        question_data = battle['questions'][question_index]
        question_text = question_data['question']
        options = question_data['options']
        
        # Сбрасываем флаги ответов
        for player_data in battle['players'].values():
            player_data['answered'] = False
        
        # Отменяем старые таймеры
        for timer in battle.get('question_timers', {}).values():
            if timer and timer.is_alive():
                timer.cancel()
        
        battle['question_timers'] = {}
        
        for chat_id in battle['players'].keys():
            try:
                markup = types.InlineKeyboardMarkup(row_width=2)
                buttons = [
                    types.InlineKeyboardButton(
                        option, 
                        callback_data=f"online_answer_{battle_id}_{question_index}_{i}"
                    )
                    for i, option in enumerate(options)
                ]
                markup.add(*buttons)
                
                message_text = (
                    f"❓ Вопрос {question_index + 1}/{len(battle['questions'])}\n\n"
                    f"{question_text}\n\n"
                    f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд\n"
                    f"💡 Для ответа используйте команду /answer <номер>\n"
                    f"Например: /answer 1"
                )
                
                connection_manager.safe_send_message(chat_id, message_text, reply_markup=markup)
                
                # Устанавливаем таймер для каждого игрока
                timer = threading.Timer(
                    QUESTION_TIMEOUT, 
                    question_timeout_handler, 
                    args=[chat_id, True, battle_id]
                )
                timer.start()
                battle['question_timers'][chat_id] = timer
                
            except Exception as e:
                logger.error(f"Ошибка отправки вопроса игроку {chat_id}: {e}")
                connection_manager.safe_send_message(chat_id, "❌ Ошибка при отправке вопроса. Попробуйте перезапустить батл.")
                
    except Exception as e:
        logger.error(f"Критическая ошибка в send_online_question: {e}", exc_info=True)

def send_next_question(chat_id: int):
    """Отправка следующего вопроса в локальной игре"""
    try:
        game = game_manager.get_game(chat_id)
        if not game:
            logger.warning(f"Попытка отправить вопрос для несуществующей игры {chat_id}")
            return
        
        if game['current_question_index'] < len(game['questions']):
            question_data = game['questions'][game['current_question_index']]
            question_text = question_data['question']
            options = question_data['options']
            
            game_manager.cleanup_previous_message(chat_id)
            
            # Отменяем предыдущий таймер если есть
            if chat_id in game_manager.question_timers:
                game_manager.question_timers[chat_id].cancel()
            
            # Создание inline клавиатуры
            markup = types.InlineKeyboardMarkup(row_width=2)
            buttons = [
                types.InlineKeyboardButton(
                    option, 
                    callback_data=f"answer_{game['current_question_index']}_{i}"
                )
                for i, option in enumerate(options)
            ]
            markup.add(*buttons)
            
            mode_text = "🏃‍♂️ Марафон" if game.get('mode') == 'marathon' else "Локальный батл"
            current_player_text = ""
            
            if game.get('mode') != 'marathon':
                current_player_text = f"👤 {list(game['score'].keys())[game['current_player'] - 1]}, ваш вопрос:\n\n"
            
            message_text = (
                f"❓ {mode_text} - Вопрос {game['current_question_index'] + 1}/{len(game['questions'])}\n"
                f"{current_player_text}"
                f"{question_text}\n\n"
                f"⏱️ Время на ответ: {QUESTION_TIMEOUT} секунд\n"
                f"💡 Для ответа используйте команду /answer <номер>\n"
                f"Например: /answer 1"
            )
            
            msg = connection_manager.safe_send_message(chat_id, message_text, reply_markup=markup)
            if msg is not None:
                game_manager.messages_to_delete[chat_id] = msg.message_id
            
            # Сброс флага правильного ответа
            game['answered_correctly'] = False
            game['question_start_time'] = time.time()
            
            # Устанавливаем таймер
            timer = threading.Timer(QUESTION_TIMEOUT, question_timeout_handler, args=[chat_id])
            timer.start()
            game_manager.question_timers[chat_id] = timer
            
        else:
            end_game(chat_id)
            
    except Exception as e:
        logger.error(f"Ошибка при отправке локального вопроса: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при отправке вопроса. Попробуйте перезапустить игру.")

@bot.callback_query_handler(func=lambda call: call.data.startswith('answer_'))
def handle_local_answer(call):
    """Обработчик ответов в локальной игре"""
    chat_id = call.message.chat.id
    
    try:
        game = game_manager.get_game(chat_id)
        
        if not game:
            bot.answer_callback_query(call.id, "❌ Игра не найдена или завершена")
            return
        
        if game['answered_correctly']:
            bot.answer_callback_query(call.id, "✅ На этот вопрос уже дан правильный ответ!")
            return
        
        # Парсим данные кнопки
        try:
            data_parts = call.data.replace('answer_', '').split('_')
            question_index = int(data_parts[0])
            selected_option = int(data_parts[1])
        except (ValueError, IndexError):
            bot.answer_callback_query(call.id, "❌ Ошибка обработки ответа")
            return
        
        if question_index != game['current_question_index']:
            bot.answer_callback_query(call.id, "❌ Этот вопрос уже недоступен")
            return
        
        # Отменяем таймер
        if chat_id in game_manager.question_timers:
            game_manager.question_timers[chat_id].cancel()
            del game_manager.question_timers[chat_id]
        
        current_player = game['current_player']
        question_data = game['questions'][question_index]
        correct_answer_index = question_data['correct']
        
        game_manager.cleanup_previous_message(chat_id)
        
        if selected_option == correct_answer_index:
            # Правильный ответ
            if game.get('mode') == 'marathon':
                game['score']['Игрок 1'] += 1
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
                game['score'][player_key] += 1
            
            game['answered_correctly'] = True
            
            response_text = (
                f"✅ Правильно! {player_key} получает 1 очко.\n\n"
                f"📊 Текущий счёт: {format_score(game['score'])}"
            )
            msg = connection_manager.safe_send_message(chat_id, response_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
            
            # Переход к следующему вопросу
            if game.get('mode') != 'marathon':
                game['current_player'] = (current_player % game['num_players']) + 1
            game['current_question_index'] += 1
            
            threading.Timer(2.0, send_next_question, args=[chat_id]).start()
        else:
            # Неправильный ответ
            if game.get('mode') == 'marathon':
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
                
            correct_option = question_data['options'][correct_answer_index]
            
            response_text = (
                f"❌ Неправильно, {player_key}.\n\n"
                f"Правильный ответ: {correct_option}\n\n"
            )
            
            if game.get('mode') == 'marathon':
                response_text += "Продолжаем марафон!"
                game['current_question_index'] += 1
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            else:
                response_text += "Переходим к следующему игроку."
                # Переход к следующему игроку
                game['current_player'] = (current_player % game['num_players']) + 1
                
                # Если все игроки ответили неправильно, переходим к следующему вопросу
                if game['current_player'] == 1:  # Круг завершен
                    game['current_question_index'] += 1
                    threading.Timer(2.0, send_next_question, args=[chat_id]).start()
                else:
                    threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            
            msg = connection_manager.safe_send_message(chat_id, response_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
        
        bot.answer_callback_query(call.id)
        
    except Exception as e:
        logger.error(f"Ошибка при обработке локального ответа: {e}", exc_info=True)
        bot.answer_callback_query(call.id, "❌ Произошла ошибка при обработке ответа")

@bot.callback_query_handler(func=lambda call: call.data.startswith('online_answer_'))
def handle_online_answer(call):
    """Обработчик ответов в онлайн батле"""
    chat_id = call.message.chat.id
    
    try:
        battle = game_manager.online_battle.get_battle(chat_id)
        
        if not battle:
            bot.answer_callback_query(call.id, "❌ Батл не найден или завершен")
            return
        
        if battle['players'][chat_id]['answered']:
            bot.answer_callback_query(call.id, "✅ Вы уже ответили на этот вопрос!")
            return
        
        # Парсим данные кнопки
        try:
            data_parts = call.data.replace('online_answer_', '').split('_')
            battle_id = data_parts[0]
            question_index = int(data_parts[1])
            selected_option = int(data_parts[2])
        except (ValueError, IndexError):
            bot.answer_callback_query(call.id, "❌ Ошибка обработки ответа")
            return
        
        if question_index != battle['current_question']:
            bot.answer_callback_query(call.id, "❌ Этот вопрос уже недоступен")
            return
        
        # Отменяем таймер для этого игрока
        if chat_id in battle.get('question_timers', {}):
            timer = battle['question_timers'][chat_id]
            if timer and timer.is_alive():
                timer.cancel()
        
        question_data = battle['questions'][question_index]
        correct_answer_index = question_data['correct']
        
        # Отмечаем, что игрок ответил
        battle['players'][chat_id]['answered'] = True
        
        if selected_option == correct_answer_index:
            # Правильный ответ
            battle['players'][chat_id]['score'] += 1
            bot.answer_callback_query(call.id, "✅ Правильный ответ! +1 очко")
        else:
            correct_option = question_data['options'][correct_answer_index]
            bot.answer_callback_query(call.id, f"❌ Неправильно. Верный ответ: {correct_option}")
        
        # Проверяем, ответили ли все игроки
        all_answered = all(p['answered'] for p in battle['players'].values())
        
        if all_answered:
            # Отменяем все оставшиеся таймеры
            for timer in battle.get('question_timers', {}).values():
                if timer and timer.is_alive():
                    timer.cancel()
            
            # Показываем результаты раунда
            result_text = "📊 Результаты раунда:\n\n"
            for player_id, player_data in battle['players'].items():
                result_text += f"👤 {player_data['username']}: {player_data['score']} очков\n"
            
            for player_id in battle['players'].keys():
                connection_manager.safe_send_message(player_id, result_text)
            
            # Переходим к следующему вопросу
            battle['current_question'] += 1
            
            if battle['current_question'] < len(battle['questions']):
                threading.Timer(3.0, send_online_question, args=[battle_id, battle['current_question']]).start()
            else:
                # Батл завершен
                threading.Timer(3.0, end_online_battle, args=[battle_id]).start()
        
    except Exception as e:
        logger.error(f"Ошибка при обработке онлайн ответа: {e}", exc_info=True)
        bot.answer_callback_query(call.id, "❌ Произошла ошибка при обработке ответа")

def end_online_battle(battle_id: str):
    """Завершение онлайн батла"""
    try:
        battle = game_manager.online_battle.active_battles.get(battle_id)
        if not battle:
            logger.warning(f"Попытка завершить несуществующий батл {battle_id}")
            return
        
        # Определяем победителя
        players = list(battle['players'].items())
        if len(players) != 2:
            logger.error(f"Неверное количество игроков в батле {battle_id}: {len(players)}")
            return
            
        player1_id, player1_data = players[0]
        player2_id, player2_data = players[1]
        
        # Устанавливаем статус "не в игре" для обоих игроков
        ad_manager.set_in_game(player1_id, False)
        ad_manager.set_in_game(player2_id, False)
        
        if player1_data['score'] > player2_data['score']:
            winner_id, winner_data = player1_id, player1_data
            loser_id, loser_data = player2_id, player2_data
        elif player2_data['score'] > player1_data['score']:
            winner_id, winner_data = player2_id, player2_data
            loser_id, loser_data = player1_id, player1_data
        else:
            winner_id = winner_data = loser_id = loser_data = None
        
        # Сохраняем статистику для обоих игроков
        try:
            if winner_data is None:
                # Ничья - никто не выигрывает
                stats_manager.add_online_battle_result(player1_id, player1_data['username'], False)
                stats_manager.add_online_battle_result(player2_id, player2_data['username'], False)
            else:
                # Есть победитель
                stats_manager.add_online_battle_result(winner_id, winner_data['username'], True)
                stats_manager.add_online_battle_result(loser_id, loser_data['username'], False)
        except Exception as e:
            logger.error(f"Ошибка сохранения статистики батла: {e}")
        
        # Отправляем результаты
        for player_id, player_data in battle['players'].items():
            try:
                if winner_data is None:
                    # Ничья
                    final_text = (
                        "🤝 Онлайн батл завершен - НИЧЬЯ!\n\n"
                        "📊 Финальный счет:\n"
                        f"👤 {player1_data['username']}: {player1_data['score']}\n"
                        f"👤 {player2_data['username']}: {player2_data['score']}\n\n"
                        "Отличная игра! 🎉\n\n"
                        "📈 Используйте /my_stats для просмотра вашей статистики\n\n"
                        f"{ad_manager.get_ad_scale_status(player_id)}"
                    )
                elif player_id == winner_id:
                    # Победитель
                    final_text = (
                        "🏆 ПОБЕДА В ОНЛАЙН БАТЛЕ!\n\n"
                        "📊 Финальный счет:\n"
                        f"👤 Вы: {winner_data['score']} очков\n"
                        f"👤 {loser_data['username']}: {loser_data['score']} очков\n\n"
                        "Поздравляем с победой! 🎉\n\n"
                        "📈 Используйте /my_stats для просмотра вашей статистики\n\n"
                        f"{ad_manager.get_ad_scale_status(player_id)}"
                    )
                else:
                    # Проигравший
                    final_text = (
                        "😔 Поражение в онлайн батле\n\n"
                        "📊 Финальный счет:\n"
                        f"👤 {winner_data['username']}: {winner_data['score']} очков\n"
                        f"👤 Вы: {loser_data['score']} очков\n\n"
                        "В следующий раз повезет больше! 💪\n\n"
                        "📈 Используйте /my_stats для просмотра вашей статистики\n\n"
                        f"{ad_manager.get_ad_scale_status(player_id)}"
                    )
                
                connection_manager.safe_send_message(player_id, final_text)
                
            except Exception as e:
                logger.error(f"Ошибка отправки финальных результатов игроку {player_id}: {e}")
        
        # Удаляем батл
        game_manager.online_battle.end_battle(battle_id)
        
    except Exception as e:
        logger.error(f"Критическая ошибка при завершении батла {battle_id}: {e}", exc_info=True)

def format_score(score: Dict[str, int]) -> str:
    """Форматирование счёта"""
    return ', '.join(f'{player}: {points}' for player, points in score.items())

@bot.message_handler(commands=['score'])
def show_score(message):
    """Показать текущий счёт"""
    chat_id = message.chat.id
    
    try:
        # Проверяем локальную игру
        game = game_manager.get_game(chat_id)
        if game:
            game_manager.cleanup_previous_message(chat_id)
            
            mode_text = "🏃‍♂️ Марафон" if game.get('mode') == 'marathon' else "📊 Локальный батл"
            progress = f"{game['current_question_index']}/{len(game['questions'])}"
            
            score_text = (
                f"{mode_text} - Текущий счёт:\n\n"
                f"{format_score(game['score'])}\n\n"
                f"📊 Прогресс: {progress} вопросов"
            )
            
            msg = connection_manager.safe_send_message(chat_id, score_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
            return
        
        # Проверяем онлайн батл
        battle = game_manager.online_battle.get_battle(chat_id)
        if battle:
            progress = f"{battle['current_question']}/{len(battle['questions'])}"
            score_text = (
                "📊 Текущий счёт онлайн батла:\n\n"
            )
            for player_data in battle['players'].values():
                score_text += f"👤 {player_data['username']}: {player_data['score']} очков\n"
            
            score_text += f"\n📊 Прогресс: {progress} вопросов"
            connection_manager.safe_send_message(chat_id, score_text)
            return
        
        connection_manager.safe_send_message(chat_id, "❌ Игра не начата. Используйте /local_battle, /marathon или /online_battle")
        
    except Exception as e:
        logger.error(f"Ошибка при показе счета: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при получении счета")

@bot.message_handler(commands=['answer'])
def answer_command(message):
    """Команда для ответа на вопросы"""
    chat_id = message.chat.id
    
    try:
        # Парсим ответ
        parts = message.text.split()
        if len(parts) != 2:
            connection_manager.safe_send_message(
                chat_id, 
                "❌ Неверный формат команды.\n"
                "Используйте: /answer <номер_варианта>\n"
                "Например: /answer 1"
            )
            return
        
        try:
            answer_num = int(parts[1])
            if answer_num < 1 or answer_num > 4:
                connection_manager.safe_send_message(chat_id, "❌ Номер ответа должен быть от 1 до 4")
                return
            
            selected_option = answer_num - 1  # Преобразуем в индекс (0-3)
        except ValueError:
            connection_manager.safe_send_message(chat_id, "❌ Номер ответа должен быть числом от 1 до 4")
            return
        
        # Проверяем локальную игру
        game = game_manager.get_game(chat_id)
        if game:
            handle_local_answer_command(chat_id, selected_option)
            return
        
        # Проверяем онлайн батл
        battle = game_manager.online_battle.get_battle(chat_id)
        if battle:
            handle_online_answer_command(chat_id, selected_option)
            return
        
        connection_manager.safe_send_message(chat_id, "❌ Игра не начата. Используйте /local_battle, /marathon или /online_battle")
        
    except Exception as e:
        logger.error(f"Ошибка в команде /answer: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при обработке ответа")

def handle_local_answer_command(chat_id: int, selected_option: int):
    """Обработка ответа через команду в локальной игре"""
    try:
        game = game_manager.get_game(chat_id)
        
        if not game:
            connection_manager.safe_send_message(chat_id, "❌ Игра не найдена или завершена")
            return
        
        if game['answered_correctly']:
            connection_manager.safe_send_message(chat_id, "✅ На этот вопрос уже дан правильный ответ!")
            return
        
        # Отменяем таймер
        if chat_id in game_manager.question_timers:
            game_manager.question_timers[chat_id].cancel()
            del game_manager.question_timers[chat_id]
        
        question_index = game['current_question_index']
        current_player = game['current_player']
        question_data = game['questions'][question_index]
        correct_answer_index = question_data['correct']
        
        game_manager.cleanup_previous_message(chat_id)
        
        if selected_option == correct_answer_index:
            # Правильный ответ
            if game.get('mode') == 'marathon':
                game['score']['Игрок 1'] += 1
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
                game['score'][player_key] += 1
            
            game['answered_correctly'] = True
            
            response_text = (
                f"✅ Правильно! {player_key} получает 1 очко.\n\n"
                f"📊 Текущий счёт: {format_score(game['score'])}"
            )
            msg = connection_manager.safe_send_message(chat_id, response_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
            
            # Переход к следующему вопросу
            if game.get('mode') != 'marathon':
                game['current_player'] = (current_player % game['num_players']) + 1
            game['current_question_index'] += 1
            
            threading.Timer(2.0, send_next_question, args=[chat_id]).start()
        else:
            # Неправильный ответ
            if game.get('mode') == 'marathon':
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
                
            correct_option = question_data['options'][correct_answer_index]
            
            response_text = (
                f"❌ Неправильно, {player_key}.\n\n"
                f"Правильный ответ: {correct_option}\n\n"
            )
            
            if game.get('mode') == 'marathon':
                response_text += "Продолжаем марафон!"
                game['current_question_index'] += 1
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            else:
                response_text += "Переходим к следующему игроку."
                # Переход к следующему игроку
                game['current_player'] = (current_player % game['num_players']) + 1
                
                # Если все игроки ответили неправильно, переходим к следующему вопросу
                if game['current_player'] == 1:  # Круг завершен
                    game['current_question_index'] += 1
                    threading.Timer(2.0, send_next_question, args=[chat_id]).start()
                else:
                    threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            
            msg = connection_manager.safe_send_message(chat_id, response_text)
            game_manager.messages_to_delete[chat_id] = msg.message_id
        
    except Exception as e:
        logger.error(f"Ошибка при обработке локального ответа через команду: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при обработке ответа")

def handle_online_answer_command(chat_id: int, selected_option: int):
    """Обработка ответа через команду в онлайн батле"""
    try:
        battle = game_manager.online_battle.get_battle(chat_id)
        
        if not battle:
            connection_manager.safe_send_message(chat_id, "❌ Батл не найден или завершен")
            return
        
        if battle['players'][chat_id]['answered']:
            connection_manager.safe_send_message(chat_id, "✅ Вы уже ответили на этот вопрос!")
            return
        
        # Отменяем таймер для этого игрока
        if chat_id in battle.get('question_timers', {}):
            timer = battle['question_timers'][chat_id]
            if timer and timer.is_alive():
                timer.cancel()
        
        question_index = battle['current_question']
        question_data = battle['questions'][question_index]
        correct_answer_index = question_data['correct']
        
        # Отмечаем, что игрок ответил
        battle['players'][chat_id]['answered'] = True
        
        if selected_option == correct_answer_index:
            # Правильный ответ
            battle['players'][chat_id]['score'] += 1
            connection_manager.safe_send_message(chat_id, "✅ Правильный ответ! +1 очко")
        else:
            correct_option = question_data['options'][correct_answer_index]
            connection_manager.safe_send_message(chat_id, f"❌ Неправильно. Верный ответ: {correct_option}")
        
        # Проверяем, ответили ли все игроки
        all_answered = all(p['answered'] for p in battle['players'].values())
        
        if all_answered:
            # Отменяем все оставшиеся таймеры
            for timer in battle.get('question_timers', {}).values():
                if timer and timer.is_alive():
                    timer.cancel()
            
            # Показываем результаты раунда
            result_text = "📊 Результаты раунда:\n\n"
            for player_id, player_data in battle['players'].items():
                result_text += f"👤 {player_data['username']}: {player_data['score']} очков\n"
            
            battle_id = game_manager.online_battle.player_in_battle[chat_id]
            for player_id in battle['players'].keys():
                connection_manager.safe_send_message(player_id, result_text)
            
            # Переходим к следующему вопросу
            battle['current_question'] += 1
            
            if battle['current_question'] < len(battle['questions']):
                threading.Timer(3.0, send_online_question, args=[battle_id, battle['current_question']]).start()
            else:
                # Батл завершен
                threading.Timer(3.0, end_online_battle, args=[battle_id]).start()
        
    except Exception as e:
        logger.error(f"Ошибка при обработке онлайн ответа через команду: {e}", exc_info=True)
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при обработке ответа")

@bot.message_handler(commands=['end_game'])
def end_game_command(message):
    """Команда завершения игры"""
    chat_id = message.chat.id
    
    # Проверяем локальную игру
    if chat_id in game_manager.games:
        end_game(chat_id)
        return
    
    # Проверяем онлайн батл
    if chat_id in game_manager.online_battle.player_in_battle:
        battle_id = game_manager.online_battle.player_in_battle[chat_id]
        battle = game_manager.online_battle.active_battles.get(battle_id)
        
        if battle:
            # Уведомляем всех игроков о досрочном завершении
            for player_id in battle['players'].keys():
                connection_manager.safe_send_message(
                    player_id,
                    "⏹️ Онлайн батл был досрочно завершен одним из игроков"
                )
            
            game_manager.online_battle.end_battle(battle_id)
        return
    
    connection_manager.safe_send_message(chat_id, "❌ Игра не начата.")

def end_game(chat_id: int):
    """Завершение локальной игры"""
    game = game_manager.get_game(chat_id)
    
    if not game:
        connection_manager.safe_send_message(chat_id, "❌ Игра не начата.")
        return
    
    game_manager.cleanup_previous_message(chat_id)
    
    # Устанавливаем статус "не в игре"
    ad_manager.set_in_game(chat_id, False)
    
    mode_text = "🏃‍♂️ Интеллектуальный марафон" if game.get('mode') == 'marathon' else "🎯 Локальный батл"
    
    # Определение победителя
    max_score = max(game['score'].values())
    winners = [player for player, score in game['score'].items() if score == max_score]
    
    if len(winners) == 1:
        winner_text = f"🏆 Победитель: {winners[0]}!"
    else:
        winner_text = f"🤝 Ничья между: {', '.join(winners)}!"
    
    completed_questions = game['current_question_index']
    total_questions = len(game['questions'])
    
    # Сохраняем статистику марафона
    if game.get('mode') == 'marathon':
        try:
            # Получаем информацию о пользователе из сообщения
            user_id = chat_id  # В данном случае chat_id = user_id для личных чатов
            username = f"User_{user_id}"  # Базовое имя, если не удается получить username
            
            # Получаем счет игрока в марафоне
            player_score = game['score'].get('Игрок 1', 0)
            
            stats_manager.add_marathon_result(user_id, username, player_score, total_questions)
            
            additional_text = "\n\n📈 Статистика марафона сохранена!\nИспользуйте /my_stats для просмотра"
        except Exception as e:
            logger.error(f"Ошибка сохранения статистики марафона: {e}")
            additional_text = ""
    else:
        additional_text = ""
    
    final_text = (
        f"{mode_text} завершен!\n\n"
        f"📊 Финальные результаты:\n{format_score(game['score'])}\n\n"
        f"📚 Пройдено вопросов: {completed_questions}/{total_questions}\n\n"
        f"{winner_text}\n\n"
        f"Спасибо за игру! 🎉{additional_text}\n\n"
        f"{ad_manager.get_ad_scale_status(chat_id)}"
    )
    
    msg = connection_manager.safe_send_message(chat_id, final_text)
    game_manager.messages_to_delete[chat_id] = msg.message_id
    
    # Удаление игры
    game_manager.delete_game(chat_id)

@bot.message_handler(commands=['rating'])
def show_rating_command(message):
    """Показать общий рейтинг"""
    chat_id = message.chat.id
    
    try:
        battles_top = stats_manager.get_online_battles_leaderboard(5)
        marathons_top = stats_manager.get_marathon_leaderboard(5)
        
        rating_text = "🏆 ОБЩИЙ РЕЙТИНГ EXAMMASTER\n\n"
        
        # Топ по онлайн баталиям
        rating_text += "⚔️ ТОП ПО ОНЛАЙН БАТАЛИЯМ:\n"
        if battles_top:
            for i, player in enumerate(battles_top, 1):
                emoji = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
                win_rate = f"{player['win_rate']:.1f}%"
                rating_text += f"{emoji} {player['display_name']}: {player['wins']} побед ({win_rate})\n"
        else:
            rating_text += "Пока нет данных\n"
        
        rating_text += "\n🏃‍♂️ ТОП ПО МАРАФОНАМ:\n"
        if marathons_top:
            for i, player in enumerate(marathons_top, 1):
                emoji = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i}."
                marathon_info = f"{player['completed']} завершено"
                if player['best_score'] > 0:
                    marathon_info += f", лучший: {player['best_score']}"
                rating_text += f"{emoji} {player['display_name']}: {marathon_info}\n"
        else:
            rating_text += "Пока нет данных\n"
        
        rating_text += "\n💡 Играйте больше, чтобы попасть в рейтинг!"
        
        connection_manager.safe_send_message(chat_id, rating_text)
        
    except Exception as e:
        logger.error(f"Ошибка при отображении рейтинга: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке рейтинга")

@bot.message_handler(commands=['my_stats'])
def show_my_stats_command(message):
    """Показать личную статистику"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    try:
        stats = stats_manager.get_player_stats(user_id, username)
        display_name = stats_manager.get_display_name(user_id, username)
        
        # Расчет процента побед
        win_rate = 0
        if stats['online_battles'] > 0:
            win_rate = (stats['online_wins'] / stats['online_battles']) * 100
        
        custom_nick_info = ""
        if stats.get('custom_nickname'):
            custom_nick_info = f"🎭 Игровой никнейм: {stats['custom_nickname']}\n"
        
        stats_text = (
            f"📊 Статистика игрока {display_name}\n\n"
            f"👤 Telegram: @{username}\n"
            f"{custom_nick_info}\n"
            f"⚔️ ОНЛАЙН БАТАЛИИ:\n"
            f"🏆 Побед: {stats['online_wins']}\n"
            f"🎯 Всего боев: {stats['online_battles']}\n"
            f"📈 Процент побед: {win_rate:.1f}%\n\n"
            f"🏃‍♂️ МАРАФОНЫ:\n"
            f"✅ Завершено (100/100): {stats['marathons_completed']}\n"
            f"🎯 Лучший результат: {stats['best_marathon_score']}\n\n"
            f"📅 Последнее обновление: {stats['last_updated'][:10]}"
        )
        
        connection_manager.safe_send_message(chat_id, stats_text)
        
    except Exception as e:
        logger.error(f"Ошибка при отображении статистики: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке статистики")

@bot.message_handler(commands=['top_battles'])
def show_top_battles_command(message):
    """Показать топ по онлайн баталиям"""
    chat_id = message.chat.id
    
    try:
        top_players = stats_manager.get_online_battles_leaderboard(10)
        
        if not top_players:
            connection_manager.safe_send_message(chat_id, "❌ Пока нет данных по онлайн баталиям")
            return
        
        top_text = "⚔️ ТОП-10 ПО ОНЛАЙН БАТАЛИЯМ\n\n"
        
        for i, player in enumerate(top_players, 1):
            emoji = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i:2d}."
            win_rate = f"{player['win_rate']:.1f}%"
            top_text += (
                f"{emoji} {player['display_name']}\n"
                f"    🏆 {player['wins']} побед из {player['battles']} ({win_rate})\n\n"
            )
        
        top_text += "💪 Играйте в онлайн баталии, чтобы попасть в топ!"
        
        connection_manager.safe_send_message(chat_id, top_text)
        
    except Exception as e:
        logger.error(f"Ошибка при отображении топа баталий: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке топа")

@bot.message_handler(commands=['top_marathons'])
def show_top_marathons_command(message):
    """Показать топ по марафонам"""
    chat_id = message.chat.id
    
    try:
        top_players = stats_manager.get_marathon_leaderboard(10)
        
        if not top_players:
            connection_manager.safe_send_message(chat_id, "❌ Пока нет данных по марафонам")
            return
        
        top_text = "🏃‍♂️ ТОП-10 ПО МАРАФОНАМ\n\n"
        
        for i, player in enumerate(top_players, 1):
            emoji = "🥇" if i == 1 else "🥈" if i == 2 else "🥉" if i == 3 else f"{i:2d}."
            marathon_info = f"{player['completed']} завершено"
            if player['best_score'] > 0:
                marathon_info += f", лучший результат: {player['best_score']}"
            
            top_text += f"{emoji} {player['display_name']}\n    {marathon_info}\n\n"
        
        top_text += "🏃‍♂️ Проходите марафоны, чтобы попасть в топ!"
        
        connection_manager.safe_send_message(chat_id, top_text)
        
    except Exception as e:
        logger.error(f"Ошибка при отображении топа марафонов: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке топа")

@bot.message_handler(commands=['profile'])
def show_profile_command(message):
    """Показать профиль игрока"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    try:
        stats = stats_manager.get_player_stats(user_id, username)
        display_name = stats_manager.get_display_name(user_id, username)
        
        profile_text = (
            f"👤 ПРОФИЛЬ ИГРОКА\n\n"
            f"🆔 ID: {user_id}\n"
            f"📱 Telegram: @{username}\n"
        )
        
        if stats.get('custom_nickname'):
            profile_text += f"🎭 Игровой никнейм: {stats['custom_nickname']}\n"
        else:
            profile_text += f"🎭 Игровой никнейм: не установлен\n"
        
        profile_text += (
            f"\n📊 СТАТИСТИКА:\n"
            f"⚔️ Онлайн боев: {stats['online_battles']} (побед: {stats['online_wins']})\n"
            f"🏃‍♂️ Марафонов завершено: {stats['marathons_completed']}\n"
            f"🎯 Лучший результат в марафоне: {stats['best_marathon_score']}\n\n"
            f"💡 УПРАВЛЕНИЕ ПРОФИЛЕМ:\n"
            f"✏️ /set_nickname <имя> — установить никнейм\n"
            f"🗑️ /remove_nickname — удалить никнейм\n"
            f"📈 /my_stats — подробная статистика"
        )
        
        connection_manager.safe_send_message(chat_id, profile_text)
        
    except Exception as e:
        logger.error(f"Ошибка при отображении профиля: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке профиля")

@bot.message_handler(commands=['set_nickname'])
def set_nickname_command(message):
    """Установить кастомный никнейм"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    try:
        # Парсим никнейм из команды
        parts = message.text.split(maxsplit=1)
        if len(parts) != 2:
            connection_manager.safe_send_message(
                chat_id,
                "❌ Неверный формат команды.\n\n"
                "Используйте: /set_nickname <ваш_никнейм>\n"
                "Например: /set_nickname Игрок2025\n\n"
                "📋 Требования к никнейму:\n"
                "• От 3 до 20 символов\n"
                "• Только буквы (латиница/кириллица), цифры и подчеркивания\n"
                "• Должен быть уникальным"
            )
            return
        
        new_nickname = parts[1].strip()
        
        # Валидация никнейма
        if not is_valid_nickname(new_nickname):
            connection_manager.safe_send_message(
                chat_id,
                "❌ Некорректный никнейм!\n\n"
                "📋 Требования к никнейму:\n"
                "• От 3 до 20 символов\n"
                "• Только буквы (латиница/кириллица), цифры и подчеркивания\n"
                "• Без пробелов и специальных символов\n\n"
                "Примеры корректных никнеймов: Игрок123, Player_2025, АлексейМ"
            )
            return
        
        # Проверка уникальности
        if not is_nickname_unique(new_nickname, user_id, stats_manager):
            connection_manager.safe_send_message(
                chat_id,
                f"❌ Никнейм '{new_nickname}' уже занят!\n\n"
                "Попробуйте другой вариант или добавьте цифры."
            )
            return
        
        # Устанавливаем никнейм
        stats_manager.set_custom_nickname(user_id, username, new_nickname)
        
        connection_manager.safe_send_message(
            chat_id,
            f"✅ Никнейм успешно установлен!\n\n"
            f"🎭 Ваш новый игровой никнейм: {new_nickname}\n\n"
            "Теперь в играх и рейтингах вы будете отображаться под этим именем."
        )
        
    except Exception as e:
        logger.error(f"Ошибка при установке никнейма: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при установке никнейма")

@bot.message_handler(commands=['remove_nickname'])
def remove_nickname_command(message):
    """Удалить кастомный никнейм"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        stats = stats_manager.get_player_stats(user_id, username)
        
        if not stats.get('custom_nickname'):
            connection_manager.safe_send_message(
                chat_id,
                "❌ У вас не установлен кастомный никнейм.\n\n"
                "Используйте /set_nickname для установки никнейма."
            )
            return
        
        old_nickname = stats['custom_nickname']
        stats_manager.remove_custom_nickname(user_id, username)
        
        connection_manager.safe_send_message(
            chat_id,
            f"✅ Кастомный никнейм удален!\n\n"
            f"🗑️ Удаленный никнейм: {old_nickname}\n"
            f"👤 Теперь используется: @{username}\n\n"
            "Вы можете установить новый никнейм с помощью /set_nickname"
        )
        
        # Показываем рекламу если нужно
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при удалении никнейма: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при удалении никнейма")

@bot.message_handler(commands=['ad_status'])
def show_ad_status_command(message):
    """Показать статус шкалы рекламы"""
    chat_id = message.chat.id
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        status_text = (
            "📊 СТАТУС СИСТЕМЫ РЕКЛАМЫ\n\n"
            f"{ad_manager.get_ad_scale_status(chat_id)}\n\n"
            f"📈 Прирост за команду: +{AD_SCALE_COMMAND_INCREMENT}%\n"
            f"🕐 Пассивный прирост: +{AD_SCALE_PASSIVE_INCREMENT}% каждые {AD_PASSIVE_INTERVAL//60} мин\n"
            f"⚡ Активная реклама: {AD_COUNTDOWN_SECONDS_ACTIVE} сек\n"
            f"🔄 Пассивная реклама: не исчезает\n\n"
            "💡 Играйте, чтобы убрать пассивную рекламу!"
        )
        
        is_in_game = ad_manager.user_in_game.get(chat_id, False)
        if is_in_game:
            status_text += "\n\n🎮 Сейчас вы в игре - реклама не показывается"
        
        connection_manager.safe_send_message(chat_id, status_text)
        
        # Показываем рекламу если нужно
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при показе статуса рекламы: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при получении статуса рекламы")

# Система рекламы теперь интегрирована в каждую команду индивидуально

@bot.message_handler(commands=['leave_review'])
def leave_review_command(message):
    """Команда для оставления отзыва"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        # Проверяем, есть ли уже отзыв
        existing_review = reviews_manager.get_user_review(user_id)
        
        if existing_review:
            action_text = "изменить"
            current_info = (
                f"\n\n📝 Ваш текущий отзыв:\n"
                f"⭐ Оценка: {existing_review['rating']}/5\n"
                f"💬 Текст: {existing_review['text']}\n"
                f"📅 Дата: {existing_review['date'][:10]}"
            )
        else:
            action_text = "оставить"
            current_info = ""
        
        # Устанавливаем состояние ожидания рейтинга
        game_manager.user_states[chat_id] = 'waiting_review_rating'
        game_manager.user_data[chat_id] = {'action': 'review'}
        
        instruction_text = (
            f"⭐ ОСТАВИТЬ ОТЗЫВ О EXAMMASTER\n\n"
            f"Вы хотите {action_text} отзыв о боте.{current_info}\n\n"
            f"📝 Шаг 1 из 2: Оцените бота от 1 до 5 звезд\n"
            f"Отправьте число от 1 до 5:\n\n"
            f"⭐ 1 — Очень плохо\n"
            f"⭐⭐ 2 — Плохо\n"
            f"⭐⭐⭐ 3 — Средне\n"
            f"⭐⭐⭐⭐ 4 — Хорошо\n"
            f"⭐⭐⭐⭐⭐ 5 — Отлично"
        )
        
        connection_manager.safe_send_message(chat_id, instruction_text)
        
    except Exception as e:
        logger.error(f"Ошибка при команде отзыва: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка. Попробуйте снова.")

@bot.message_handler(func=lambda message: game_manager.user_states.get(message.chat.id) == 'waiting_review_rating')
def handle_review_rating(message):
    """Обработка рейтинга отзыва"""
    chat_id = message.chat.id
    
    try:
        rating = int(message.text.strip())
        
        if rating < 1 or rating > 5:
            connection_manager.safe_send_message(chat_id, "❌ Оценка должна быть от 1 до 5. Попробуйте снова:")
            return
        
        # Сохраняем рейтинг и переходим к тексту
        game_manager.user_data[chat_id]['rating'] = rating
        game_manager.user_states[chat_id] = 'waiting_review_text'
        
        stars = "⭐" * rating
        connection_manager.safe_send_message(
            chat_id,
            f"✅ Оценка принята: {stars} ({rating}/5)\n\n"
            f"📝 Шаг 2 из 2: Напишите текст отзыва\n"
            f"💡 Расскажите, что вам понравилось или не понравилось в боте:"
        )
        
    except ValueError:
        connection_manager.safe_send_message(chat_id, "❌ Введите число от 1 до 5:")

@bot.message_handler(func=lambda message: game_manager.user_states.get(message.chat.id) == 'waiting_review_text')
def handle_review_text(message):
    """Обработка текста отзыва"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"
    
    try:
        review_text = message.text.strip()
        
        if len(review_text) < 10:
            connection_manager.safe_send_message(chat_id, "❌ Отзыв слишком короткий. Напишите минимум 10 символов:")
            return
        
        if len(review_text) > 500:
            connection_manager.safe_send_message(chat_id, "❌ Отзыв слишком длинный. Максимум 500 символов:")
            return
        
        rating = game_manager.user_data[chat_id]['rating']
        
        # Проверяем, есть ли уже отзыв
        existing_review = reviews_manager.get_user_review(user_id)
        
        if existing_review:
            success = reviews_manager.update_review(user_id, username, rating, review_text)
            action_text = "обновлен"
        else:
            success = reviews_manager.add_review(user_id, username, rating, review_text)
            action_text = "добавлен"
        
        if success:
            stars = "⭐" * rating
            display_name = stats_manager.get_display_name(user_id, username)
            
            success_text = (
                f"✅ Отзыв успешно {action_text}!\n\n"
                f"👤 От: {display_name}\n"
                f"⭐ Оценка: {stars} ({rating}/5)\n"
                f"💬 Текст: {review_text}\n\n"
                f"Спасибо за ваш отзыв! 🙏"
            )
            
            connection_manager.safe_send_message(chat_id, success_text)
        else:
            connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при сохранении отзыва")
        
        # Очищаем состояние
        if chat_id in game_manager.user_states:
            del game_manager.user_states[chat_id]
        if chat_id in game_manager.user_data:
            del game_manager.user_data[chat_id]
        
    except Exception as e:
        logger.error(f"Ошибка при обработке текста отзыва: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при обработке отзыва")

@bot.message_handler(commands=['reviews'])
def show_reviews_command(message):
    """Показать все отзывы"""
    chat_id = message.chat.id
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        reviews = reviews_manager.get_all_reviews()
        
        if not reviews:
            connection_manager.safe_send_message(
                chat_id,
                "📝 Пока нет отзывов о боте.\n\n"
                "Станьте первым, кто оставит отзыв!\n"
                "Используйте /leave_review"
            )
            return
        
        # Показываем первые 5 отзывов
        reviews_to_show = reviews[:5]
        
        reviews_text = f"💬 ОТЗЫВЫ О EXAMMASTER ({len(reviews)} всего)\n\n"
        
        for i, review in enumerate(reviews_to_show, 1):
            stars = "⭐" * review['rating']
            date = review['date'][:10]
            
            reviews_text += (
                f"{i}. 👤 {review['display_name']}\n"
                f"   {stars} ({review['rating']}/5) • {date}\n"
                f"   💬 \"{review['text']}\"\n\n"
            )
        
        if len(reviews) > 5:
            reviews_text += f"... и еще {len(reviews) - 5} отзывов\n\n"
        
        # Добавляем статистику
        stats = reviews_manager.get_stats()
        if stats['total_reviews'] > 0:
            avg_rating = stats['average_rating']
            reviews_text += (
                f"📊 ОБЩАЯ СТАТИСТИКА:\n"
                f"⭐ Средняя оценка: {avg_rating:.1f}/5\n"
                f"📝 Всего отзывов: {stats['total_reviews']}"
            )
        
        connection_manager.safe_send_message(chat_id, reviews_text)
        
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при показе отзывов: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке отзывов")

@bot.message_handler(commands=['review_stats'])
def show_review_stats_command(message):
    """Показать статистику отзывов"""
    chat_id = message.chat.id
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        stats = reviews_manager.get_stats()
        
        if stats['total_reviews'] == 0:
            connection_manager.safe_send_message(
                chat_id,
                "📊 Пока нет статистики отзывов.\n\n"
                "Оставьте первый отзыв: /leave_review"
            )
            return
        
        # Создаем визуализацию рейтингов
        rating_bars = ""
        for rating in range(5, 0, -1):
            count = stats['rating_distribution'][rating]
            percentage = (count / stats['total_reviews']) * 100 if stats['total_reviews'] > 0 else 0
            
            # Создаем полоску
            filled_blocks = int(percentage / 10)
            bar = "█" * filled_blocks + "░" * (10 - filled_blocks)
            
            rating_bars += f"⭐{rating}: {bar} {count} ({percentage:.1f}%)\n"
        
        stats_text = (
            f"📊 СТАТИСТИКА ОТЗЫВОВ EXAMMASTER\n\n"
            f"📝 Всего отзывов: {stats['total_reviews']}\n"
            f"⭐ Средняя оценка: {stats['average_rating']:.1f}/5\n\n"
            f"📈 РАСПРЕДЕЛЕНИЕ ОЦЕНОК:\n"
            f"{rating_bars}\n"
            f"💡 Спасибо всем за отзывы!"
        )
        
        connection_manager.safe_send_message(chat_id, stats_text)
        
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при показе статистики отзывов: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке статистики")

@bot.message_handler(commands=['my_review'])
def show_my_review_command(message):
    """Показать отзыв пользователя"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        review = reviews_manager.get_user_review(user_id)
        
        if not review:
            connection_manager.safe_send_message(
                chat_id,
                "📝 Вы еще не оставили отзыв о боте.\n\n"
                "Оставьте отзыв: /leave_review"
            )
            return
        
        stars = "⭐" * review['rating']
        date = review['date'][:10]
        
        review_text = (
            f"💬 ВАШ ОТЗЫВ О EXAMMASTER\n\n"
            f"👤 От: {review['display_name']}\n"
            f"⭐ Оценка: {stars} ({review['rating']}/5)\n"
            f"📅 Дата: {date}\n"
            f"💬 Текст: \"{review['text']}\"\n\n"
            f"✏️ Изменить отзыв: /leave_review\n"
            f"🗑️ Удалить отзыв: /delete_review"
        )
        
        connection_manager.safe_send_message(chat_id, review_text)
        
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при показе личного отзыва: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при загрузке отзыва")

@bot.message_handler(commands=['delete_review'])
def delete_review_command(message):
    """Удалить отзыв пользователя"""
    chat_id = message.chat.id
    user_id = message.from_user.id
    
    ad_manager.add_command_usage(chat_id)
    
    try:
        review = reviews_manager.get_user_review(user_id)
        
        if not review:
            connection_manager.safe_send_message(
                chat_id,
                "❌ У вас нет отзыва для удаления.\n\n"
                "Оставьте отзыв: /leave_review"
            )
            return
        
        success = reviews_manager.delete_review(user_id)
        
        if success:
            connection_manager.safe_send_message(
                chat_id,
                "✅ Ваш отзыв успешно удален.\n\n"
                "Вы можете оставить новый отзыв: /leave_review"
            )
        else:
            connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при удалении отзыва")
        
        ad_manager.show_ad_if_needed(chat_id)
        
    except Exception as e:
        logger.error(f"Ошибка при удалении отзыва: {e}")
        connection_manager.safe_send_message(chat_id, "❌ Произошла ошибка при удалении отзыва")

@bot.message_handler(func=lambda message: True)
def handle_unknown(message):
    """Обработчик неизвестных команд"""
    ad_manager.add_command_usage(message.chat.id)
    connection_manager.safe_send_message(
        message.chat.id, 
        "❓ Неизвестная команда. Используйте /help для просмотра доступных команд.\n\n"
        f"{ad_manager.get_ad_scale_status(message.chat.id)}"
    )
    ad_manager.show_ad_if_needed(message.chat.id)

def main():
    """Основная функция с автоматическим переподключением"""
    logger.info("ExamMaster бот запускается...")
    
    # Запускаем мониторинг соединения
    connection_manager.start_health_check()
    
    # Основной цикл с переподключением
    while True:
        try:
            # Проверяем соединение
            if not connection_manager.is_connected or not connection_manager.check_connection():
                logger.warning("Соединение потеряно, попытка переподключения...")
                if not connection_manager.connect():
                    logger.error("Не удалось переподключиться, ожидание...")
                    time.sleep(30)  # Ждем 30 секунд перед следующей попыткой
                    continue
            
            # Запускаем polling
            logger.info("Запуск polling...")
            bot.polling(none_stop=True, timeout=30)
                
        except (ConnectionError, Timeout, RequestException, 
                NewConnectionError, MaxRetryError) as e:
            logger.warning(f"Ошибка сети: {e}")
            logger.info("Попытка переподключения...")
            if not connection_manager.reconnect():
                logger.error("Не удалось переподключиться")
                time.sleep(30)
                continue
                
        except telebot.apihelper.ApiTelegramException as e:
            logger.error(f"Telegram API ошибка: {e}")
            if "429" in str(e):  # Rate limit
                logger.info("Rate limit, ожидание...")
                time.sleep(60)
            else:
                time.sleep(10)
            continue
            
        except KeyboardInterrupt:
            logger.info("Получен сигнал остановки")
            break
            
        except Exception as e:
            logger.error(f"Неожиданная ошибка: {e}")
            logger.error(traceback.format_exc())
            time.sleep(10)
            continue
    
    # Очистка при завершении
    logger.info("Завершение работы бота...")
    connection_manager.stop_health_check()
    connection_manager.disconnect()

# Обработчик сигналов для graceful shutdown
def signal_handler(signum, frame):
    """Обработчик сигналов для корректного завершения"""
    logger.info(f"Получен сигнал {signum}, завершение работы...")
    connection_manager.stop_health_check()
    connection_manager.disconnect()
    sys.exit(0)

# Регистрируем обработчики сигналов
signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}")
        logger.error(traceback.format_exc())