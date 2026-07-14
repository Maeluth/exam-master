import random
import time
import uuid
import logging
import threading
from typing import Dict, Any, Optional

import telebot
from telebot import types

from config import QUESTION_TIMEOUT

logger = logging.getLogger(__name__)

BUILTIN_QUESTIONS = [
    {"question": "Какая планета самая большая в Солнечной системе?", "options": ["Юпитер", "Сатурн", "Нептун", "Уран"], "correct": 0},
    {"question": "Сколько дней в неделе?", "options": ["6", "7", "8", "5"], "correct": 1},
    {"question": "Кто написал роман «Война и мир»?", "options": ["Достоевский", "Лев Толстой", "Пушкин", "Гоголь"], "correct": 1},
    {"question": "Какая река самая длинная в мире?", "options": ["Нил", "Амазонка", "Волга", "Миссисипи"], "correct": 1},
    {"question": "В каком году была принята Декларация независимости США?", "options": ["1775", "1776", "1777", "1778"], "correct": 1},
    {"question": "Что означает аббревиатура ООН?", "options": ["Объединение Общих Наций", "Организация Объединённых Наций", "Общество Объединённых Народов", "Орган Общих Наций"], "correct": 1},
    {"question": "Как называется процесс, при котором растения преобразуют свет в энергию?", "options": ["Дыхание", "Фотосинтез", "Метаболизм", "Гликолиз"], "correct": 1},
    {"question": "Кто создал теорию эволюции путём естественного отбора?", "options": ["Мендель", "Чарльз Дарвин", "Ламарк", "Уоллес"], "correct": 1},
    {"question": "В каком городе находится Эйфелева башня?", "options": ["Лондон", "Берлин", "Париж", "Рим"], "correct": 2},
    {"question": "Как называется самая маленькая планета в Солнечной системе?", "options": ["Венера", "Марс", "Меркурий", "Плутон"], "correct": 2},
    {"question": "Какое озеро является самым большим по площади в мире?", "options": ["Байкал", "Каспийское море", "Виктория", "Мичиган"], "correct": 1},
    {"question": "В каком году началась Первая мировая война?", "options": ["1913", "1914", "1915", "1916"], "correct": 1},
    {"question": "Кто написал картину «Звёздная ночь»?", "options": ["Пикассо", "Моне", "Винсент Ван Гог", "Да Винчи"], "correct": 2},
    {"question": "Как называется процесс, при котором вода превращается в пар?", "options": ["Конденсация", "Испарение", "Сублимация", "Кристаллизация"], "correct": 1},
    {"question": "В каком городе находится Колизей?", "options": ["Афины", "Рим", "Флоренция", "Неаполь"], "correct": 1},
    {"question": "Кто написал роман «1984»?", "options": ["Олдос Хаксли", "Джордж Оруэлл", "Рэй Брэдбери", "Айзек Азимов"], "correct": 1},
    {"question": "Какая птица может летать назад?", "options": ["Орёл", "Колибри", "Ястреб", "Сокол"], "correct": 1},
    {"question": "Кто открыл пенициллин?", "options": ["Луи Пастер", "Александр Флеминг", "Мария Кюри", "Роберт Кох"], "correct": 1},
    {"question": "Кто открыл законы движения планет?", "options": ["Галилей", "Ньютон", "Иоганн Кеплер", "Коперник"], "correct": 2},
    {"question": "Какое море самое солёное в мире?", "options": ["Чёрное море", "Мёртвое море", "Красное море", "Средиземное море"], "correct": 1},
    {"question": "Кто изобрел телефон?", "options": ["Томас Эдисон", "Александр Белл", "Никола Тесла", "Генри Форд"], "correct": 1},
    {"question": "Сколько континентов на Земле?", "options": ["5", "6", "7", "8"], "correct": 2},
    {"question": "Какой химический элемент обозначается символом Au?", "options": ["Серебро", "Золото", "Алюминий", "Железо"], "correct": 1},
    {"question": "В каком году закончилась Вторая мировая война?", "options": ["1944", "1945", "1946", "1947"], "correct": 1},
    {"question": "Кто написал «Гамлета»?", "options": ["Кристофер Марло", "Уильям Шекспир", "Бен Джонсон", "Джон Мильтон"], "correct": 1},
    {"question": "Какая самая высокая гора в мире?", "options": ["К2", "Эверест", "Канченджанга", "Лхоцзе"], "correct": 1},
    {"question": "Сколько струн у стандартной гитары?", "options": ["4", "5", "6", "7"], "correct": 2},
    {"question": "Какая планета ближайшая к Солнцу?", "options": ["Венера", "Меркурий", "Марс", "Земля"], "correct": 1},
    {"question": "Кто был первым человеком в космосе?", "options": ["Нил Армстронг", "Юрий Гагарин", "Алан Шепард", "Валентина Терешкова"], "correct": 1},
    {"question": "В каком веке жил Леонардо да Винчи?", "options": ["14-й", "15-й", "15-16-й", "16-й"], "correct": 2},
    {"question": "Какой орган человека производит инсулин?", "options": ["Печень", "Поджелудочная железа", "Почки", "Желудок"], "correct": 1},
    {"question": "Сколько зубов у взрослого человека?", "options": ["28", "30", "32", "34"], "correct": 2},
    {"question": "Какая скорость света в вакууме?", "options": ["299,792,458 м/с", "300,000,000 м/с", "299,000,000 м/с", "301,000,000 м/с"], "correct": 0},
    {"question": "Кто написал «Преступление и наказание»?", "options": ["Лев Толстой", "Фёдор Достоевский", "Антон Чехов", "Иван Тургенев"], "correct": 1},
    {"question": "Какая валюта используется в Японии?", "options": ["Вон", "Юань", "Иена", "Доллар"], "correct": 2},
    {"question": "Сколько костей в теле взрослого человека?", "options": ["196", "206", "216", "226"], "correct": 1},
    {"question": "Какая кровь у большинства людей?", "options": ["O+", "A+", "B+", "AB+"], "correct": 1},
    {"question": "Какой самый большой океан на Земле?", "options": ["Атлантический", "Тихий", "Индийский", "Северный Ледовитый"], "correct": 1},
    {"question": "Кто изобрел лампочку?", "options": ["Никола Тесла", "Томас Эдисон", "Александр Белл", "Генри Форд"], "correct": 1},
    {"question": "Какая самая маленькая страна в мире?", "options": ["Монако", "Ватикан", "Лихтенштейн", "Сан-Марино"], "correct": 1},
    {"question": "Сколько игроков в футбольной команде на поле?", "options": ["9", "10", "11", "12"], "correct": 2},
    {"question": "Какой газ составляет большую часть атмосферы Земли?", "options": ["Кислород", "Азот", "Углекислый газ", "Аргон"], "correct": 1},
    {"question": "В каком году была основана Москва?", "options": ["1147", "1156", "1157", "1167"], "correct": 0},
    {"question": "Кто создал социальную сеть Facebook?", "options": ["Билл Гейтс", "Стив Джобс", "Марк Цукерберг", "Ларри Пейдж"], "correct": 2},
    {"question": "Какая самая длинная река в России?", "options": ["Волга", "Лена", "Енисей", "Обь"], "correct": 0},
    {"question": "Сколько планет в Солнечной системе?", "options": ["7", "8", "9", "10"], "correct": 1},
    {"question": "Какой металл самый легкий?", "options": ["Алюминий", "Литий", "Магний", "Титан"], "correct": 1},
    {"question": "В каком году упал Берлинский стена?", "options": ["1987", "1988", "1989", "1990"], "correct": 2},
    {"question": "Кто написал «Анну Каренину»?", "options": ["Лев Толстой", "Фёдор Достоевский", "Антон Чехов", "Иван Тургенев"], "correct": 0},
    {"question": "Какая самая быстрая птица в мире?", "options": ["Орел", "Сапсан", "Стриж", "Альбатрос"], "correct": 1},
    {"question": "Сколько сердец у осьминога?", "options": ["1", "2", "3", "4"], "correct": 2},
    {"question": "Какой элемент имеет символ H?", "options": ["Гелий", "Водород", "Ртуть", "Галлий"], "correct": 1},
    {"question": "В каком году была изобретена World Wide Web?", "options": ["1989", "1990", "1991", "1992"], "correct": 0},
    {"question": "Какая самая высокая гора в Африке?", "options": ["Килиманджаро", "Кения", "Элгон", "Рувензори"], "correct": 0},
    {"question": "Сколько минут в сутках?", "options": ["1440", "1400", "1460", "1480"], "correct": 0},
    {"question": "Какой витамин производится кожей под воздействием солнца?", "options": ["Витамин A", "Витамин C", "Витамин D", "Витамин E"], "correct": 2},
    {"question": "Кто был первым президентом США?", "options": ["Томас Джефферсон", "Джордж Вашингтон", "Джон Адамс", "Бенджамин Франклин"], "correct": 1},
    {"question": "Какая самая большая пустыня в мире?", "options": ["Сахара", "Гоби", "Калахари", "Антарктида"], "correct": 3},
    {"question": "Сколько цветов в радуге?", "options": ["6", "7", "8", "9"], "correct": 1},
    {"question": "Какой самый твердый природный материал?", "options": ["Графит", "Алмаз", "Кварц", "Топаз"], "correct": 1},
    {"question": "В каком году была основана компания Apple?", "options": ["1975", "1976", "1977", "1978"], "correct": 1},
    {"question": "Какая самая большая железа в человеческом теле?", "options": ["Щитовидная", "Печень", "Поджелудочная", "Надпочечники"], "correct": 1},
    {"question": "Сколько чемпионатов мира по футболу выиграла Бразилия?", "options": ["4", "5", "6", "7"], "correct": 1},
    {"question": "Какой самый распространенный элемент во Вселенной?", "options": ["Гелий", "Водород", "Кислород", "Углерод"], "correct": 1},
    {"question": "В каком году была основана ООН?", "options": ["1944", "1945", "1946", "1947"], "correct": 1},
    {"question": "Какая самая глубокая точка в океане?", "options": ["Марианская впадина", "Пуэрто-Риканская впадина", "Японская впадина", "Перуанская впадина"], "correct": 0},
    {"question": "Сколько камер в сердце человека?", "options": ["2", "3", "4", "5"], "correct": 2},
    {"question": "Какой самый большой остров в мире?", "options": ["Мадагаскар", "Гренландия", "Новая Гвинея", "Борнео"], "correct": 1},
    {"question": "В каком году началась Великая Отечественная война?", "options": ["1940", "1941", "1942", "1943"], "correct": 1},
    {"question": "Какая самая быстрая скорость, которую может развить гепард?", "options": ["80 км/ч", "90 км/ч", "100 км/ч", "110 км/ч"], "correct": 3},
    {"question": "Сколько лет длилась Столетняя война?", "options": ["100", "116", "110", "120"], "correct": 1},
    {"question": "Какой самый большой водопад в мире?", "options": ["Ниагарский", "Виктория", "Анхель", "Игуасу"], "correct": 2},
    {"question": "В каком городе находится штаб-квартира ООН?", "options": ["Женева", "Нью-Йорк", "Париж", "Лондон"], "correct": 1},
    {"question": "Какая самая маленькая единица жизни?", "options": ["Атом", "Молекула", "Клетка", "Ткань"], "correct": 2},
    {"question": "Сколько олимпийских колец?", "options": ["4", "5", "6", "7"], "correct": 1},
    {"question": "Какой самый большой мамин в мире?", "options": ["Африканский слон", "Синий кит", "Жираф", "Белый медведь"], "correct": 1},
    {"question": "В каком году человек впервые высадился на Луне?", "options": ["1968", "1969", "1970", "1971"], "correct": 1},
    {"question": "Какая самая длинная кость в человеческом теле?", "options": ["Плечевая", "Большеберцовая", "Бедренная", "Лучевая"], "correct": 2},
    {"question": "Сколько струн у скрипки?", "options": ["3", "4", "5", "6"], "correct": 1},
    {"question": "Какой самый большой внутренний орган человека?", "options": ["Легкие", "Печень", "Мозг", "Сердце"], "correct": 1},
    {"question": "В каком веке была изобретена печать?", "options": ["13-й", "14-й", "15-й", "16-й"], "correct": 2},
    {"question": "Какая самая холодная планета в Солнечной системе?", "options": ["Нептун", "Уран", "Плутон", "Марс"], "correct": 1},
    {"question": "Сколько секунд в часе?", "options": ["3600", "3500", "3700", "3800"], "correct": 0},
    {"question": "Какой самый большой хищник на суше?", "options": ["Лев", "Тигр", "Белый медведь", "Бурый медведь"], "correct": 2},
    {"question": "В каком году была основана Google?", "options": ["1996", "1997", "1998", "1999"], "correct": 2},
    {"question": "Какая самая долгоживущая птица?", "options": ["Орел", "Попугай", "Альбатрос", "Сова"], "correct": 1},
    {"question": "Сколько граней у куба?", "options": ["4", "6", "8", "12"], "correct": 1},
    {"question": "Какой самый быстрый наземный транспорт?", "options": ["Самолет", "Поезд", "Автомобиль", "Мотоцикл"], "correct": 1},
    {"question": "В каком году была изобретена первая печатная машинка?", "options": ["1867", "1868", "1869", "1870"], "correct": 2},
    {"question": "Какая самая большая рыба в мире?", "options": ["Большая белая акула", "Китовая акула", "Тунец", "Меч-рыба"], "correct": 1},
    {"question": "Сколько букв в русском алфавите?", "options": ["32", "33", "34", "35"], "correct": 1},
    {"question": "Какой самый большой вулкан в мире?", "options": ["Везувий", "Этна", "Мауна-Лоа", "Фудзияма"], "correct": 2},
    {"question": "В каком году была принята Декларация прав человека?", "options": ["1946", "1947", "1948", "1949"], "correct": 2},
    {"question": "Какая самая быстрая рыба в мире?", "options": ["Тунец", "Парусник", "Марлин", "Акула"], "correct": 1},
    {"question": "Сколько ног у паука?", "options": ["6", "8", "10", "12"], "correct": 1},
    {"question": "Какой самый большой остров в Средиземном море?", "options": ["Корсика", "Сардиния", "Сицилия", "Крит"], "correct": 2},
    {"question": "В каком году была основана Википедия?", "options": ["2000", "2001", "2002", "2003"], "correct": 1},
    {"question": "Какая самая высокая точка в Европе?", "options": ["Монблан", "Эльбрус", "Маттерхорн", "Монте-Роза"], "correct": 1},
    {"question": "Сколько хромосом у человека?", "options": ["44", "46", "48", "50"], "correct": 1},
    {"question": "Какой самый большой спутник в Солнечной системе?", "options": ["Луна", "Ганимед", "Титан", "Ио"], "correct": 1},
    {"question": "В каком году была основана Microsoft?", "options": ["1974", "1975", "1976", "1977"], "correct": 1},
    {"question": "Какая самая глубокая шахта в мире?", "options": ["Кольская", "Таутона", "Мпоненг", "Киддер"], "correct": 2},
    {"question": "Сколько часовых поясов в России?", "options": ["9", "10", "11", "12"], "correct": 2},
    {"question": "Какой самый большой айсберг был зафиксирован?", "options": ["B-15", "A23A", "C-19", "A68"], "correct": 0},
]


class OnlineBattleManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.waiting_players: Dict[str, Dict] = {}
        self.active_battles: Dict[str, Dict] = {}
        self.player_in_battle: Dict[int, str] = {}

    def add_waiting_player(self, chat_id: int, username: str) -> str:
        with self._lock:
            game_id = str(uuid.uuid4())[:8]
            self.waiting_players[game_id] = {
                'chat_id': chat_id,
                'username': username,
                'timestamp': time.time()
            }
            return game_id

    def find_opponent(self, current_chat_id: int) -> Optional[Dict]:
        with self._lock:
            for game_id, player_data in list(self.waiting_players.items()):
                if player_data['chat_id'] != current_chat_id:
                    opponent = self.waiting_players.pop(game_id)
                    return opponent
            return None

    def create_battle(self, player1: Dict, player2: Dict, mode: str = 'battle') -> str:
        with self._lock:
            battle_id = str(uuid.uuid4())[:8]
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
                'question_timers': {}
            }
            self.player_in_battle[player1['chat_id']] = battle_id
            self.player_in_battle[player2['chat_id']] = battle_id
            return battle_id

    def get_battle(self, chat_id: int) -> Optional[Dict]:
        with self._lock:
            battle_id = self.player_in_battle.get(chat_id)
            if battle_id and battle_id in self.active_battles:
                return self.active_battles[battle_id]
            return None

    def end_battle(self, battle_id: str):
        with self._lock:
            if battle_id in self.active_battles:
                battle = self.active_battles[battle_id]
                for timer in battle.get('question_timers', {}).values():
                    if timer and timer.is_alive():
                        timer.cancel()
                for chat_id in list(battle['players'].keys()):
                    self.player_in_battle.pop(chat_id, None)
                del self.active_battles[battle_id]


