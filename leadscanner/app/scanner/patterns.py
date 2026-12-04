"""Словари и эвристики сканера в одном месте.

Держим их отдельно от кода детекторов, чтобы после пилота можно было
править распознавание, не трогая логику обхода (ТЗ §65).
"""
import re

# --- Приоритет разделов сайта (ТЗ §8) -------------------------------------
# Вес пути в URL. Чем выше, тем раньше страница попадёт в обход.
PATH_PRIORITY: dict[str, int] = {
    "/catalog": 100,
    "/katalog": 100,
    "/products": 95,
    "/produkciya": 95,
    "/produktsiya": 95,
    "/product": 90,
    "/equipment": 90,
    "/oborudovanie": 90,
    "/tovary": 85,
    "/shop": 80,
    "/services": 70,
    "/uslugi": 70,
    "/solutions": 65,
    "/resheniya": 65,
    "/contacts": 60,
    "/kontakty": 60,
    "/contact": 60,
    "/price": 55,
    "/zayavka": 55,
    "/kp": 50,
}

# Вес текста ссылки. Тексты из ТЗ §8 плюс ближайшие варианты написания.
ANCHOR_PRIORITY: list[tuple[str, int]] = [
    ("каталог", 100),
    ("оборудование", 95),
    ("продукция", 95),
    ("товары", 85),
    ("получить кп", 90),
    ("запросить цену", 90),
    ("узнать стоимость", 85),
    ("оставить заявку", 85),
    ("рассчитать", 75),
    ("подобрать", 75),
    ("услуги", 70),
    ("решения", 65),
    ("контакты", 60),
    ("прайс", 55),
    ("заказать звонок", 55),
]

# Разделы, которые для нашей задачи бесполезны и только съедают бюджет страниц.
SKIP_PATH_PATTERNS: tuple[str, ...] = (
    "/news",
    "/novosti",
    "/blog",
    "/articles",
    "/stati",
    "/vacancy",
    "/vakansii",
    "/career",
    "/policy",
    "/privacy",
    "/politika",
    "/personal",
    "/cabinet",
    "/login",
    "/auth",
    "/register",
    "/search",
    "/poisk",
    "/cart",
    "/korzina",
    "/basket",
    "/checkout",
    "/compare",
    "/sravnenie",
    "/favorites",
    "/izbrannoe",
    "/sitemap",
    "/bitrix/",
    "/wp-admin",
    "/wp-login",
    "/upload/",
    "/local/",
)

# Расширения файлов — не страницы.
SKIP_EXTENSIONS: tuple[str, ...] = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".rar", ".7z", ".tar", ".gz",
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico", ".bmp",
    ".mp3", ".mp4", ".avi", ".mov", ".webm",
    ".css", ".js", ".json", ".xml", ".rss", ".txt",
)

SKIP_SCHEMES: tuple[str, ...] = ("mailto:", "tel:", "javascript:", "viber:", "whatsapp:", "skype:")

# Ссылка на файл, а не на страницу. Расширения у таких URL часто нет
# (`/netcat_files/85/133/h_520e...`), и единственная зацепка — текст ссылки.
# Без этого «Скачать каталог» получает 100 баллов и съедает бюджет страниц.
DOWNLOAD_ANCHOR_RE = re.compile(
    r"(скачать|скачайте|загрузить|download|"
    r"(прайс|каталог|брошюр|буклет|инструкц|паспорт|сертификат|руководств)[^,;]{0,20}"
    r"(pdf|doc|xls|zip))",
    re.I,
)


# --- Классификация типа страницы (ТЗ §10) ---------------------------------
CONTACTS_PATH_RE = re.compile(r"/(contacts?|kontakt(y|i)?|о-компании/контакты)(/|$|\?)", re.I)
CATALOG_PATH_RE = re.compile(r"/(catalog|katalog|products?|produkc?i?ya|oborudovanie|tovary|shop)(/|$|\?)", re.I)
PRODUCT_PATH_RE = re.compile(r"/(product|tovar|item|model)[/-]", re.I)
SERVICE_PATH_RE = re.compile(r"/(services?|uslugi|solutions?|resheniya)(/|$|\?)", re.I)

