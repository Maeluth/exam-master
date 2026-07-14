import os
import json
import time
import uuid
import logging
import re
import threading
from datetime import datetime
from typing import Dict, Any, Optional

from config import (
    STATS_FILE, REVIEWS_FILE,
    AD_SCALE_MAX, AD_SCALE_COMMAND_INCREMENT, AD_SCALE_PASSIVE_INCREMENT,
    AD_PASSIVE_INTERVAL, AD_PASSIVE_TIMEOUT, AD_COUNTDOWN_SECONDS_ACTIVE,
    AD_IMAGE_URL
)

logger = logging.getLogger(__name__)


def is_valid_nickname(nickname: str) -> bool:
    if not nickname or len(nickname) < 3 or len(nickname) > 20:
        return False
    pattern = r'^[a-zA-Zа-яА-ЯёЁ0-9_]+$'
    return bool(re.match(pattern, nickname))


class PlayerStatsManager:
    def __init__(self):
        self._lock = threading.RLock()
        self.stats = self._load_stats()

    def _load_stats(self) -> Dict:
        try:
            if os.path.exists(STATS_FILE):
                with open(STATS_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Error loading stats: {e}")
        return {}

    def _save_stats(self):
        try:
            with open(STATS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.stats, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Error saving stats: {e}")

    def get_player_stats(self, user_id: int, username: str) -> Dict:
        with self._lock:
            user_id_str = str(user_id)
            if user_id_str not in self.stats:
                self.stats[user_id_str] = {
                    'username': username,
                    'custom_nickname': None,
                    'online_wins': 0,
                    'online_battles': 0,
                    'marathons_completed': 0,
                    'best_marathon_score': 0,
                    'last_updated': datetime.now().isoformat()
                }
                self._save_stats()
            else:
                if self.stats[user_id_str]['username'] != username:
                    self.stats[user_id_str]['username'] = username
                    self._save_stats()
                if 'custom_nickname' not in self.stats[user_id_str]:
                    self.stats[user_id_str]['custom_nickname'] = None
                    self._save_stats()
            return self.stats[user_id_str]

    def get_display_name(self, user_id: int, username: str) -> str:
        stats = self.get_player_stats(user_id, username)
        return stats.get('custom_nickname') or username

    def set_custom_nickname(self, user_id: int, username: str, nickname: str) -> bool:
        with self._lock:
            stats = self.get_player_stats(user_id, username)
            stats['custom_nickname'] = nickname
            stats['last_updated'] = datetime.now().isoformat()
            self._save_stats()
            return True

    def remove_custom_nickname(self, user_id: int, username: str) -> bool:
        with self._lock:
            stats = self.get_player_stats(user_id, username)
            stats['custom_nickname'] = None
            stats['last_updated'] = datetime.now().isoformat()
            self._save_stats()
            return True

    def add_online_battle_result(self, user_id: int, username: str, won: bool):
        with self._lock:
            stats = self.get_player_stats(user_id, username)
            stats['online_battles'] += 1
            if won:
                stats['online_wins'] += 1
            stats['last_updated'] = datetime.now().isoformat()
            self._save_stats()

    def add_marathon_result(self, user_id: int, username: str, score: int, total: int):
        with self._lock:
            stats = self.get_player_stats(user_id, username)
            if score == total:
                stats['marathons_completed'] += 1
            else:
                if score > stats['best_marathon_score']:
                    stats['best_marathon_score'] = score
            stats['last_updated'] = datetime.now().isoformat()
            self._save_stats()

    def get_online_battles_leaderboard(self, limit: int = 10) -> list:
        with self._lock:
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
            players.sort(key=lambda x: (x['wins'], x['win_rate']), reverse=True)
            return players[:limit]

    def get_marathon_leaderboard(self, limit: int = 10) -> list:
        with self._lock:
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
            players.sort(key=lambda x: (x['completed'], x['best_score']), reverse=True)
            return players[:limit]


class ReviewsManager:
    def __init__(self):
        self.reviews = self._load_reviews()

    def _load_reviews(self) -> Dict:
        try:
            if os.path.exists(REVIEWS_FILE):
                with open(REVIEWS_FILE, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except Exception as e:
            logger.error(f"Error loading reviews: {e}")
        return {}

    def _save_reviews(self):
        try:
            with open(REVIEWS_FILE, 'w', encoding='utf-8') as f:
                json.dump(self.reviews, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"Error saving reviews: {e}")

    def add_review(self, user_id: int, username: str, rating: int, text: str, display_name: str) -> bool:
        user_id_str = str(user_id)
        if user_id_str in self.reviews:
            return False
        review_id = str(uuid.uuid4())[:8]
        self.reviews[user_id_str] = {
            'review_id': review_id,
            'user_id': user_id,
            'username': username,
            'display_name': display_name,
            'rating': rating,
            'text': text,
            'date': datetime.now().isoformat(),
            'approved': True
        }
        self._save_reviews()
        return True

    def update_review(self, user_id: int, username: str, rating: int, text: str, display_name: str) -> bool:
        user_id_str = str(user_id)
        if user_id_str not in self.reviews:
            return False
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
        return self.reviews.get(str(user_id))

    def get_all_reviews(self, approved_only: bool = True) -> list:
        reviews_list = []
        for review in self.reviews.values():
            if not approved_only or review.get('approved', True):
                reviews_list.append(review)
        reviews_list.sort(key=lambda x: x['date'], reverse=True)
        return reviews_list

    def delete_review(self, user_id: int) -> bool:
        user_id_str = str(user_id)
        if user_id_str in self.reviews:
            del self.reviews[user_id_str]
            self._save_reviews()
            return True
        return False

    def get_stats(self) -> Dict:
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


class AdManager:
    def __init__(self, connection_manager=None):
        self._lock = threading.RLock()
        self.conn = connection_manager
        self.user_ad_scales: Dict[int, int] = {}
        self.user_last_activity: Dict[int, float] = {}
        self.user_in_game: Dict[int, bool] = {}
        self.passive_timers: Dict[int, threading.Timer] = {}
        self.ad_messages: Dict[int, int] = {}

    def set_connection_manager(self, conn):
        self.conn = conn

    def is_first_command(self, chat_id: int) -> bool:
        with self._lock:
            return chat_id not in self.user_ad_scales or self.user_ad_scales[chat_id] == 0

    def update_activity(self, chat_id: int):
        with self._lock:
            self.user_last_activity[chat_id] = time.time()
            if chat_id in self.passive_timers:
                self.passive_timers[chat_id].cancel()
                del self.passive_timers[chat_id]
            timer = threading.Timer(AD_PASSIVE_TIMEOUT, self._start_passive_mode, args=[chat_id])
            timer.start()
            self.passive_timers[chat_id] = timer

    def _start_passive_mode(self, chat_id: int):
        with self._lock:
            if chat_id not in self.user_in_game or not self.user_in_game[chat_id]:
                self._start_passive_ad_accumulation(chat_id)

    def _start_passive_ad_accumulation(self, chat_id: int):
        def passive_increment():
            with self._lock:
                if chat_id in self.user_ad_scales:
                    self.user_ad_scales[chat_id] = min(AD_SCALE_MAX,
                                                       self.user_ad_scales.get(chat_id, 0) + AD_SCALE_PASSIVE_INCREMENT)
                    if self.user_ad_scales[chat_id] >= AD_SCALE_MAX:
                        self._show_passive_ad(chat_id)
                    else:
                        timer = threading.Timer(AD_PASSIVE_INTERVAL, passive_increment)
                        timer.start()
                        self.passive_timers[chat_id] = timer

        with self._lock:
            timer = threading.Timer(AD_PASSIVE_INTERVAL, passive_increment)
            timer.start()
            self.passive_timers[chat_id] = timer

    def _show_passive_ad(self, chat_id: int):
        try:
            ad_text = (
                "PASSIVE AD\n\n"
                "ExamMaster - your learning assistant!\n"
                "Subscribe: https://t.me/ExamMasterNews\n\n"
                "Your ad could be here!\n"
                "Contact us for placement\n\n"
                "Start a game to remove this message"
            )
            if chat_id in self.ad_messages:
                try:
                    if self.conn and self.conn.bot:
                        self.conn.bot.delete_message(chat_id, self.ad_messages[chat_id])
                except Exception:
                    pass
            ad_message = self.conn.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
            if ad_message:
                self.ad_messages[chat_id] = ad_message.message_id
                self.user_ad_scales[chat_id] = 0
        except Exception as e:
            logger.error(f"Error sending passive ad: {e}")

    def set_in_game(self, chat_id: int, in_game: bool):
        with self._lock:
            self.user_in_game[chat_id] = in_game
            if in_game:
                if chat_id in self.ad_messages:
                    try:
                        if self.conn and self.conn.bot:
                            self.conn.bot.delete_message(chat_id, self.ad_messages[chat_id])
                        del self.ad_messages[chat_id]
                    except Exception:
                        pass
                if chat_id in self.passive_timers:
                    self.passive_timers[chat_id].cancel()
                    del self.passive_timers[chat_id]
            else:
                if self.user_ad_scales.get(chat_id, 0) >= AD_SCALE_MAX:
                    self._show_active_ad(chat_id)

    def add_command_usage(self, chat_id: int):
        with self._lock:
            if chat_id not in self.user_ad_scales:
                self.user_ad_scales[chat_id] = 0
            self.user_ad_scales[chat_id] = min(AD_SCALE_MAX,
                                               self.user_ad_scales[chat_id] + AD_SCALE_COMMAND_INCREMENT)
        self.update_activity(chat_id)

    def should_show_ad(self, chat_id: int) -> bool:
        with self._lock:
            return (self.user_ad_scales.get(chat_id, 0) >= AD_SCALE_MAX and
                    not self.user_in_game.get(chat_id, False))

    def _show_active_ad(self, chat_id: int):
        try:
            ad_text = (
                "ACTIVE AD\n\n"
                "Great game! Keep improving!\n"
                "ExamMaster - the best way to learn\n"
                "News: https://t.me/ExamMasterNews\n\n"
                "Your ad could be here!\n"
                f"Ad disappears in {AD_COUNTDOWN_SECONDS_ACTIVE} seconds..."
            )
            ad_message = self.conn.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
            if not ad_message:
                return
            self.user_ad_scales[chat_id] = 0
            for i in range(AD_COUNTDOWN_SECONDS_ACTIVE, 0, -1):
                time.sleep(1)
                try:
                    new_caption = ad_text.replace(
                        f"Ad disappears in {AD_COUNTDOWN_SECONDS_ACTIVE} seconds...",
                        f"Remaining: {i} seconds..."
                    )
                    if self.conn and self.conn.bot:
                        self.conn.bot.edit_message_caption(
                            chat_id=chat_id,
                            message_id=ad_message.message_id,
                            caption=new_caption
                        )
                except Exception:
                    pass
            try:
                if self.conn and self.conn.bot:
                    self.conn.bot.delete_message(chat_id, ad_message.message_id)
            except Exception:
                pass
        except Exception as e:
            logger.error(f"Active ad error: {e}")

    def show_ad_if_needed(self, chat_id: int):
        if self.should_show_ad(chat_id):
            self._show_active_ad(chat_id)

    def get_ad_scale_status(self, chat_id: int) -> str:
        with self._lock:
            scale = self.user_ad_scales.get(chat_id, 0)
            filled_blocks = scale // 10
            empty_blocks = 10 - filled_blocks
            bar = "█" * filled_blocks + "░" * empty_blocks
            return f"Ad scale: {bar} {scale}%"
