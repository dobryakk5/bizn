"""Импорт CSV и его проверки (ТЗ §45)."""
from sqlalchemy import select

from app.importer import import_csv
from app.models import Company

HEADER = "company_name,inn,url,industry,company_value_score\n"


async def test_import_valid_rows(session) -> None:
    content = (
        HEADER
        + "ООО ПромНасос,7700000001,https://promnasos.ru,industrial_pumps,91\n"
        + "ООО СтанкоМир,7700000002,stankomir.ru,machine_tools,84\n"
    ).encode()

    report = await import_csv(session, content)

    assert report.created == 2
    assert not report.errors
    companies = list((await session.execute(select(Company).order_by(Company.id))).scalars())
    assert [c.domain for c in companies] == ["promnasos.ru", "stankomir.ru"]
    # схема добавляется к голому домену
    assert companies[1].url == "https://stankomir.ru"


async def test_import_rejects_bad_url_and_score(session) -> None:
    content = (
        HEADER
        + "ООО Кривой,7700000003,not a url,pumps,70\n"
        + "ООО Скор,7700000004,https://a.ru,pumps,150\n"
        + "ООО Текст,7700000005,https://b.ru,pumps,высокий\n"
    ).encode()

    report = await import_csv(session, content)

    assert report.created == 0
    assert len(report.errors) == 3
    assert "URL" in report.errors[0].reason
    assert "0-100" in report.errors[1].reason


async def test_import_skips_duplicate_domains(session) -> None:
    """Дубль ловится и внутри файла, и против уже загруженного (ТЗ §45)."""
    first = (HEADER + "ООО А,1,https://promnasos.ru,pumps,90\n").encode()
    await import_csv(session, first)

    second = (
        HEADER
        + "ООО А дубль,1,https://www.promnasos.ru/about,pumps,90\n"
        + "ООО Б,2,https://new.ru,pumps,80\n"
        + "ООО Б дубль,2,https://new.ru,pumps,80\n"
    ).encode()
    report = await import_csv(session, second)

    assert report.created == 1
    assert report.skipped_duplicates == 2


async def test_import_accepts_cp1251(session) -> None:
    """CSV из Excel часто приходит в cp1251."""
    content = (HEADER + "ООО Кириллица,7700000009,https://cyr.ru,pumps,55\n").encode("cp1251")

    report = await import_csv(session, content)

    assert report.created == 1
    company = (await session.execute(select(Company))).scalar_one()
    assert company.company_name == "ООО Кириллица"


async def test_import_requires_mandatory_columns(session) -> None:
    report = await import_csv(session, b"name,site\nfoo,bar\n")

    assert report.created == 0
    assert "company_name" in report.errors[0].reason


async def test_import_accepts_optional_emails(session) -> None:
    content = (
        "company_name,url,email\n"
        "ООО Почта,https://mail-company.ru,Sales@Mail-Company.ru;info@mail-company.ru\n"
    ).encode()

    report = await import_csv(session, content)

    assert report.created == 1
    company = (await session.execute(select(Company))).scalar_one()
    assert company.email_addresses == ["info@mail-company.ru", "sales@mail-company.ru"]
