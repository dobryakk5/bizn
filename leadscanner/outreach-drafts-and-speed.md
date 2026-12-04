# Письма компаниям и отчёт по скорости

## Мельинвест · Юрий Тихонов

**Кому** — `sb_tikhonov@melinvest.ru`  
**Тема** — Риск потери запросов на оборудование из каталога

Юрий, добрый день!

При повторной проверке [каталога Мельинвест](https://melinvest.ru/catalog/) браузер снова показал ошибку `Minified React error #418`. На странице есть форма запроса на оборудование. Если из-за ошибки форма не открывается или не отправляется, покупатель может уйти, а отдел продаж так и не получит запрос на цену.

При замере [страница зерносушилок](https://melinvest.ru/catalog/zernosushilka/) полностью загрузилась за 28,7 с. За это время покупатель может закрыть страницу, не успев выбрать модель и запросить цену.

Можем проверить весь путь заявки, от открытия формы до получения запроса отделом продаж. Если найдём сбой, поможем исправить его и повторим проверку.

Прислать список страниц, с которых стоит начать?

## Рэдвент · Михаил Воробьёв

**Кому** — `zakaz@redvent.ru` (общий адрес заказов)  
**Тема** — Запрос на расчёт может не дойти до менеджера

Михаил, добрый день!

При повторной проверке [страницы скрытых решёток и диффузоров](https://redvent.ru/catalog/nevidimye-reshetki-i-diffuzory/) браузер снова показал ошибку `Cannot read properties of undefined (reading 'prototype')`. Если она затрагивает форму, заказчик, который уже выбрал изделие и хочет получить расчёт, может так и не отправить запрос и обратиться к другому поставщику.

На этой же странице браузер обработал основную разметку за 4,88 с. Пока страница открывается, посетитель может вернуться к поиску, так и не дойдя до запроса расчёта.

Можем выяснить, мешает ли ошибка открыть или отправить форму. Если подтвердится сбой, поможем его исправить и проверим, что тестовый запрос доходит до менеджера.

Прислать детали для разработчика?

## Аванпост · Денис Левин

**Кому** — `info@avanpost.ru` (общий адрес компании)  
**Тема** — Заявки на Avanpost MFA могут не учитываться в Метрике

Денис, добрый день!

При повторной проверке [страницы Avanpost MFA](https://www.avanpost.ru/products/avanpost-mfa) и главной страницы браузер снова показал ошибку `yaCounter92069194 is not defined`. Если из-за неё Метрика пропускает отправки форм, реклама может выглядеть менее эффективной, чем есть на самом деле. Тогда есть риск сократить бюджет кампании, которая приводит клиентов.

При замере [главная страница Avanpost](https://www.avanpost.ru/) полностью загрузилась за 15,55 с. Из-за долгой загрузки посетитель может уйти ещё до перехода на страницу продукта или запроса демо.

Можем сверить, появляется ли тестовая заявка в CRM и засчитывается ли цель в Метрике. Если цель пропускается, поможем исправить её настройку и проверим результат.

Прислать две страницы, с которых стоит начать проверку?

## Отчёт по скорости

Данные из сканов Lead Scanner №219–221. В таблице — время до события `load` в секундах. Для восьми страниц, где `load` не записан, указано время до `DOMContentLoaded` с пометкой **DOM**. Эти значения отражают готовность структуры страницы. Загрузка остальных ресурсов могла занять больше времени.

| Страница | Время загрузки, с |
| --- | ---: |
| [Мельинвест · `/catalog/zernosushilka/`](https://melinvest.ru/catalog/zernosushilka/) | 28,689 |
| [Аванпост · главная](https://www.avanpost.ru/) | 15,547 |
| [Аванпост · `/products/avanpost-usso`](https://www.avanpost.ru/products/avanpost-usso) | 10,219 |
| [Мельинвест · `/catalog/oborudovanie-dlya-maslozhirovoy-promyshlennosti/`](https://melinvest.ru/catalog/oborudovanie-dlya-maslozhirovoy-promyshlennosti/) | 8,41 |
| [Мельинвест · `/catalog/oborudovanie-dlja-proizvodstva-kombikorma/`](https://melinvest.ru/catalog/oborudovanie-dlja-proizvodstva-kombikorma/) | 7,568 |
| [Мельинвест · `/catalog/melnichnoe-oborudovanie/`](https://melinvest.ru/catalog/melnichnoe-oborudovanie/) | 7,128 |
| [Аванпост · `/products/avanpost-identity-cloud`](https://www.avanpost.ru/products/avanpost-identity-cloud) | 6,85 |
| [Мельинвест · `/catalog/silosy-dlja-hranenija-zerna/`](https://melinvest.ru/catalog/silosy-dlja-hranenija-zerna/) | 6,716 |
| [Мельинвест · `/catalog/zernoochistitelnoe-oborudovanie/`](https://melinvest.ru/catalog/zernoochistitelnoe-oborudovanie/) | 6,704 |
| [Мельинвест · `/catalog/transportirovka-zerna/`](https://melinvest.ru/catalog/transportirovka-zerna/) | 6,584 |
| [Аванпост · `/products`](https://www.avanpost.ru/products) | 6,016 |
| [Аванпост · `/products/avanpost-idm`](https://www.avanpost.ru/products/avanpost-idm) | 6,005 |
| [Рэдвент · `/catalog/lineynye-reshetki/diffuzor-shchelevoy-lineynyy-red_adl/`](https://redvent.ru/catalog/lineynye-reshetki/diffuzor-shchelevoy-lineynyy-red_adl/) | 5,332 |
| [Аванпост · `/products/avanpost-pam`](https://www.avanpost.ru/products/avanpost-pam) | 5,292 |
| [Аванпост · `/products/avanpost-pki`](https://www.avanpost.ru/products/avanpost-pki) | 5,246 |
| [Аванпост · `/products/avanpost-ca`](https://www.avanpost.ru/products/avanpost-ca) | 4,968 |
| [Рэдвент · `/catalog/nevidimye-reshetki-i-diffuzory/`](https://redvent.ru/catalog/nevidimye-reshetki-i-diffuzory/) | 4,881 (DOM) |
| [Аванпост · `/products/avanpost-mfa`](https://www.avanpost.ru/products/avanpost-mfa) | 4,655 |
| [Аванпост · `/products/avanpost-dc`](https://www.avanpost.ru/products/avanpost-dc) | 4,649 |
| [Аванпост · `/products/avanpost-ds`](https://www.avanpost.ru/products/avanpost-ds) | 4,499 |
| [Мельинвест · главная](https://melinvest.ru/) | 4,375 |
| [Рэдвент · главная](https://redvent.ru/) | 4,144 (DOM) |
| [Рэдвент · `/catalog/reshetki-dlya-natyazhnykh-potolkov/`](https://redvent.ru/catalog/reshetki-dlya-natyazhnykh-potolkov/) | 4,118 (DOM) |
| [Мельинвест · `/catalog/`](https://melinvest.ru/catalog/) | 3,808 |
| [Мельинвест · `/catalog/oborudovanie-dlya-krupyanoy-promyshlennosti/`](https://melinvest.ru/catalog/oborudovanie-dlya-krupyanoy-promyshlennosti/) | 3,447 |
| [Аванпост · `/products/avanpost-fam`](https://www.avanpost.ru/products/avanpost-fam) | 3,384 |
| [Рэдвент · `/catalog/shchelevye-diffuzory/dvukhshchelevoy-diffuzor-skrytogo-montazha-ritech-hs4d100/`](https://redvent.ru/catalog/shchelevye-diffuzory/dvukhshchelevoy-diffuzor-skrytogo-montazha-ritech-hs4d100/) | 3,29 (DOM) |
| [Рэдвент · `/catalog/elektroprivody/elektroprivod-dlya-klapanov-lufberg/`](https://redvent.ru/catalog/elektroprivody/elektroprivod-dlya-klapanov-lufberg/) | 3,116 |
| [Рэдвент · `/catalog/lineynye-reshetki/shchelevye-diffuzory-red_luk_max/`](https://redvent.ru/catalog/lineynye-reshetki/shchelevye-diffuzory-red_luk_max/) | 3,091 (DOM) |
| [Рэдвент · `/catalog/alyuminievye-ventilyatsionnye-reshetki/`](https://redvent.ru/catalog/alyuminievye-ventilyatsionnye-reshetki/) | 2,924 |
| [Рэдвент · `/catalog/`](https://redvent.ru/catalog/) | 2,735 (DOM) |
| [Рэдвент · `/catalog/reshetki-iz-otsinkovannoy-stali/`](https://redvent.ru/catalog/reshetki-iz-otsinkovannoy-stali/) | 2,721 |
| [Рэдвент · `/catalog/shchelevye-diffuzory/reshetka-vytyazhnaya-shchelevaya-red_adl_s/`](https://redvent.ru/catalog/shchelevye-diffuzory/reshetka-vytyazhnaya-shchelevaya-red_adl_s/) | 2,469 (DOM) |
| [Рэдвент · `/catalog/shchelevye-diffuzory/skrytyy-shchelevoy-diffuzor-madel-look/`](https://redvent.ru/catalog/shchelevye-diffuzory/skrytyy-shchelevoy-diffuzor-madel-look/) | 2,34 (DOM) |

### Чем это грозит

**22 из 34 страниц** превысили хотя бы один порог скорости по исходным замерам. У Мельинвеста — 7 из 10, у Рэдвента — 6 из 12, у Аванпоста — 9 из 12. При долгой загрузке посетитель может уйти до просмотра товара или открытия формы. Тогда потенциальный запрос на цену, расчёт или демо так и не попадёт в продажи. Замеры показывают риск потери заявок. Сколько заявок потеряно, по этим данным определить нельзя.
