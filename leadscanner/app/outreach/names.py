"""Название компании из реестра → слова для поиска и варианты домена."""
import itertools
import re

# Организационно-правовые формы и общие слова, которые не отличают одну
# компанию от другой. Сравнение — по нижнему регистру, ё → е.
_LEGAL_PHRASES = (
    "общество с ограниченной ответственностью",
    "непубличное акционерное общество",
    "публичное акционерное общество",
    "закрытое акционерное общество",
    "открытое акционерное общество",
    "акционерное общество",
    "научно-производственное предприятие",
    "научно-производственное объединение",
    "научно-производственная компания",
    "производственно-коммерческая фирма",
    "индивидуальный предприниматель",
    "торговый дом",
)
_LEGAL_ABBR = {
    "ооо", "ао", "пао", "зао", "оао", "нао", "ип", "нпп", "нпо", "нпк", "пкф", "тд", "гк",
    "ук", "фгуп", "муп", "гуп",
}
_GENERIC = {
    "завод", "заводы", "компания", "группа", "предприятие", "производственное",
    "производственная", "производственный", "фирма", "комплекс", "холдинг", "объединение",
    "научно", "инженерный", "инженерная", "центр", "россия", "российский", "сервис",
    "компани", "производство", "торговая", "торговый", "дом", "имени", "им",
}

_WORD_RE = re.compile(r"[a-zа-я0-9]+", re.I)

# Кириллица → латиница. Для неоднозначных букв — несколько вариантов: домен
# выбирал человек, и «Мельинвест» с равной вероятностью melinvest и melyinvest.
_TRANSLIT: dict[str, tuple[str, ...]] = {
    "а": ("a",), "б": ("b",), "в": ("v",), "г": ("g",), "д": ("d",), "е": ("e",),
    "ё": ("e", "yo"), "ж": ("zh", "j"), "з": ("z",), "и": ("i",), "й": ("y", "i", "j"),
    "к": ("k",), "л": ("l",), "м": ("m",), "н": ("n",), "о": ("o",), "п": ("p",),
    "р": ("r",), "с": ("s",), "т": ("t",), "у": ("u",), "ф": ("f",), "х": ("h", "kh"),
    "ц": ("c", "ts"), "ч": ("ch",), "ш": ("sh",), "щ": ("sch", "shch"), "ъ": ("",),
    "ы": ("y", "i"), "ь": ("", "y"), "э": ("e",), "ю": ("yu", "ju"), "я": ("ya", "ja"),
}
_MAX_VARIANTS = 6


def normalize_text(value: str) -> str:
    return (value or "").lower().replace("ё", "е")


def name_tokens(company_name: str) -> list[str]:
    """Отличительные слова названия: без ОПФ, кавычек и общих слов.

    `АО "МЕЛЬИНВЕСТ"` → ["мельинвест"], `ООО "КБ "ЦБС"` → ["кб", "цбс"].
    """
    text = normalize_text(company_name)
    for phrase in _LEGAL_PHRASES:
        text = text.replace(phrase, " ")
    words = [w for w in _WORD_RE.findall(text) if w not in _LEGAL_ABBR]
    distinctive = [w for w in words if w not in _GENERIC]
    return distinctive or words


def search_name(company_name: str) -> str:
    """Название для поисковой строки: без ОПФ и кавычек, регистр сохраняется."""
    return " ".join(name_tokens(company_name))


def translit_variants(word: str) -> list[str]:
    """Несколько правдоподобных латинских написаний слова."""
    word = normalize_text(word)
    if not any("а" <= ch <= "я" for ch in word):
        return [word]
    options = [_TRANSLIT.get(ch, (ch,)) for ch in word]
    variants: list[str] = []
    for combo in itertools.product(*options):
        candidate = "".join(combo)
        if candidate not in variants:
            variants.append(candidate)
        if len(variants) >= _MAX_VARIANTS:
            break
    return variants


def guess_hosts(company_name: str, limit: int = 12) -> list[str]:
    """Домены, которые стоит проверить без поисковика.

    Берём каждое отличительное слово и их склейку; короче трёх букв — шум
    (такой домен почти наверняка занят кем-то другим, и проверка по ИНН его
    всё равно отсеет, но тратить на него запросы незачем).
    """
    tokens = name_tokens(company_name)
    stems: list[str] = []
    long_tokens = [t for t in tokens if len(t) >= 3]
    # самое длинное слово обычно и есть бренд
    for token in sorted(long_tokens, key=len, reverse=True)[:2]:
        stems.extend(translit_variants(token)[:3])
    if 1 < len(tokens) <= 3:
        joined_variants = ["".join(parts) for parts in itertools.product(*(translit_variants(t)[:1] for t in tokens))]
        stems.extend(joined_variants)
        stems.extend("-".join(parts) for parts in itertools.product(*(translit_variants(t)[:1] for t in tokens)))

    hosts: list[str] = []
    for stem in stems:
        stem = stem.strip("-")
        if len(stem) < 3 or not re.fullmatch(r"[a-z0-9-]+", stem):
            continue
        for tld in ("ru", "com"):
            host = f"{stem}.{tld}"
            if host not in hosts:
                hosts.append(host)
    # кириллический домен .рф — только для бренда целиком
    cyrillic = [t for t in long_tokens if any("а" <= ch <= "я" for ch in t)]
    if cyrillic:
        hosts.append(f"{max(cyrillic, key=len)}.рф")
    return hosts[:limit]


def region_stems(region: str | None) -> list[str]:
    """«Тульская обл.» → ["туль"], «г. Санкт-Петербург» → ["санкт", "петер"]."""
    skip = {"обл", "область", "край", "респ", "республика", "автономный", "округ", "ао", "г", "город"}
    stems = []
    for word in _WORD_RE.findall(normalize_text(region or "")):
        if word in skip or len(word) < 4:
            continue
        stems.append(word[: max(4, len(word) - 4)])
    return stems
