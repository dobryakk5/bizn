"""Все веса и пороги скоринга — в одном месте (ТЗ §65).

Не хардкодить веса по коду сканера: после пилота их придётся менять по
результатам ручной проверки (ТЗ §69, этап 6), и это не должно требовать
трогать сам сканер. Версия конфигурации пишется в каждый scan_run как
scoring_version (ТЗ §66) — при правке весов её нужно поднять.
"""

# --- Digital Score (ТЗ §27) -------------------------------------------------
# Сумма весов = 100, поэтому итог не нуждается в нормализации — только в
# ограничении сверху на случай будущих правок весов.
DIGITAL_WEIGHTS: dict[str, float] = {
    "full_site": 10,
    "catalog": 15,
    "many_product_pages": 10,
    "yandex_metrika": 10,
    "other_analytics": 5,
    "has_callback": 5,
    "has_forms": 10,
    "has_quote_forms": 10,
    "has_messengers": 5,
    "has_ads": 10,
    "multiple_branches": 5,
    "complex_mechanics": 5,
}

# --- Problem Score (ТЗ §28) --------------------------------------------------
# Вес * confidence находки = score_points (ТЗ §30: находка, в которой сканер
# не уверен, не должна стоить столько же, сколько доказанный факт).
# Итоговый Problem Score = min(100, сумма score_points) — ограничение в scoring.py.
PROBLEM_WEIGHTS: dict[str, float] = {
    # прямой урон конверсии — максимальные веса из ТЗ §28
    "FORM_LIKELY_BROKEN": 35,  # сетевая ошибка бьёт точно в action самой формы
    "CRITICAL_JS_FORM": 30,
    "FORM_API_5XX": 30,
    "ATTRIBUTION_HIGH_RISK": 20,
    "CONVERSION_TRACKING_RISK": 20,
    # риск, но мягче однозначного HIGH_RISK — атрибуция подтверждена не была,
    # но и доказательств потери нет (ТЗ §21)
    "ATTRIBUTION_MEDIUM_RISK": 8,
    # ошибки API/сети вне явного action формы — по-прежнему релевантны для
    # заявок, диапазон 5-15 из ТЗ §28
    "FORM_API_4XX": 15,
    "NETWORK_5XX": 15,
    "NETWORK_4XX": 8,
    "REQUEST_FAILED": 8,
    # JS-ошибки не рядом с формой — тот же диапазон 5-15
    "CRITICAL_JS": 12,
    "JS_WARNINGS": 5,
    # задел на mobile.py (ТЗ §53) — детектор ещё не реализован, вес не
    # начисляется, пока issue этого типа никто не создаёт
    "MOBILE_CRITICAL": 15,
    "MIXED_CONTENT": 5,
    "PHONE_NOT_CLICKABLE": 6,
    "CERT_ERROR": 5,
    "NO_HTTPS": 3,
    "NO_HTTP_REDIRECT": 2,
    # чисто информационные факты — не проблема сама по себе (ТЗ §55)
    "NO_FORMS_FOUND": 0,
    "DOMAIN_REDIRECT": 0,
}

# --- Lead Score (ТЗ §31) -----------------------------------------------------
LEAD_WEIGHTS: dict[str, float] = {
    "company_value": 0.35,
    "digital": 0.20,
    "problem": 0.45,
}

SCORE_CAP = 100.0
