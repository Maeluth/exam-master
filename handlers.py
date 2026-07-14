import random
import time
import logging
import threading
from io import BytesIO

import telebot
from telebot import types

from config import (
    QUESTION_TIMEOUT, AD_COUNTDOWN_SECONDS_ACTIVE, AD_IMAGE_URL,
    AD_SCALE_COMMAND_INCREMENT, SUPPORTED_EXTENSIONS, MAX_FILE_SIZE,
    AD_SCALE_PASSIVE_INCREMENT, AD_PASSIVE_INTERVAL
)
from crypto import stream_encrypt, stream_decrypt
from data import is_valid_nickname
from games import format_score

logger = logging.getLogger(__name__)

_bot = None
_conn = None
_game = None
_ad = None
_stats = None
_reviews = None


def init(bot, conn, game, ad, stats, reviews):
    global _bot, _conn, _game, _ad, _stats, _reviews
    _bot = bot
    _conn = conn
    _game = game
    _ad = ad
    _stats = stats
    _reviews = reviews


def _track_msg(chat_id, msg):
    """Track message for later cleanup, null-safe."""
    if msg is not None:
        _game.messages_to_delete[chat_id] = msg.message_id


def show_start_ad(chat_id: int):
    try:
        ad_messages = [
            "WELCOME TO EXAMMASTER!",
            "Subscribe to ExamMasterNews!",
            "https://t.me/ExamMasterNews",
            "Your ad could be here!",
            "Contact us for placement",
            f"Remaining: {AD_COUNTDOWN_SECONDS_ACTIVE} seconds..."
        ]
        ad_text = "\n\n".join(ad_messages)
        ad_message = _conn.safe_send_photo(chat_id, AD_IMAGE_URL, caption=ad_text)
        if not ad_message:
            return
        for i in range(AD_COUNTDOWN_SECONDS_ACTIVE, 0, -1):
            time.sleep(1)
            try:
                new_caption = ad_text.replace(
                    f"Remaining: {AD_COUNTDOWN_SECONDS_ACTIVE} seconds...",
                    f"Remaining: {i} seconds..."
                )
                if _bot:
                    _bot.edit_message_caption(
                        chat_id=chat_id,
                        message_id=ad_message.message_id,
                        caption=new_caption
                    )
            except Exception:
                pass
        try:
            if _bot:
                _bot.delete_message(chat_id, ad_message.message_id)
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Error showing start ad: {e}")


def send_next_question(chat_id: int):
    try:
        game = _game.get_game(chat_id)
        if not game:
            return
        if game['current_question_index'] < len(game['questions']):
            question_data = game['questions'][game['current_question_index']]
            question_text = question_data['question']
            options = question_data['options']

            _game.cleanup_previous_message(chat_id)

            if chat_id in _game.question_timers:
                _game.question_timers[chat_id].cancel()

            markup = types.InlineKeyboardMarkup(row_width=2)
            buttons = [
                types.InlineKeyboardButton(
                    option,
                    callback_data=f"answer_{game['current_question_index']}_{i}"
                )
                for i, option in enumerate(options)
            ]
            markup.add(*buttons)

            mode_text = "Marathon" if game.get('mode') == 'marathon' else "Local Battle"
            current_player_text = ""
            if game.get('mode') != 'marathon':
                current_player_text = f"Player {list(game['score'].keys())[game['current_player'] - 1]}, your question:\n\n"

            message_text = (
                f"Question {game['current_question_index'] + 1}/{len(game['questions'])}\n"
                f"{current_player_text}"
                f"{question_text}\n\n"
                f"Time: {QUESTION_TIMEOUT} sec\n"
                f"Use /answer <number>\n"
                f"Example: /answer 1"
            )

            msg = _conn.safe_send_message(chat_id, message_text, reply_markup=markup)
            _track_msg(chat_id, msg)

            game['answered_correctly'] = False
            game['question_start_time'] = time.time()

            timer = threading.Timer(QUESTION_TIMEOUT, question_timeout_handler, args=[chat_id])
            timer.start()
            _game.question_timers[chat_id] = timer
        else:
            end_game(chat_id)
    except Exception as e:
        logger.error(f"Error sending local question: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error sending question. Try restarting the game.")


def send_online_question(battle_id: str, question_index: int):
    try:
        battle = _game.online_battle.active_battles.get(battle_id)
        if not battle or question_index >= len(battle['questions']):
            return

        question_data = battle['questions'][question_index]
        question_text = question_data['question']
        options = question_data['options']

        for player_data in battle['players'].values():
            player_data['answered'] = False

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
                    f"Question {question_index + 1}/{len(battle['questions'])}\n\n"
                    f"{question_text}\n\n"
                    f"Time: {QUESTION_TIMEOUT} sec\n"
                    f"Use /answer <number>\n"
                    f"Example: /answer 1"
                )

                _conn.safe_send_message(chat_id, message_text, reply_markup=markup)

                timer = threading.Timer(
                    QUESTION_TIMEOUT,
                    question_timeout_handler,
                    args=[chat_id, True, battle_id]
                )
                timer.start()
                battle['question_timers'][chat_id] = timer

            except Exception as e:
                logger.error(f"Error sending question to player {chat_id}: {e}")
                _conn.safe_send_message(chat_id, "Error sending question. Try restarting the battle.")

    except Exception as e:
        logger.error(f"Critical error in send_online_question: {e}", exc_info=True)


def question_timeout_handler(chat_id: int, is_online: bool = False, battle_id: str = None):
    try:
        if is_online and battle_id:
            battle = _game.online_battle.active_battles.get(battle_id)
            if not battle:
                return
            if not battle['players'][chat_id]['answered']:
                battle['players'][chat_id]['answered'] = True
                _conn.safe_send_message(chat_id, "Time is up! Wrong answer counted.")
                all_answered = all(p['answered'] for p in battle['players'].values())
                if all_answered:
                    result_text = "Round results:\n\n"
                    for player_id, player_data in battle['players'].items():
                        result_text += f"Player {player_data['username']}: {player_data['score']} points\n"
                    for player_id in battle['players'].keys():
                        _conn.safe_send_message(player_id, result_text)
                    battle['current_question'] += 1
                    if battle['current_question'] < len(battle['questions']):
                        threading.Timer(3.0, send_online_question, args=[battle_id, battle['current_question']]).start()
                    else:
                        threading.Timer(3.0, end_online_battle, args=[battle_id]).start()
        else:
            game = _game.get_game(chat_id)
            if not game or game['answered_correctly']:
                return
            current_player = game['current_player']
            player_key = list(game['score'].keys())[current_player - 1]
            _game.cleanup_previous_message(chat_id)
            response_text = f"Time is up, {player_key}!\n\nMoving to next player."
            msg = _conn.safe_send_message(chat_id, response_text)
            _track_msg(chat_id, msg)
            game['current_player'] = (current_player % game['num_players']) + 1
            if game['current_player'] == 1:
                game['current_question_index'] += 1
            threading.Timer(2.0, send_next_question, args=[chat_id]).start()
    except Exception as e:
        logger.error(f"Error in timeout handler: {e}", exc_info=True)