# Признаки карточки товара в DOM (ТЗ §10).
PRODUCT_TEXT_MARKERS: tuple[str, ...] = (
    "артикул",
    "характеристики",
    "технические характеристики",
    "в наличии",
    "под заказ",
    "получить кп",
    "запросить цену",
    "узнать стоимость",
    "цена по запросу",
)

PRICE_RE = re.compile(r"(\d[\d\s ]{2,})\s*(₽|руб)", re.I)

# Признаки листинга: сетка карточек, пагинация, фильтры (ТЗ §26).
CATALOG_SELECTORS: tuple[str, ...] = (
    ".catalog", "#catalog", "[class*='catalog']",
    "[class*='product-list']", "[class*='product_list']", "[class*='products']",
    "[class*='item-list']", "[class*='goods']",
)
PRODUCT_CARD_SELECTORS: tuple[str, ...] = (
    "[class*='product-item']", "[class*='product_item']", "[class*='product-card']",
    "[class*='catalog-item']", "[class*='catalog_item']", "[class*='item-card']",
    "[data-product-id]", "[itemtype*='schema.org/Product']",
)
PAGINATION_SELECTORS: tuple[str, ...] = (
    "[class*='pagination']", "[class*='pager']", "[class*='paging']", "nav[aria-label*='age']",
)
FILTER_SELECTORS: tuple[str, ...] = (
    "[class*='filter']", "[class*='smartfilter']", "#bx_filter", "[class*='facet']",
)


# --- CTA-тексты конверсионных форм (ТЗ §13) -------------------------------
CTA_TEXTS: tuple[str, ...] = (
    "получить кп",
    "запросить кп",
    "коммерческое предложение",
    "запросить цену",
    "узнать стоимость",
    "узнать цену",
    "оставить заявку",
    "отправить заявку",
    "заказать звонок",
    "обратный звонок",
    "перезвоните мне",
    "получить консультацию",
    "консультация",
    "подобрать оборудование",
    "рассчитать стоимость",
    "рассчитать",
    "отправить",
    "заказать",
)


def normalized_text(value: str | None) -> str:
    """Схлопывает пробелы и приводит к нижнему регистру для сравнения текстов."""
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip().lower()


# --- Признаки CMS (ТЗ §11) -------------------------------------------------
# Вес сигнала -> уверенность. Сумма весов одной CMS нормализуется к 1.0.
CMS_SIGNATURES: dict[str, dict[str, list[tuple[str, float]]]] = {
    "Bitrix": {
        "url": [("/bitrix/", 0.6), ("/upload/iblock/", 0.3), ("/local/templates/", 0.3)],
        "html": [("bitrix", 0.3), ("bx-", 0.15), ("bitrix24", 0.2)],
        "js": [("BX", 0.4), ("BX24", 0.3)],
    },
    "WordPress": {
        "url": [("/wp-content/", 0.6), ("/wp-includes/", 0.5), ("/wp-json", 0.4)],
        "html": [("wp-content", 0.4), ("wp-json", 0.3)],
        "js": [("wp", 0.2)],
    },
    "Tilda": {
        "url": [("tilda.ws", 0.6), ("/tilda/", 0.4), ("tildacdn", 0.6)],
        "html": [("t-body", 0.3), ("tilda", 0.3)],
        "js": [("t_onFuncLoad", 0.5)],
    },
    "MODX": {
        "url": [("/assets/components/", 0.5), ("/assets/snippets/", 0.4)],
        "html": [("modx", 0.4)],
        "js": [("MODx", 0.5)],
    },
    "Drupal": {
        "url": [("/sites/default/files/", 0.5), ("/core/misc/drupal.js", 0.6)],
        "html": [("drupal", 0.4)],
        "js": [("Drupal", 0.5)],
    },
    "Joomla": {
        "url": [("/media/jui/", 0.5), ("/components/com_", 0.5)],
        "html": [("joomla", 0.4)],
        "js": [("Joomla", 0.5)],
    },
    "OpenCart": {
        "url": [("index.php?route=", 0.6), ("/catalog/view/theme/", 0.5)],
        "html": [("opencart", 0.4)],
        "js": [],
    },
    "Shopify": {
        "url": [("cdn.shopify.com", 0.6), ("/cdn/shop/", 0.5)],
        "html": [("shopify", 0.4)],
        "js": [("Shopify", 0.5)],
    },
    "Magento": {
        "url": [("/skin/frontend/", 0.6), ("/js/mage/", 0.5), ("/static/frontend/", 0.5),
                ("/media/catalog/product/", 0.4)],
        "html": [("magento", 0.4), ("mage/cookies", 0.3)],
        "js": [("Mage", 0.4)],
    },
}

