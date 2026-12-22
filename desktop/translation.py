"""Translation direction settings shared by the desktop and caption engines."""

from .i18n import normalize_language


DIRECTIONS = ("zh-en", "en-zh")
DEFAULT_DIRECTION = "zh-en"
TARGET_LANGUAGES = {"zh-en": "en", "en-zh": "zh"}
SOURCE_LANGUAGES = {"zh-en": "zh", "en-zh": "en"}

DIRECTION_LABELS = {
    "zh-CN": {
        "zh-en": "中文 → English",
        "en-zh": "English → 中文",
    },
    "en-US": {
        "zh-en": "Chinese → English",
        "en-zh": "English → Chinese",
    },
}


def normalize_direction(value):
    return value if value in DIRECTIONS else DEFAULT_DIRECTION


def direction_label(language, direction):
    language = normalize_language(language)
    direction = normalize_direction(direction)
    return DIRECTION_LABELS[language][direction]


def target_language(direction):
    return TARGET_LANGUAGES[normalize_direction(direction)]


def source_language(direction):
    return SOURCE_LANGUAGES[normalize_direction(direction)]