def end_online_battle(battle_id: str):
    try:
        battle = _game.online_battle.active_battles.get(battle_id)
        if not battle:
            return

        players = list(battle['players'].items())
        if len(players) != 2:
            return

        player1_id, player1_data = players[0]
        player2_id, player2_data = players[1]

        _ad.set_in_game(player1_id, False)
        _ad.set_in_game(player2_id, False)

        if player1_data['score'] > player2_data['score']:
            winner_id, winner_data = player1_id, player1_data
            loser_id, loser_data = player2_id, player2_data
        elif player2_data['score'] > player1_data['score']:
            winner_id, winner_data = player2_id, player2_data
            loser_id, loser_data = player1_id, player1_data
        else:
            winner_id = winner_data = loser_id = loser_data = None

        try:
            if winner_data is None:
                _stats.add_online_battle_result(player1_id, player1_data['username'], False)
                _stats.add_online_battle_result(player2_id, player2_data['username'], False)
            else:
                _stats.add_online_battle_result(winner_id, winner_data['username'], True)
                _stats.add_online_battle_result(loser_id, loser_data['username'], False)
        except Exception as e:
            logger.error(f"Error saving battle stats: {e}")

        for player_id, player_data in battle['players'].items():
            try:
                if winner_data is None:
                    final_text = (
                        "Online battle ended - DRAW!\n\n"
                        f"Final score:\n"
                        f"{player1_data['username']}: {player1_data['score']}\n"
                        f"{player2_data['username']}: {player2_data['score']}\n\n"
                        "Great game!\n\n"
                        "Use /my_stats to view your statistics\n\n"
                        f"{_ad.get_ad_scale_status(player_id)}"
                    )
                elif player_id == winner_id:
                    final_text = (
                        "VICTORY IN ONLINE BATTLE!\n\n"
                        f"Final score:\n"
                        f"You: {winner_data['score']} points\n"
                        f"{loser_data['username']}: {loser_data['score']} points\n\n"
                        "Congratulations!\n\n"
                        "Use /my_stats to view your statistics\n\n"
                        f"{_ad.get_ad_scale_status(player_id)}"
                    )
                else:
                    final_text = (
                        "Defeat in online battle\n\n"
                        f"Final score:\n"
                        f"{winner_data['username']}: {winner_data['score']} points\n"
                        f"You: {loser_data['score']} points\n\n"
                        "Better luck next time!\n\n"
                        "Use /my_stats to view your statistics\n\n"
                        f"{_ad.get_ad_scale_status(player_id)}"
                    )
                _conn.safe_send_message(player_id, final_text)
            except Exception as e:
                logger.error(f"Error sending final results to player {player_id}: {e}")

        _game.online_battle.end_battle(battle_id)
    except Exception as e:
        logger.error(f"Critical error ending battle {battle_id}: {e}", exc_info=True)


def end_game(chat_id: int, user_id: int = None, username: str = None):
    game = _game.get_game(chat_id)
    if not game:
        _conn.safe_send_message(chat_id, "Game not started.")
        return

    _game.cleanup_previous_message(chat_id)
    _ad.set_in_game(chat_id, False)

    mode_text = "Intellectual Marathon" if game.get('mode') == 'marathon' else "Local Battle"

    max_score = max(game['score'].values())
    winners = [player for player, score in game['score'].items() if score == max_score]
    if len(winners) == 1:
        winner_text = f"Winner: {winners[0]}!"
    else:
        winner_text = f"Draw between: {', '.join(winners)}!"

    completed_questions = game['current_question_index']
    total_questions = len(game['questions'])

    additional_text = ""
    if game.get('mode') == 'marathon' and user_id is not None:
        try:
            display_name = username or f"User_{user_id}"
            player_score = game['score'].get('Игрок 1', 0)
            _stats.add_marathon_result(user_id, display_name, player_score, total_questions)
            additional_text = "\n\nMarathon stats saved!\nUse /my_stats to view"
        except Exception as e:
            logger.error(f"Error saving marathon stats: {e}")

    final_text = (
        f"{mode_text} completed!\n\n"
        f"Final results:\n{format_score(game['score'])}\n\n"
        f"Questions completed: {completed_questions}/{total_questions}\n\n"
        f"{winner_text}\n\n"
        f"Thanks for playing!{additional_text}\n\n"
        f"{_ad.get_ad_scale_status(chat_id)}"
    )

    msg = _conn.safe_send_message(chat_id, final_text)
    _track_msg(chat_id, msg)
    _game.delete_game(chat_id)


