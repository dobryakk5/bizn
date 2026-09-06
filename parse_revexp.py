#!/usr/bin/env python3
"""
Читает ZIP с набором ФНС "Доходы и расходы организаций" и печатает TSV в stdout:
    inn <TAB> year <TAB> company_name <TAB> income <TAB> expenses

Год берётся из атрибута ДатаСост (например 31.12.2025 -> 2025).
Зависимостей нет. Дальше поток заливается в PostgreSQL через psql \copy.
"""
import sys
import zipfile
import xml.etree.ElementTree as ET


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def clean(s: str) -> str:
    # в TSV не должно быть табов/переводов строк
    return s.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()


def main(zip_path: str) -> None:
    total = 0
    with zipfile.ZipFile(zip_path) as archive:
        xml_files = [i for i in archive.infolist()
                     if i.filename.lower().endswith(".xml")]
        print(f"XML files: {len(xml_files)}", file=sys.stderr)

        for idx, item in enumerate(xml_files, 1):
            if idx % 200 == 0:
                print(f"  {idx}/{len(xml_files)} files, {total:,} rows",
                      file=sys.stderr)
            with archive.open(item) as stream:
                for event, elem in ET.iterparse(stream, events=("end",)):
                    if local_name(elem.tag) != "Документ":
                        continue

                    data_sost = elem.attrib.get("ДатаСост", "")
                    year = data_sost[-4:] if len(data_sost) == 10 else ""

                    taxpayer = finance = None
                    for child in elem:
                        t = local_name(child.tag)
                        if t == "СведНП":
                            taxpayer = child
                        elif t == "СведДохРасх":
                            finance = child

                    if taxpayer is not None and finance is not None and year:
                        inn = taxpayer.attrib.get("ИННЮЛ", "")
                        name = clean(taxpayer.attrib.get("НаимОрг", ""))
                        income = finance.attrib.get("СумДоход", "")
                        expenses = finance.attrib.get("СумРасход", "")
                        if inn and name:
                            sys.stdout.write(
                                f"{inn}\t{year}\t{name}\t{income}\t{expenses}\n")
                            total += 1

                    elem.clear()

    print(f"TOTAL rows: {total:,}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