class GameManager:
    def __init__(self, bot=None):
        self._lock = threading.RLock()
        self.bot = bot
        self.games: Dict[int, Dict[str, Any]] = {}
        self.messages_to_delete: Dict[int, int] = {}
        self.user_states: Dict[int, str] = {}
        self.user_data: Dict[int, Dict[str, Any]] = {}
        self.questions = BUILTIN_QUESTIONS
        self.online_battle = OnlineBattleManager()
        self.question_timers: Dict[int, threading.Timer] = {}

    def set_bot(self, bot):
        self.bot = bot

    def start_game(self, chat_id: int, num_players: int = 2, mode: str = 'local') -> None:
        with self._lock:
            shuffled_questions = self.questions.copy()
            random.shuffle(shuffled_questions)
            num_questions = 100 if mode == 'marathon' else 10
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
        with self._lock:
            return self.games.get(chat_id)

    def delete_game(self, chat_id: int) -> None:
        with self._lock:
            if chat_id in self.games:
                if chat_id in self.question_timers:
                    self.question_timers[chat_id].cancel()
                    del self.question_timers[chat_id]
                del self.games[chat_id]

    def safe_delete_message(self, chat_id: int, message_id: int) -> None:
        try:
            if self.bot:
                self.bot.delete_message(chat_id, message_id)
        except telebot.apihelper.ApiTelegramException as e:
            if 'message to delete not found' not in str(e):
                logger.warning(f"Failed to delete message: {e}")

    def cleanup_previous_message(self, chat_id: int) -> None:
        with self._lock:
            if chat_id in self.messages_to_delete:
                msg_id = self.messages_to_delete.pop(chat_id)
                self.safe_delete_message(chat_id, msg_id)


def format_score(score: Dict[str, int]) -> str:
    return ', '.join(f'{player}: {points}' for player, points in score.items())