def handle_local_answer_impl(chat_id: int, selected_option: int):
    try:
        game = _game.get_game(chat_id)
        if not game:
            _conn.safe_send_message(chat_id, "Game not found or finished")
            return
        if game['answered_correctly']:
            _conn.safe_send_message(chat_id, "This question has already been answered correctly!")
            return

        if chat_id in _game.question_timers:
            _game.question_timers[chat_id].cancel()
            del _game.question_timers[chat_id]

        question_index = game['current_question_index']
        current_player = game['current_player']
        question_data = game['questions'][question_index]
        correct_answer_index = question_data['correct']

        _game.cleanup_previous_message(chat_id)

        if selected_option == correct_answer_index:
            if game.get('mode') == 'marathon':
                game['score']['Игрок 1'] += 1
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
                game['score'][player_key] += 1
            game['answered_correctly'] = True
            response_text = (
                f"Correct! {player_key} gets 1 point.\n\n"
                f"Current score: {format_score(game['score'])}"
            )
            msg = _conn.safe_send_message(chat_id, response_text)
            _track_msg(chat_id, msg)
            if game.get('mode') != 'marathon':
                game['current_player'] = (current_player % game['num_players']) + 1
            game['current_question_index'] += 1
            threading.Timer(2.0, send_next_question, args=[chat_id]).start()
        else:
            if game.get('mode') == 'marathon':
                player_key = "Игрок 1"
            else:
                player_key = list(game['score'].keys())[current_player - 1]
            correct_option = question_data['options'][correct_answer_index]
            response_text = (
                f"Wrong, {player_key}.\n\n"
                f"Correct answer: {correct_option}\n\n"
            )
            if game.get('mode') == 'marathon':
                response_text += "Marathon continues!"
                game['current_question_index'] += 1
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            else:
                response_text += "Moving to next player."
                game['current_player'] = (current_player % game['num_players']) + 1
                if game['current_player'] == 1:
                    game['current_question_index'] += 1
                threading.Timer(2.0, send_next_question, args=[chat_id]).start()
            msg = _conn.safe_send_message(chat_id, response_text)
            _track_msg(chat_id, msg)
    except Exception as e:
        logger.error(f"Error handling local answer: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error processing answer")


def handle_online_answer_impl(chat_id: int, selected_option: int):
    try:
        battle = _game.online_battle.get_battle(chat_id)
        if not battle:
            _conn.safe_send_message(chat_id, "Battle not found or finished")
            return
        if battle['players'][chat_id]['answered']:
            _conn.safe_send_message(chat_id, "You have already answered this question!")
            return

        if chat_id in battle.get('question_timers', {}):
            timer = battle['question_timers'][chat_id]
            if timer and timer.is_alive():
                timer.cancel()

        question_index = battle['current_question']
        question_data = battle['questions'][question_index]
        correct_answer_index = question_data['correct']

        battle['players'][chat_id]['answered'] = True

        if selected_option == correct_answer_index:
            battle['players'][chat_id]['score'] += 1
            _conn.safe_send_message(chat_id, "Correct answer! +1 point")
        else:
            correct_option = question_data['options'][correct_answer_index]
            _conn.safe_send_message(chat_id, f"Wrong. Correct answer: {correct_option}")

        all_answered = all(p['answered'] for p in battle['players'].values())
        if all_answered:
            for timer in battle.get('question_timers', {}).values():
                if timer and timer.is_alive():
                    timer.cancel()

            result_text = "Round results:\n\n"
            for player_id, player_data in battle['players'].items():
                result_text += f"Player {player_data['username']}: {player_data['score']} points\n"
            battle_id = _game.online_battle.player_in_battle.get(chat_id)
            battle_id = _game.online_battle.player_in_battle[chat_id]
            for player_id in battle['players'].keys():
                _conn.safe_send_message(player_id, result_text)

            battle['current_question'] += 1
            if battle['current_question'] < len(battle['questions']):
                threading.Timer(3.0, send_online_question, args=[battle_id, battle['current_question']]).start()
            else:
                threading.Timer(3.0, end_online_battle, args=[battle_id]).start()
    except Exception as e:
        logger.error(f"Error handling online answer: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error processing answer")


# --- Bot Handlers ---

def _is_nickname_unique(nickname: str, current_user_id: int) -> bool:
    for user_id, user_stats in _stats.stats.items():
        if user_stats.get('custom_nickname') == nickname and int(user_id) != current_user_id:
            return False
    return True


def handler_start(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)
    if _ad.is_first_command(chat_id):
        show_start_ad(chat_id)

    menu_text = (
        "Welcome to ExamMaster!\n\n"
        "INTELLECTUAL GAMES:\n"
        "/local_battle [players] - local quiz (1-10 players)\n"
        "/online_battle - find online opponent\n"
        "/marathon - intellectual marathon (100 questions)\n"
        "/answer <number> - answer a question (e.g. /answer 1)\n"
        "/score - view current score\n"
        "/end_game - end the game\n\n"
        "RATINGS AND STATISTICS:\n"
        "/rating - overall rating\n"
        "/my_stats - my statistics\n"
        "/top_battles - top online battles\n"
        "/top_marathons - top marathons\n\n"
        "PLAYER PROFILE:\n"
        "/profile - my profile\n"
        "/set_nickname <name> - set nickname\n"
        "/remove_nickname - remove nickname\n\n"
        "REVIEWS:\n"
        "/leave_review - leave a review\n"
        "/reviews - view reviews\n"
        "/review_stats - review statistics\n"
        "/my_review - my review\n"
        "/delete_review - delete my review\n\n"
        "FILE ENCRYPTION:\n"
        "/encrypt - encrypt a file\n"
        "/decrypt - decrypt a file\n"
        "/formats - show supported formats\n\n"
        f"Questions in database: {len(_game.questions)}\n"
        f"Time per answer: {QUESTION_TIMEOUT} seconds\n\n"
        f"{_ad.get_ad_scale_status(chat_id)}\n\n"
        "/help - show this help"
    )
    _conn.safe_send_message(chat_id, menu_text)


def handler_help(message):
    _ad.add_command_usage(message.chat.id)
    handler_start(message)


def handler_formats(message):
    extensions_list = "\n".join(
        f"- {category.capitalize()}: {', '.join(formats)}"
        for category, formats in SUPPORTED_EXTENSIONS.items()
    )
    formats_text = (
        "Supported file formats:\n\n"
        f"{extensions_list}\n\n"
        "Limitations:\n"
        "- Max size: 1 GB\n"
        "- Password must be at least 8 characters"
    )
    _conn.safe_send_message(message.chat.id, formats_text)


def handler_encrypt(message):
    chat_id = message.chat.id
    _game.user_states[chat_id] = 'waiting_encrypt_file'
    _game.user_data[chat_id] = {}
    _conn.safe_send_message(
        chat_id,
        "File Encryption\n\n"
        "Send a file to encrypt (up to 1 GB)\n"
        "Use /formats to see supported formats",
        parse_mode="Markdown"
    )


def handler_decrypt(message):
    chat_id = message.chat.id
    _game.user_states[chat_id] = 'waiting_decrypt_file'
    _game.user_data[chat_id] = {}
    _conn.safe_send_message(
        chat_id,
        "File Decryption\n\n"
        "Send an encrypted file (.crypt)",
        parse_mode="Markdown"
    )


