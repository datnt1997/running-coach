from app import config

# Registered languages: code -> name used inside AI prompts.
# To add a language, register it here and add frontend/src/i18n/<code>.js.
LANGUAGES = {"vi": "Vietnamese (tiếng Việt)"}

DEFAULT_LANGUAGE = "vi"

# Opening user message sent when the runner has not typed anything yet.
CHAT_STARTER = {"vi": "Xin chào! Mình muốn được giúp xác định trình độ thể lực của mình."}

# Fixed first turn: the race distance has to be known before the time can be asked,
# so the code asks it instead of leaving the order to the model.
CHAT_OPENER = {
    "vi": (
        "Chào bạn! Để đánh giá thể lực, mình cần một thành tích thi đấu gần đây. "
        "Bạn đã thi đấu cự ly nào: 5K, 10K, bán marathon hay marathon? "
        "(Nếu chưa thi đấu, hãy chọn cự ly bạn muốn ước lượng.)"
    )
}

# Shown when the model ends the chat but a signal is missing or unusable.
CHAT_MISSING = {
    "vi": {
        "prefix": "Mình còn thiếu thông tin: ",
        "suffix": ". Bạn bổ sung giúp mình nhé?",
        "race": "một thành tích thi đấu (cự ly và thời gian) hoặc thời gian ước tính",
        "weekly_km": "số km chạy mỗi tuần",
        "longest_run_km": "quãng đường chạy dài nhất gần đây",
    }
}

# Reasoning line shown with the result.
CHAT_REASONING = {
    "vi": "VDOT {vdot} từ {distance} {time}"
}


# Added under a coach reply that still states a pace it was not given, after one correction.
PACE_WARNING = {
    "vi": (
        "⚠️ Lưu ý: pace {paces} không có trong giáo án hay dữ liệu của bạn. "
        "Hãy đối chiếu với giáo án trước khi chạy theo."
    )
}


# What the stored Adherence codes (the comment_run tool's enums) are called to the runner. The prompt gives
# the runner's words, so the coach never repeats an English code.
ADHERENCE_TERMS = {
    "vi": {
        "label": "Mức tuân thủ",
        "pace": ("pace", {
            "on_target": "đúng mục tiêu", "too_fast": "quá nhanh", "too_slow": "quá chậm",
            "unavailable": "không đánh giá được",
        }),
        "hr": ("nhịp tim", {
            "on_target": "đúng mức chỉ định", "above_prescribed": "cao hơn mức chỉ định",
            "below_prescribed": "thấp hơn mức chỉ định", "unavailable": "không có dữ liệu",
        }),
        "load": ("khối lượng", {"on_target": "đúng mục tiêu", "overreaching": "quá tải", "underloaded": "thiếu tải"}),
        "unavailable": "không có dữ liệu",
    }
}


def get_language() -> str:
    """Return the configured app language code, raising if it is not registered."""
    code = config.APP_LANGUAGE
    if code not in LANGUAGES:
        raise ValueError(
            f"Unsupported APP_LANGUAGE '{code}'. Registered: {', '.join(sorted(LANGUAGES))}"
        )
    return code


def language_instruction(language: str | None = None) -> str:
    """Prompt line telling the model which language to write user-facing text in."""
    name = LANGUAGES[language or get_language()]
    return (
        f"Write all user-facing text in {name}. Keep enum values, JSON keys and "
        "tool-schema identifiers in English exactly as specified."
    )


def chat_starter(language: str | None = None) -> str:
    return CHAT_STARTER[language or get_language()]


def chat_opener(language: str | None = None) -> str:
    return CHAT_OPENER[language or get_language()]


def chat_missing(keys: list[str], language: str | None = None) -> str:
    texts = CHAT_MISSING[language or get_language()]
    return texts["prefix"] + ", ".join(texts[k] for k in keys) + texts["suffix"]


def adherence_text(pace: str | None, hr: str | None, load: str | None, language: str | None = None) -> str:
    """The three stored Adherence codes in the runner's words; a value that is no known code stays as stored."""
    terms = ADHERENCE_TERMS[language or get_language()]
    parts = []
    for key, code in (("pace", pace), ("hr", hr), ("load", load)):
        name, words = terms[key]
        parts.append(f"{name} {words.get(code, code) if code else terms['unavailable']}")
    return f"{terms['label']}: " + ", ".join(parts)


def pace_warning(paces: list[str], language: str | None = None) -> str:
    return PACE_WARNING[language or get_language()].format(paces=", ".join(f"{p}/km" for p in paces))


def chat_reasoning(vdot: float, distance: str, time: str, language: str | None = None) -> str:
    return CHAT_REASONING[language or get_language()].format(
        vdot=f"{vdot:.1f}", distance=distance, time=time
    )