# JS-глобалы, которые проверяем в браузере — по одному на CMS.
CMS_JS_GLOBALS: dict[str, list[str]] = {
    "Bitrix": ["BX", "BX24"],
    "WordPress": ["wp"],
    "Tilda": ["t_onFuncLoad", "t_lazyload_update"],
    "MODX": ["MODx"],
    "Drupal": ["Drupal"],
    "Joomla": ["Joomla"],
    "Shopify": ["Shopify"],
    "Magento": ["Mage"],
}


# --- Системы аналитики (ТЗ §12) -------------------------------------------
# Определяем по URL загруженных ресурсов: надёжнее, чем grep по HTML.
ANALYTICS_SIGNATURES: dict[str, tuple[str, ...]] = {
    "Yandex.Metrika": ("mc.yandex.ru", "metrika/tag.js", "metrika/watch.js"),
    "Google Analytics": ("google-analytics.com", "gtag/js", "analytics.js"),
    "Google Tag Manager": ("googletagmanager.com/gtm.js",),
    "VK Pixel": ("vk.com/rtrg", "top-fwz1.mail.ru", "vk.com/js/api/openapi.js"),
    "Calltouch": ("calltouch.ru", "cdn.calltouch"),
    "Roistat": ("roistat.com", "cloud.roistat"),
    "CoMagic": ("comagic.ru", "app.comagic"),
    "UIS": ("uiscom.ru", "uis.st"),
}

# Признаки рекламных систем — сигнал «компания уже платит за трафик» (ТЗ §27).
ADS_SIGNATURES: tuple[str, ...] = (
    "yandex.ru/ads",
    "an.yandex.ru",
    "googlesyndication.com",
    "doubleclick.net",
    "googleadservices.com",
)

METRIKA_COUNTER_RE = re.compile(r"ym\s*\(\s*(\d{6,10})\s*,", re.I)
METRIKA_INIT_RE = re.compile(r"new\s+Ya\.Metrika2?\s*\(\s*\{\s*id\s*:\s*(\d{6,10})", re.I)
REACH_GOAL_RE = re.compile(r"""ym\s*\(\s*(?:\d{6,10}|[\w.$]+)\s*,\s*['"]reachGoal['"]\s*,\s*['"]([^'"]+)['"]""", re.I)
GTAG_EVENT_RE = re.compile(r"""gtag\s*\(\s*['"]event['"]\s*,\s*['"]([^'"]+)['"]""", re.I)
GA_SEND_EVENT_RE = re.compile(r"""ga\s*\(\s*['"]send['"]\s*,\s*['"]event['"]\s*,\s*['"]([^'"]+)['"]""", re.I)


# --- Мессенджеры (ТЗ §25) --------------------------------------------------
MESSENGER_SIGNATURES: dict[str, tuple[str, ...]] = {
    "Telegram": ("t.me/", "telegram.me/", "tg://"),
    "WhatsApp": ("wa.me/", "api.whatsapp.com", "whatsapp://"),
    "VK": ("vk.com/", "vk.me/"),
    "MAX": ("max.ru/", "max://"),
    "Viber": ("viber://",),
}


# --- Anti-noise (ТЗ §56) ---------------------------------------------------
# Сетевой шум, который не должен превращаться в issue. Без этих списков
# сканер утонет в ложных срабатываниях и пилот не даст нужной точности.
NETWORK_IGNORE_PATTERNS: tuple[str, ...] = (
    "favicon.ico",
    "/apple-touch-icon",
    "robots.txt",
    "sitemap.xml",
    "service-worker",
    ".woff",
    ".woff2",
    ".ttf",
    ".map",
)

# Сторонние хосты: их падения — проблема их владельцев, а не компании.
THIRD_PARTY_IGNORE_HOSTS: tuple[str, ...] = (
    "google-analytics.com",
    "googletagmanager.com",
    "googlesyndication.com",
    "doubleclick.net",
    "googleadservices.com",
    "google.com",
    "gstatic.com",
    "mc.yandex.ru",
    "yandex.ru",
    "an.yandex.ru",
    "vk.com",
    "mail.ru",
    "facebook.com",
    "facebook.net",
    "criteo",
    "calltouch.ru",
    "roistat.com",
    "comagic.ru",
    "uiscom.ru",
    "jivosite.com",
    "jivo.ru",
    "bitrix24",
    "usedesk",
    "carrotquest",
)

