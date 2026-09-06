#!/usr/bin/env python3
"""
Стриминговый парсер единого реестра МСП (набор ФНС 7707329152-rsmp).
Читает XML прямо из ZIP (архив ~21 ГБ в распаковке — не распаковываем).
Печатает TSV в stdout только по ЮРЛИЦАМ (ОргВклМСП):

  inn  name_full  name_short  ogrn  region_code  region
  okved_main  okved_main_name  okved_add(csv)
  category  vid  is_new  employees  date_incl  date_sost

Дальше поток заливается в PostgreSQL через psql \\copy.
Зависимостей нет (stdlib).
"""
import sys
import zipfile
import xml.etree.ElementTree as ET


def ln(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def clean(s):
    if not s:
        return ""
    return s.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()


def iso(d: str) -> str:
    # ДД.ММ.ГГГГ -> ГГГГ-ММ-ДД ; пусто если не то
    if d and len(d) == 10 and d[2] == "." and d[5] == ".":
        return f"{d[6:]}-{d[3:5]}-{d[0:2]}"
    return ""


def main(zip_path: str) -> None:
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        xmls = [i for i in z.infolist() if i.filename.lower().endswith(".xml")]
        print(f"XML files: {len(xmls)}", file=sys.stderr)

        for idx, item in enumerate(xmls, 1):
            if idx % 200 == 0:
                print(f"  {idx}/{len(xmls)} files, {total:,} ЮЛ rows",
                      file=sys.stderr)
            with z.open(item) as stream:
                for _, elem in ET.iterparse(stream, events=("end",)):
                    if ln(elem.tag) != "Документ":
                        continue

                    org = elem.find("ОргВклМСП")
                    if org is None:               # это ИП / КФХ — пропускаем
                        elem.clear()
                        continue

                    inn = org.attrib.get("ИННЮЛ", "")
                    if not inn:
                        elem.clear()
                        continue
                    name_full = clean(org.attrib.get("НаимОрг"))
                    name_short = clean(org.attrib.get("НаимОргСокр"))
                    ogrn = org.attrib.get("ОГРН", "")

                    region_code = region = ""
                    mn = elem.find("СведМН")
                    if mn is not None:
                        region_code = mn.attrib.get("КодРегион", "")
                        r = mn.find("Регион")
                        if r is not None:
                            region = clean(
                                (r.attrib.get("Наим", "") + " "
                                 + r.attrib.get("Тип", "")).strip())

                    okved_main = okved_main_name = ""
                    okved_add = []
                    # заявительного типа приоритетнее; если пусто — отчётного
                    for holder_tag in ("СвОКВЭД", "СвОКВЭДотч"):
                        h = elem.find(holder_tag)
                        if h is None:
                            continue
                        osn = h.find("СвОКВЭДОсн")
                        if osn is not None and not okved_main:
                            okved_main = osn.attrib.get("КодОКВЭД", "")
                            okved_main_name = clean(osn.attrib.get("НаимОКВЭД"))
                        for dop in h.findall("СвОКВЭДДоп"):
                            c = dop.attrib.get("КодОКВЭД", "")
                            if c:
                                okved_add.append(c)
                        if okved_main:
                            break

                    a = elem.attrib
                    row = [
                        inn,
                        name_full,
                        name_short,
                        ogrn,
                        region_code,
                        region,
                        okved_main,
                        okved_main_name,
                        ",".join(dict.fromkeys(okved_add)),   # uniq, order kept
                        a.get("КатСубМСП", ""),
                        a.get("ВидСубМСП", ""),
                        "1" if a.get("ПризНовМСП") == "1" else "0",
                        a.get("ССЧР", ""),
                        iso(a.get("ДатаВклМСП", "")),
                        iso(a.get("ДатаСост", "")),
                    ]
                    sys.stdout.write("\t".join(row) + "\n")
                    total += 1
                    elem.clear()

    print(f"TOTAL ЮЛ rows: {total:,}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