def handler_file(message):
    chat_id = message.chat.id
    user_state = _game.user_states.get(chat_id)

    if user_state not in ['waiting_encrypt_file', 'waiting_decrypt_file']:
        _conn.safe_send_message(chat_id, "Use /encrypt or /decrypt before sending a file")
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
            _conn.safe_send_message(chat_id, "Unsupported file type")
            return

        if user_state == 'waiting_decrypt_file':
            if file_ext != 'crypt':
                _conn.safe_send_message(chat_id, "For decryption, send a .crypt file")
                return
        else:
            supported = any(file_ext in exts for exts in SUPPORTED_EXTENSIONS.values())
            if not supported:
                _conn.safe_send_message(chat_id, f"Format .{file_ext} not supported. Use /formats")
                return

        if file.file_size > MAX_FILE_SIZE:
            _conn.safe_send_message(chat_id, "File too large! Max 1 GB")
            return

        status_msg = _conn.safe_send_message(chat_id, "Downloading file...")
        file_info = _bot.get_file(file.file_id)
        downloaded_file = _bot.download_file(file_info.file_path)
        file_stream = BytesIO(downloaded_file)

        if status_msg:
            _bot.delete_message(chat_id, status_msg.message_id)

        _game.user_data[chat_id] = {
            'file_stream': file_stream,
            'file_name': file_name,
            'file_ext': file_ext,
            'action': 'encrypt' if user_state == 'waiting_encrypt_file' else 'decrypt'
        }
        _game.user_states[chat_id] = 'waiting_password'
        _conn.safe_send_message(chat_id, "Enter password (min 8 characters):")

    except Exception as e:
        logger.error(f"File error: {str(e)}", exc_info=True)
        _conn.safe_send_message(chat_id, "File upload error")


def handler_password(message):
    chat_id = message.chat.id
    password = message.text

    if len(password) < 8:
        _conn.safe_send_message(chat_id, "Password must be at least 8 characters")
        return

    try:
        user_data = _game.user_data.get(chat_id, {})
        action = user_data.get('action')
        file_stream = user_data.get('file_stream')
        original_name = user_data.get('file_name', 'file')
        file_ext = user_data.get('file_ext', 'bin')

        if not file_stream:
            _conn.safe_send_message(chat_id, "File not found. Start over with /encrypt or /decrypt")
            return

        status_msg = _conn.safe_send_message(chat_id, "Processing file...")

        if action == 'encrypt':
            encrypted = stream_encrypt(file_stream, password, file_ext)
            encrypted.name = f"{original_name}.crypt"
            if status_msg:
                _bot.delete_message(chat_id, status_msg.message_id)
            _bot.send_document(chat_id, encrypted, caption="File encrypted successfully!")
        else:
            try:
                decrypted, final_ext = stream_decrypt(file_stream, password)
                decrypted_name = f"{original_name.rsplit('.', 1)[0]}_decrypted.{final_ext}"
                decrypted.name = decrypted_name
                if status_msg:
                    _bot.delete_message(chat_id, status_msg.message_id)
                _bot.send_document(chat_id, decrypted, caption=f"File decrypted as: {final_ext.upper()}")
            except ValueError as e:
                if status_msg:
                    _bot.delete_message(chat_id, status_msg.message_id)
                error_msg = str(e)
                if "Wrong password" in error_msg:
                    _conn.safe_send_message(chat_id, "Wrong password!")
                else:
                    _conn.safe_send_message(chat_id, f"Decryption error: {error_msg}")
            except Exception as decrypt_error:
                if status_msg:
                    _bot.delete_message(chat_id, status_msg.message_id)
                logger.error(f"Decryption error: {decrypt_error}", exc_info=True)
                _conn.safe_send_message(chat_id, "Critical decryption error.")

        if chat_id in _game.user_states:
            del _game.user_states[chat_id]
        if chat_id in _game.user_data:
            del _game.user_data[chat_id]

    except Exception as e:
        logger.error(f"Crypto error: {str(e)}", exc_info=True)
        _conn.safe_send_message(chat_id, "Critical file processing error")


def handler_local_battle(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)

    try:
        parts = message.text.split()
        num_players = int(parts[1]) if len(parts) > 1 else 2
        if num_players < 1 or num_players > 10:
            _conn.safe_send_message(chat_id, "Number of players must be 1-10!")
            return

        _ad.set_in_game(chat_id, True)
        _game.start_game(chat_id, num_players, 'local')

        success_msg = (
            f"Local battle started with {num_players} player(s)!\n\n"
            f"Questions: 10\n"
            f"Time per answer: {QUESTION_TIMEOUT} sec\n\n"
            "Good luck!"
        )
        _conn.safe_send_message(chat_id, success_msg)
        send_next_question(chat_id)

    except ValueError:
        _conn.safe_send_message(chat_id, "Invalid format. Use: /local_battle <number>")
    except Exception as e:
        logger.error(f"Error starting game: {e}")
        _conn.safe_send_message(chat_id, "Error starting game.")


def handler_marathon(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)

    try:
        _ad.set_in_game(chat_id, True)
        _game.start_game(chat_id, 1, 'marathon')

        success_msg = (
            "Intellectual marathon started!\n\n"
            f"Questions: 100\n"
            f"Time per answer: {QUESTION_TIMEOUT} sec\n\n"
            "Good luck in the marathon!"
        )
        _conn.safe_send_message(chat_id, success_msg)
        send_next_question(chat_id)

    except Exception as e:
        logger.error(f"Error starting marathon: {e}")
        _conn.safe_send_message(chat_id, "Error starting marathon.")


