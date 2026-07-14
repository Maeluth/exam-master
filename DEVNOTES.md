# DEVNOTES: ExamMaster

> Локально. Не публиковать.

## Версия 3.0.11

### v3.0.8 (лёгкие критические)
- Удалён мёртвый код `_send_msg` в handlers.py
- SIGTERM обёрнут в `hasattr(signal, 'SIGTERM')` — больше не крашится на Windows
- `stream_encrypt`: `ljust` заменён на `[:32].ljust(32)` — нет переполнения заголовка
- Убраны неиспользуемые зависимости из requirements.txt (`tqdm`, `requests`, `urllib3`)

### v3.0.9 (thread safety + блокировки)
- Добавлен `threading.RLock` в `GameManager`, `OnlineBattleManager`, `PlayerStatsManager`, `AdManager`
- `ConnectionManager.check_connection()` теперь берёт лок
- Ретрай-логика вынесена в `_safe_send()`, убрана дупликация между `safe_send_message`/`safe_send_photo`
- `cleanup_previous_message` чистит ключ из `messages_to_delete`
- `end_battle` использует `.pop(chat_id, None)`
- `conn.connect(bot)` вместо внешней инъекции полей

### v3.0.10 (дедупликация + баги)
- `handler_local_answer_callback` делегирует в `handle_local_answer_impl` (−60 строк дубликата)
- `handler_online_answer_callback` делегирует в `handle_online_answer_impl` (−60 строк дубликата)
- `/end_game` для онлайн-батла теперь вызывает `_ad.set_in_game(player_id, False)` для всех игроков
- `handler_start` использует `_ad.is_first_command()` вместо прямого доступа к `_ad.user_ad_scales`

### v3.0.11 (средние исправления)
- Убран дублирующийся вызов таймера в обеих ветках if-else (question_timeout_handler, handle_local_answer_impl)
- `end_game` принимает `user_id`/`username` параметрами (вместо фейкового `User_{chat_id}`)
- Двойной вызов `_ad.set_in_game` в `handler_online_battle` убран
- `handler_formats` — убран лишний `parse_mode="Markdown"`

### Структура проекта:
- `main.py` — точка входа, инициализация, main loop
- `config.py` — константы и настройки
- `connection.py` — ConnectionManager (переподключение, health check)
- `crypto.py` — шифрование/дешифрование файлов (AES)
- `data.py` — PlayerStatsManager, ReviewsManager, AdManager
- `games.py` — GameManager, OnlineBattleManager, вопросы
- `handlers.py` — все обработчики команд бота

### Запуск:
```bash
pip install -r requirements.txt
set BOT_TOKEN=your_token
python main.py
```

### TODO:
- [ ] Веб-интерфейс для создания тестов
- [ ] Поддержка нескольких форматов вопросов
- [ ] Статистика по студентам
- [ ] Экспорт результатов
- [ ] Загрузка вопросов из внешнего файла вместо хардкода