# Console-шум браузера и расширений.
CONSOLE_IGNORE_PATTERNS: tuple[str, ...] = (
    "favicon",
    "chrome-extension://",
    "was preloaded using link preload",
    "third-party cookie",
    "deprecated",
    "sourcemap",
    "source map",
    "download the react devtools",
    "content security policy",
    "err_blocked_by_client",
)

# Ошибки этого класса — почти всегда настоящая поломка (ТЗ §16).
CRITICAL_JS_MARKERS: tuple[str, ...] = (
    "uncaught typeerror",
    "uncaught referenceerror",
    "referenceerror",
    "typeerror",
    "is not a function",
    "is not defined",
    "cannot read properties",
    "cannot read property",
)

# Пути, где сетевая ошибка бьёт прямо по заявкам (ТЗ §17).
CONVERSION_PATH_MARKERS: tuple[str, ...] = (
    "/api/",
    "/ajax/",
    "/form/",
    "/lead/",
    "/order/",
    "/callback/",
    "/crm/",
    "/zayavka",
    "/send",
    "/mail",
    "/feedback",
)


# --- Формы (ТЗ §13) --------------------------------------------------------
# Текст кнопки/заголовка -> тип формы. Порядок важен: проверяем сверху вниз.
FORM_TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("REQUEST_QUOTE", ("получить кп", "запросить кп", "коммерческое предложение",
                       "запросить цену", "узнать стоимость", "узнать цену", "запрос цены")),
    ("CALCULATOR", ("рассчитать", "расчет стоимости", "расчёт стоимости", "калькулятор", "подобрать")),
    ("CALLBACK", ("заказать звонок", "обратный звонок", "перезвоните", "перезвонить", "заказать обратный")),
    ("CONSULTATION", ("консультац", "задать вопрос", "получить консультацию")),
    ("ORDER", ("оформить заказ", "заказать", "купить", "оставить заказ")),
    ("CONTACT", ("написать нам", "обратная связь", "связаться", "отправить сообщение")),
)

# Признаки типа формы, спрятанные в именах и подсказках полей. На реальных
# сайтах кнопка почти всегда безликое «Отправить», и поля — единственная зацепка.
FORM_FIELD_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("CALLBACK", ("время звонка", "удобное время", "callback", "call_time", "perezvon")),
    ("REQUEST_QUOTE", ("props[product]", "product", "tovar", "товар", "модель",
                       "оборудование", "артикул", "kp", "quote")),
    ("CONSULTATION", ("вопрос", "question", "консультац")),
    ("CONTACT", ("сообщение", "message", "comment", "комментарий", "предприятие",
                 "организация", "company")),
)

PHONE_FIELD_RE = re.compile(r"(phone|tel|телефон|mobile)", re.I)
EMAIL_FIELD_RE = re.compile(r"(e-?mail|почта)", re.I)
NAME_FIELD_RE = re.compile(r"(name|fio|имя|фио|contact)", re.I)

# Hidden-поля, в которых сайты сохраняют рекламную атрибуцию (ТЗ §20).
ATTRIBUTION_FIELD_RE = re.compile(
    r"(utm_\w+|yclid|gclid|ymclid|fbclid|referer|referrer|source|roistat)", re.I
)


# --- Что формой заявки не является (ТЗ §55) --------------------------------
# Поиск, подписка на рассылку и логин — не конверсионные формы, и считать их
# наравне с «Получить КП» значит завысить Digital Score на пустом месте.
NON_CONVERSION_FORM_RE = re.compile(
    r"(search|poisk|поиск|newsletter|subscribe|подписк|login|auth|register|"
    r"password|cart|korzina|filter|compare|sravnenie)",
    re.I,
)

# Телефон в тексте страницы — на случай, когда tel:-ссылки нет вовсе.
TEXT_PHONE_RE = re.compile(
    r"(?:\+7|\b8)[\s\-(]*\d{3}[\s\-)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}\b"
)