def handler_online_battle(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"Player_{user_id}"
    display_name = _stats.get_display_name(user_id, username)

    _ad.add_command_usage(chat_id)

    try:
        if chat_id in _game.online_battle.player_in_battle:
            _conn.safe_send_message(chat_id, "You are already in an online battle!")
            return

        opponent = _game.online_battle.find_opponent(chat_id)

        if opponent:
            battle_id = _game.online_battle.create_battle(
                {'chat_id': chat_id, 'username': display_name},
                opponent,
                'battle'
            )
            battle = _game.online_battle.active_battles[battle_id]
            questions = random.sample(_game.questions, 5)
            battle['questions'] = questions

            for player_chat_id in battle['players'].keys():
                _ad.set_in_game(player_chat_id, True)
                player_name = battle['players'][player_chat_id]['username']
                opponent_name = [p['username'] for p_id, p in battle['players'].items() if p_id != player_chat_id][0]

                message_text = (
                    "Online battle started!\n\n"
                    f"You: {player_name}\n"
                    f"Opponent: {opponent_name}\n\n"
                    f"Answer faster than your opponent!\n"
                    f"Total questions: {len(questions)}\n"
                    f"Time per answer: {QUESTION_TIMEOUT} sec"
                )
                _conn.safe_send_message(player_chat_id, message_text)

            send_online_question(battle_id, 0)
        else:
            game_id = _game.online_battle.add_waiting_player(chat_id, display_name)
            message_text = (
                "Searching for opponent...\n\n"
                f"Your ID: {game_id}\n"
                f"Game name: {display_name}\n"
                "Waiting for another player...\n\n"
                "Use /cancel_search to cancel"
            )
            _conn.safe_send_message(chat_id, message_text)

    except Exception as e:
        logger.error(f"Error in online battle: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error starting online battle. Try again.")


def handler_cancel_search(message):
    chat_id = message.chat.id
    for game_id, player_data in list(_game.online_battle.waiting_players.items()):
        if player_data['chat_id'] == chat_id:
            del _game.online_battle.waiting_players[game_id]
            _conn.safe_send_message(chat_id, "Search cancelled")
            return
    _conn.safe_send_message(chat_id, "You are not searching for an opponent")


def handler_local_answer_callback(call):
    chat_id = call.message.chat.id
    try:
        game = _game.get_game(chat_id)
        if not game:
            _bot.answer_callback_query(call.id, "Game not found or finished")
            return
        if game['answered_correctly']:
            _bot.answer_callback_query(call.id, "This question has already been answered correctly!")
            return

        data_parts = call.data.replace('answer_', '').split('_')
        question_index = int(data_parts[0])
        selected_option = int(data_parts[1])

        if question_index != game['current_question_index']:
            _bot.answer_callback_query(call.id, "This question is no longer available")
            return

        question_data = game['questions'][question_index]
        correct_answer_index = question_data['correct']

        handle_local_answer_impl(chat_id, selected_option)
        _bot.answer_callback_query(call.id)

    except Exception as e:
        logger.error(f"Error processing local answer: {e}", exc_info=True)
        _bot.answer_callback_query(call.id, "Error processing answer")


def handler_online_answer_callback(call):
    chat_id = call.message.chat.id
    try:
        battle = _game.online_battle.get_battle(chat_id)
        if not battle:
            _bot.answer_callback_query(call.id, "Battle not found or finished")
            return
        if battle['players'][chat_id]['answered']:
            _bot.answer_callback_query(call.id, "You have already answered this question!")
            return

        data_parts = call.data.replace('online_answer_', '').split('_')
        question_index = int(data_parts[1])
        selected_option = int(data_parts[2])

        if question_index != battle['current_question']:
            _bot.answer_callback_query(call.id, "This question is no longer available")
            return

        question_data = battle['questions'][question_index]
        correct_answer_index = question_data['correct']

        handle_online_answer_impl(chat_id, selected_option)
        _bot.answer_callback_query(call.id)

    except Exception as e:
        logger.error(f"Error processing online answer: {e}", exc_info=True)
        _bot.answer_callback_query(call.id, "Error processing answer")


def handler_score(message):
    chat_id = message.chat.id
    try:
        game = _game.get_game(chat_id)
        if game:
            _game.cleanup_previous_message(chat_id)
            mode_text = "Marathon" if game.get('mode') == 'marathon' else "Local Battle"
            progress = f"{game['current_question_index']}/{len(game['questions'])}"
            score_text = (
                f"{mode_text} - Current score:\n\n"
                f"{format_score(game['score'])}\n\n"
                f"Progress: {progress}"
            )
            msg = _conn.safe_send_message(chat_id, score_text)
            _track_msg(chat_id, msg)
            return

        battle = _game.online_battle.get_battle(chat_id)
        if battle:
            progress = f"{battle['current_question']}/{len(battle['questions'])}"
            score_text = "Online battle current score:\n\n"
            for player_data in battle['players'].values():
                score_text += f"Player {player_data['username']}: {player_data['score']} points\n"
            score_text += f"\nProgress: {progress}"
            _conn.safe_send_message(chat_id, score_text)
            return

        _conn.safe_send_message(chat_id, "Game not started. Use /local_battle, /marathon or /online_battle")
    except Exception as e:
        logger.error(f"Error showing score: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error getting score")


def handler_answer(message):
    chat_id = message.chat.id
    try:
        parts = message.text.split()
        if len(parts) != 2:
            _conn.safe_send_message(chat_id, "Invalid format. Use: /answer <number>\nExample: /answer 1")
            return
        try:
            answer_num = int(parts[1])
            if answer_num < 1 or answer_num > 4:
                _conn.safe_send_message(chat_id, "Answer number must be 1-4")
                return
            selected_option = answer_num - 1
        except ValueError:
            _conn.safe_send_message(chat_id, "Answer number must be 1-4")
            return

        game = _game.get_game(chat_id)
        if game:
            handle_local_answer_impl(chat_id, selected_option)
            return

        battle = _game.online_battle.get_battle(chat_id)
        if battle:
            handle_online_answer_impl(chat_id, selected_option)
            return

        _conn.safe_send_message(chat_id, "Game not started.")
    except Exception as e:
        logger.error(f"Error in /answer: {e}", exc_info=True)
        _conn.safe_send_message(chat_id, "Error processing answer")


def handler_end_game(message):
    chat_id = message.chat.id
    if chat_id in _game.games:
        end_game(chat_id, message.from_user.id, message.from_user.username)
        return
    if chat_id in _game.online_battle.player_in_battle:
        battle_id = _game.online_battle.player_in_battle[chat_id]
        battle = _game.online_battle.active_battles.get(battle_id)
        if battle:
            for player_id in battle['players'].keys():
                _ad.set_in_game(player_id, False)
                _conn.safe_send_message(player_id, "Online battle was ended early by a player")
            _game.online_battle.end_battle(battle_id)
        return
    _conn.safe_send_message(chat_id, "Game not started.")


def handler_rating(message):
    chat_id = message.chat.id
    try:
        battles_top = _stats.get_online_battles_leaderboard(5)
        marathons_top = _stats.get_marathon_leaderboard(5)

        rating_text = "OVERALL RATING\n\n"

        rating_text += "TOP ONLINE BATTLES:\n"
        if battles_top:
            for i, player in enumerate(battles_top, 1):
                emoji = ["1.", "2.", "3."][i - 1] if i <= 3 else f"{i}."
                win_rate = f"{player['win_rate']:.1f}%"
                rating_text += f"{emoji} {player['display_name']}: {player['wins']} wins ({win_rate})\n"
        else:
            rating_text += "No data yet\n"

        rating_text += "\nTOP MARATHONS:\n"
        if marathons_top:
            for i, player in enumerate(marathons_top, 1):
                emoji = ["1.", "2.", "3."][i - 1] if i <= 3 else f"{i}."
                marathon_info = f"{player['completed']} completed"
                if player['best_score'] > 0:
                    marathon_info += f", best: {player['best_score']}"
                rating_text += f"{emoji} {player['display_name']}: {marathon_info}\n"
        else:
            rating_text += "No data yet\n"

        rating_text += "\nPlay more to get on the leaderboard!"
        _conn.safe_send_message(chat_id, rating_text)
    except Exception as e:
        logger.error(f"Error showing rating: {e}")
        _conn.safe_send_message(chat_id, "Error loading rating")


def handler_my_stats(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    try:
        stats = _stats.get_player_stats(user_id, username)
        display_name = _stats.get_display_name(user_id, username)

        win_rate = 0
        if stats['online_battles'] > 0:
            win_rate = (stats['online_wins'] / stats['online_battles']) * 100

        custom_nick_info = ""
        if stats.get('custom_nickname'):
            custom_nick_info = f"Game nickname: {stats['custom_nickname']}\n"

        stats_text = (
            f"Player stats: {display_name}\n\n"
            f"Telegram: @{username}\n"
            f"{custom_nick_info}\n"
            f"ONLINE BATTLES:\n"
            f"Wins: {stats['online_wins']}\n"
            f"Total battles: {stats['online_battles']}\n"
            f"Win rate: {win_rate:.1f}%\n\n"
            f"MARATHONS:\n"
            f"Completed (100/100): {stats['marathons_completed']}\n"
            f"Best result: {stats['best_marathon_score']}\n\n"
            f"Last updated: {stats['last_updated'][:10]}"
        )
        _conn.safe_send_message(chat_id, stats_text)
    except Exception as e:
        logger.error(f"Error showing stats: {e}")
        _conn.safe_send_message(chat_id, "Error loading statistics")


def handler_top_battles(message):
    chat_id = message.chat.id
    try:
        top_players = _stats.get_online_battles_leaderboard(10)
        if not top_players:
            _conn.safe_send_message(chat_id, "No online battle data yet")
            return

        top_text = "TOP-10 ONLINE BATTLES\n\n"
        for i, player in enumerate(top_players, 1):
            emoji = ["1.", "2.", "3."][i - 1] if i <= 3 else f"{i:2d}."
            win_rate = f"{player['win_rate']:.1f}%"
            top_text += (
                f"{emoji} {player['display_name']}\n"
                f"    {player['wins']} wins out of {player['battles']} ({win_rate})\n\n"
            )
        top_text += "Play online battles to get on top!"
        _conn.safe_send_message(chat_id, top_text)
    except Exception as e:
        logger.error(f"Error showing top battles: {e}")
        _conn.safe_send_message(chat_id, "Error loading top battles")


def handler_top_marathons(message):
    chat_id = message.chat.id
    try:
        top_players = _stats.get_marathon_leaderboard(10)
        if not top_players:
            _conn.safe_send_message(chat_id, "No marathon data yet")
            return

        top_text = "TOP-10 MARATHONS\n\n"
        for i, player in enumerate(top_players, 1):
            emoji = ["1.", "2.", "3."][i - 1] if i <= 3 else f"{i:2d}."
            marathon_info = f"{player['completed']} completed"
            if player['best_score'] > 0:
                marathon_info += f", best result: {player['best_score']}"
            top_text += f"{emoji} {player['display_name']}\n    {marathon_info}\n\n"
        top_text += "Complete marathons to get on top!"
        _conn.safe_send_message(chat_id, top_text)
    except Exception as e:
        logger.error(f"Error showing top marathons: {e}")
        _conn.safe_send_message(chat_id, "Error loading top marathons")


def handler_profile(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    try:
        stats = _stats.get_player_stats(user_id, username)
        display_name = _stats.get_display_name(user_id, username)

        profile_text = (
            f"PLAYER PROFILE\n\n"
            f"ID: {user_id}\n"
            f"Telegram: @{username}\n"
        )
        if stats.get('custom_nickname'):
            profile_text += f"Game nickname: {stats['custom_nickname']}\n"
        else:
            profile_text += "Game nickname: not set\n"

        profile_text += (
            f"\nSTATISTICS:\n"
            f"Online battles: {stats['online_battles']} (wins: {stats['online_wins']})\n"
            f"Marathons completed: {stats['marathons_completed']}\n"
            f"Best marathon result: {stats['best_marathon_score']}\n\n"
            f"PROFILE MANAGEMENT:\n"
            f"/set_nickname <name> - set nickname\n"
            f"/remove_nickname - remove nickname\n"
            f"/my_stats - detailed statistics"
        )
        _conn.safe_send_message(chat_id, profile_text)
    except Exception as e:
        logger.error(f"Error showing profile: {e}")
        _conn.safe_send_message(chat_id, "Error loading profile")


def handler_set_nickname(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    try:
        parts = message.text.split(maxsplit=1)
        if len(parts) != 2:
            _conn.safe_send_message(
                chat_id,
                "Invalid format.\n\n"
                "Use: /set_nickname <your_nickname>\n"
                "Example: /set_nickname Player2025\n\n"
                "Requirements:\n"
                "- 3-20 characters\n"
                "- Letters (Latin/Cyrillic), digits, underscores only\n"
                "- Must be unique"
            )
            return

        new_nickname = parts[1].strip()

        if not is_valid_nickname(new_nickname):
            _conn.safe_send_message(
                chat_id,
                "Invalid nickname!\n\n"
                "Requirements:\n"
                "- 3-20 characters\n"
                "- Letters (Latin/Cyrillic), digits, underscores only\n"
                "- No spaces or special characters\n\n"
                "Examples: Player123, Player_2025"
            )
            return

        if not _is_nickname_unique(new_nickname, user_id):
            _conn.safe_send_message(chat_id, f"Nickname '{new_nickname}' is already taken!")
            return

        _stats.set_custom_nickname(user_id, username, new_nickname)
        _conn.safe_send_message(
            chat_id,
            f"Nickname set successfully!\n\n"
            f"Your new game nickname: {new_nickname}\n\n"
            "Now in games and ratings you'll be displayed under this name."
        )
    except Exception as e:
        logger.error(f"Error setting nickname: {e}")
        _conn.safe_send_message(chat_id, "Error setting nickname")


def handler_remove_nickname(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    _ad.add_command_usage(chat_id)

    try:
        stats = _stats.get_player_stats(user_id, username)
        if not stats.get('custom_nickname'):
            _conn.safe_send_message(chat_id, "You don't have a custom nickname set.")
            return

        old_nickname = stats['custom_nickname']
        _stats.remove_custom_nickname(user_id, username)
        _conn.safe_send_message(
            chat_id,
            f"Custom nickname removed!\n\n"
            f"Removed nickname: {old_nickname}\n"
            f"Now using: @{username}\n\n"
            "You can set a new nickname with /set_nickname"
        )
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error removing nickname: {e}")
        _conn.safe_send_message(chat_id, "Error removing nickname")


def handler_ad_status(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)

    try:
        status_text = (
            "AD SYSTEM STATUS\n\n"
            f"{_ad.get_ad_scale_status(chat_id)}\n\n"
            f"Increment per command: +{AD_SCALE_COMMAND_INCREMENT}%\n"
            f"Passive increment: +{AD_SCALE_PASSIVE_INCREMENT}% every {AD_PASSIVE_INTERVAL//60} min\n"
            "Active ad: 8 sec\n"
            "Passive ad: does not disappear\n\n"
            "Play to remove passive ads!"
        )
        is_in_game = _ad.user_in_game.get(chat_id, False)
        if is_in_game:
            status_text += "\n\nYou are currently in a game - ads are not shown"
        _conn.safe_send_message(chat_id, status_text)
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error showing ad status: {e}")
        _conn.safe_send_message(chat_id, "Error getting ad status")


def handler_leave_review(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    _ad.add_command_usage(chat_id)

    try:
        existing_review = _reviews.get_user_review(user_id)
        if existing_review:
            action_text = "edit"
            current_info = (
                f"\n\nYour current review:\n"
                f"Rating: {existing_review['rating']}/5\n"
                f"Text: {existing_review['text']}\n"
                f"Date: {existing_review['date'][:10]}"
            )
        else:
            action_text = "leave"
            current_info = ""

        _game.user_states[chat_id] = 'waiting_review_rating'
        _game.user_data[chat_id] = {'action': 'review'}

        instruction_text = (
            f"LEAVE A REVIEW\n\n"
            f"You want to {action_text} a review.{current_info}\n\n"
            f"Step 1 of 2: Rate the bot from 1 to 5 stars\n"
            f"Send a number from 1 to 5:\n\n"
            f"1 - Very bad\n"
            f"2 - Bad\n"
            f"3 - Average\n"
            f"4 - Good\n"
            f"5 - Excellent"
        )
        _conn.safe_send_message(chat_id, instruction_text)
    except Exception as e:
        logger.error(f"Error in review command: {e}")
        _conn.safe_send_message(chat_id, "Error. Try again.")


def handler_review_rating(message):
    chat_id = message.chat.id
    try:
        rating = int(message.text.strip())
        if rating < 1 or rating > 5:
            _conn.safe_send_message(chat_id, "Rating must be 1-5. Try again:")
            return

        _game.user_data[chat_id]['rating'] = rating
        _game.user_states[chat_id] = 'waiting_review_text'

        stars = "*" * rating
        _conn.safe_send_message(
            chat_id,
            f"Rating accepted: {rating}/5\n\n"
            f"Step 2 of 2: Write your review text\n"
            f"Tell us what you liked or didn't like about the bot:"
        )
    except ValueError:
        _conn.safe_send_message(chat_id, "Enter a number from 1 to 5:")


def handler_review_text(message):
    chat_id = message.chat.id
    user_id = message.from_user.id
    username = message.from_user.username or f"User_{user_id}"

    try:
        review_text = message.text.strip()
        if len(review_text) < 10:
            _conn.safe_send_message(chat_id, "Review too short. Write at least 10 characters:")
            return
        if len(review_text) > 500:
            _conn.safe_send_message(chat_id, "Review too long. Max 500 characters:")
            return

        rating = _game.user_data[chat_id]['rating']
        display_name = _stats.get_display_name(user_id, username)

        existing_review = _reviews.get_user_review(user_id)
        if existing_review:
            success = _reviews.update_review(user_id, username, rating, review_text, display_name)
            action_text = "updated"
        else:
            success = _reviews.add_review(user_id, username, rating, review_text, display_name)
            action_text = "added"

        if success:
            stars = "*" * rating
            success_text = (
                f"Review successfully {action_text}!\n\n"
                f"From: {display_name}\n"
                f"Rating: {rating}/5\n"
                f"Text: {review_text}\n\n"
                f"Thank you for your review!"
            )
            _conn.safe_send_message(chat_id, success_text)
        else:
            _conn.safe_send_message(chat_id, "Error saving review")

        if chat_id in _game.user_states:
            del _game.user_states[chat_id]
        if chat_id in _game.user_data:
            del _game.user_data[chat_id]
    except Exception as e:
        logger.error(f"Error processing review text: {e}")
        _conn.safe_send_message(chat_id, "Error processing review")


def handler_reviews(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)

    try:
        reviews = _reviews.get_all_reviews()
        if not reviews:
            _conn.safe_send_message(chat_id, "No reviews yet.\nBe the first to leave a review!\nUse /leave_review")
            return

        reviews_to_show = reviews[:5]
        reviews_text = f"REVIEWS ({len(reviews)} total)\n\n"

        for i, review in enumerate(reviews_to_show, 1):
            stars = "*" * review['rating']
            date = review['date'][:10]
            reviews_text += (
                f"{i}. {review['display_name']}\n"
                f"   {stars} ({review['rating']}/5) - {date}\n"
                f"   \"{review['text']}\"\n\n"
            )

        if len(reviews) > 5:
            reviews_text += f"... and {len(reviews) - 5} more reviews\n\n"

        stats = _reviews.get_stats()
        if stats['total_reviews'] > 0:
            avg_rating = stats['average_rating']
            reviews_text += (
                f"OVERALL STATISTICS:\n"
                f"Average rating: {avg_rating:.1f}/5\n"
                f"Total reviews: {stats['total_reviews']}"
            )

        _conn.safe_send_message(chat_id, reviews_text)
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error showing reviews: {e}")
        _conn.safe_send_message(chat_id, "Error loading reviews")


def handler_review_stats(message):
    chat_id = message.chat.id
    _ad.add_command_usage(chat_id)

    try:
        stats = _reviews.get_stats()
        if stats['total_reviews'] == 0:
            _conn.safe_send_message(chat_id, "No review statistics yet.\nLeave the first review: /leave_review")
            return

        rating_bars = ""
        for rating in range(5, 0, -1):
            count = stats['rating_distribution'][rating]
            percentage = (count / stats['total_reviews']) * 100 if stats['total_reviews'] > 0 else 0
            filled_blocks = int(percentage / 10)
            bar = "|" * filled_blocks + "." * (10 - filled_blocks)
            rating_bars += f"{rating}: {bar} {count} ({percentage:.1f}%)\n"

        stats_text = (
            f"REVIEW STATISTICS\n\n"
            f"Total reviews: {stats['total_reviews']}\n"
            f"Average rating: {stats['average_rating']:.1f}/5\n\n"
            f"RATING DISTRIBUTION:\n"
            f"{rating_bars}\n"
            f"Thanks for all the reviews!"
        )
        _conn.safe_send_message(chat_id, stats_text)
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error showing review stats: {e}")
        _conn.safe_send_message(chat_id, "Error loading statistics")


def handler_my_review(message):
    chat_id = message.chat.id
    user_id = message.from_user.id

    _ad.add_command_usage(chat_id)

    try:
        review = _reviews.get_user_review(user_id)
        if not review:
            _conn.safe_send_message(chat_id, "You haven't left a review yet.\nLeave a review: /leave_review")
            return

        stars = "*" * review['rating']
        date = review['date'][:10]
        review_text = (
            f"YOUR REVIEW\n\n"
            f"From: {review['display_name']}\n"
            f"Rating: {stars} ({review['rating']}/5)\n"
            f"Date: {date}\n"
            f"Text: \"{review['text']}\"\n\n"
            f"Edit review: /leave_review\n"
            f"Delete review: /delete_review"
        )
        _conn.safe_send_message(chat_id, review_text)
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error showing personal review: {e}")
        _conn.safe_send_message(chat_id, "Error loading review")


def handler_delete_review(message):
    chat_id = message.chat.id
    user_id = message.from_user.id

    _ad.add_command_usage(chat_id)

    try:
        review = _reviews.get_user_review(user_id)
        if not review:
            _conn.safe_send_message(chat_id, "You don't have a review to delete.\nLeave a review: /leave_review")
            return

        success = _reviews.delete_review(user_id)
        if success:
            _conn.safe_send_message(chat_id, "Your review has been deleted.\nYou can leave a new one: /leave_review")
        else:
            _conn.safe_send_message(chat_id, "Error deleting review")
        _ad.show_ad_if_needed(chat_id)
    except Exception as e:
        logger.error(f"Error deleting review: {e}")
        _conn.safe_send_message(chat_id, "Error deleting review")


def handler_unknown(message):
    _ad.add_command_usage(message.chat.id)
    _conn.safe_send_message(
        message.chat.id,
        "Unknown command. Use /help to see available commands.\n\n"
        f"{_ad.get_ad_scale_status(message.chat.id)}"
    )
    _ad.show_ad_if_needed(message.chat.id)


def register_handlers(bot):
    bot.message_handler(commands=['start'])(handler_start)
    bot.message_handler(commands=['help'])(handler_help)
    bot.message_handler(commands=['formats'])(handler_formats)
    bot.message_handler(commands=['encrypt'])(handler_encrypt)
    bot.message_handler(commands=['decrypt'])(handler_decrypt)
    bot.message_handler(content_types=['document', 'photo', 'video', 'audio'])(handler_file)
    bot.message_handler(func=lambda message: _game.user_states.get(message.chat.id) == 'waiting_password')(handler_password)
    bot.message_handler(commands=['local_battle'])(handler_local_battle)
    bot.message_handler(commands=['marathon'])(handler_marathon)
    bot.message_handler(commands=['online_battle'])(handler_online_battle)
    bot.message_handler(commands=['cancel_search'])(handler_cancel_search)
    bot.callback_query_handler(func=lambda call: call.data.startswith('answer_'))(handler_local_answer_callback)
    bot.callback_query_handler(func=lambda call: call.data.startswith('online_answer_'))(handler_online_answer_callback)
    bot.message_handler(commands=['score'])(handler_score)
    bot.message_handler(commands=['answer'])(handler_answer)
    bot.message_handler(commands=['end_game'])(handler_end_game)
    bot.message_handler(commands=['rating'])(handler_rating)
    bot.message_handler(commands=['my_stats'])(handler_my_stats)
    bot.message_handler(commands=['top_battles'])(handler_top_battles)
    bot.message_handler(commands=['top_marathons'])(handler_top_marathons)
    bot.message_handler(commands=['profile'])(handler_profile)
    bot.message_handler(commands=['set_nickname'])(handler_set_nickname)
    bot.message_handler(commands=['remove_nickname'])(handler_remove_nickname)
    bot.message_handler(commands=['ad_status'])(handler_ad_status)
    bot.message_handler(commands=['leave_review'])(handler_leave_review)
    bot.message_handler(func=lambda message: _game.user_states.get(message.chat.id) == 'waiting_review_rating')(handler_review_rating)
    bot.message_handler(func=lambda message: _game.user_states.get(message.chat.id) == 'waiting_review_text')(handler_review_text)
    bot.message_handler(commands=['reviews'])(handler_reviews)
    bot.message_handler(commands=['review_stats'])(handler_review_stats)
    bot.message_handler(commands=['my_review'])(handler_my_review)
    bot.message_handler(commands=['delete_review'])(handler_delete_review)
    bot.message_handler(func=lambda message: True)(handler_unknown)
