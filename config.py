import os

BOT_TOKEN = os.getenv('BOT_TOKEN')
AD_IMAGE_URL = 'https://imgfoto.host/i/xy8wnL'

# Timing constants
AD_COUNTDOWN_SECONDS_ACTIVE = 8
AD_COUNTDOWN_SECONDS_PASSIVE = 0
QUESTION_TIMEOUT = 45

# Reconnection settings
MAX_RECONNECT_ATTEMPTS = 10
RECONNECT_DELAY = 5
CONNECTION_TIMEOUT = 30
HEALTH_CHECK_INTERVAL = 60

# Ad system settings
AD_SCALE_MAX = 100
AD_SCALE_COMMAND_INCREMENT = 5
AD_SCALE_PASSIVE_INCREMENT = 1
AD_PASSIVE_INTERVAL = 864
AD_PASSIVE_TIMEOUT = 900

# Encryption constants
MAX_FILE_SIZE = 1 * 1024 * 1024 * 1024
CHUNK_SIZE = 4 * 1024 * 1024
FILE_SIGNATURE = b'CRYPTED6'

SUPPORTED_EXTENSIONS = {
    'images': ['jpg', 'jpeg', 'png', 'gif'],
    'documents': ['pdf', 'doc', 'docx', 'txt', 'rtf'],
    'archives': ['zip', 'rar', '7z'],
    'audio': ['mp3', 'wav', 'ogg'],
    'video': ['mp4', 'mov', 'avi', 'mkv']
}

FILE_SIGNATURES = {
    b'\xFF\xD8\xFF': 'jpg',
    b'\x89PNG': 'png',
    b'GIF87a': 'gif',
    b'GIF89a': 'gif',
    b'\x25\x50\x44': 'pdf',
    b'\xD0\xCF\x11\xE0': 'doc',
    b'\xEF\xBB\xBF': 'txt',
    b'{\\rtf': 'rtf',
    b'\x50\x4B\x03\x04': 'zip',
    b'\x52\x61\x72\x21': 'rar',
    b'\x37\x7A\xBC\xAF': '7z',
    b'\x49\x44\x33': 'mp3',
    b'\x57\x41\x56\x45': 'wav',
    b'\x4F\x67\x67': 'ogg',
    b'\x66\x74\x79\x70\x69\x73\x6F\x6D': 'mp4',
    b'\x1A\x45\xDF\xA3': 'mkv',
    b'\x00\x00\x00\x18': 'mov'
}

STATS_FILE = 'player_stats.json'
REVIEWS_FILE = 'reviews.json'
LOG_FILE = 'bot.log'
