"""Digital / Problem / Lead Score (ТЗ §27-28, §31).

Все веса и пороги — в scoring_config.py (ТЗ §65). Здесь только формулы:
взять собранные факты, применить веса, ограничить сверху.
"""
from app.scanner.scoring_config import DIGITAL_WEIGHTS, LEAD_WEIGHTS, PROBLEM_WEIGHTS, SCORE_CAP
from app.scanner.types import Issue, ScanResult

# Размеры каталога, которые считаются "много товарных страниц" (ТЗ §27).
_LARGE_CATALOG_SIZES = frozenset({"MEDIUM", "LARGE"})
_METRIKA = "Yandex.Metrika"


def apply_score_points(issues: list[Issue]) -> None:
    """Проставляет score_points на месте.

    Вес умножается на confidence: находка, в которой сканер уверен наполовину,
    не должна стоить столько же баллов, сколько доказанный факт (ТЗ §30).
    Неизвестный issue_type получает вес 0, а не падает с ошибкой — так конфиг
    можно расширять асимметрично с кодом детекторов.
    """
    for issue in issues:
        weight = PROBLEM_WEIGHTS.get(issue.issue_type, 0)
        issue.score_points = round(weight * issue.confidence, 2)


def digital_score(result: ScanResult) -> float:
    """Зрелость digital-инфраструктуры компании (ТЗ §27). Сумма весов = 100."""
    w = DIGITAL_WEIGHTS
    forms = result.unique_forms or []
    systems = set((result.analytics or {}).get("systems") or [])

    score = 0.0
    if result.pages_scanned >= 2:
        score += w["full_site"]
    if result.catalog_detected:
        score += w["catalog"]
    if result.catalog_size in _LARGE_CATALOG_SIZES:
        score += w["many_product_pages"]
    if _METRIKA in systems:
        score += w["yandex_metrika"]
    if systems - {_METRIKA}:
        score += w["other_analytics"]
    if forms:
        score += w["has_forms"]
    if any(f["form_type"] == "CALLBACK" for f in forms):
        score += w["has_callback"]
    if any(f["form_type"] == "REQUEST_QUOTE" for f in forms):
        score += w["has_quote_forms"]
    if result.messengers:
        score += w["has_messengers"]
    if (result.analytics or {}).get("ads_detected"):
        score += w["has_ads"]
    if _has_multiple_branches(result):
        score += w["multiple_branches"]
    if result.catalog_has_filters or any(f["form_type"] == "CALCULATOR" for f in forms):
        score += w["complex_mechanics"]

    return round(min(score, SCORE_CAP), 2)


def _has_multiple_branches(result: ScanResult) -> bool:
    """Грубый прокси «есть несколько филиалов» (ТЗ §27): разные телефонные
    коды городов среди номеров сайта. Не факт, а эвристика — сколько-нибудь
    надёжного способа определить филиалы за 12 страниц у MVP нет.
    """
    return len(_phone_area_codes(result)) >= 2


def _phone_area_codes(result: ScanResult) -> set[str]:
    # российский номер после normalize_phone: 7 + код города (3 цифры) + номер
    return {phone[1:4] for phone in (result.unique_phones or []) if len(phone) == 11}


def problem_score(issues: list[Issue]) -> float:
    """Сумма score_points, ограниченная сверху (ТЗ §28)."""
    return round(min(SCORE_CAP, sum(issue.score_points for issue in issues)), 2)


def lead_score(company_value: float | None, digital: float, problem: float) -> float:
    """Company Value × 0.35 + Digital × 0.20 + Problem × 0.45 (ТЗ §31).

    Компания без company_value_score не должна получать нулевой вклад этой
    составляющей молча — но входные данные по ТЗ §6 всегда несут этот скор,
    поэтому отсутствие значения — редкий крайний случай (например, битый CSV),
    и вклад в этом случае честно считается нулевым, а не додумывается.
    """
    value = company_value if company_value is not None else 0.0
    return round(
        value * LEAD_WEIGHTS["company_value"]
        + digital * LEAD_WEIGHTS["digital"]
        + problem * LEAD_WEIGHTS["problem"],
        2,
    )
