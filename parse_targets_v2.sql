-- ICP-based shortlist: equipment makers, financially qualified, in МСП, 10-250 emp, established
DROP TABLE IF EXISTS parse_targets;
CREATE TABLE parse_targets (
    rank        smallint PRIMARY KEY,
    inn         varchar(10) NOT NULL,
    name        text NOT NULL,
    rev_mln     numeric,
    profit_mln  numeric,
    margin_pct  numeric,
    employees   integer,
    okved       varchar(10),
    activity    text,
    region      text,
    website     text,
    website_ok  boolean
);
INSERT INTO parse_targets VALUES
(1,'7743218271','ООО "ПК Милеста"',            1969,679,34.5,164,'25.29','Ёмкости, резервуары, баки из нержавеющей стали; заводы под ключ','Москва',       'milesta.ru',    true),
(2,'7448092141','ООО "ЭлМетро Групп"',          1866,713,38.2,208,'26.51.5','Контрольно-измерительные приборы, расходомеры, метрология','Челябинск',        'elmetro.ru',    true),
(3,'7718663381','ООО "Навтелеком"',             1678,693,41.3, 37,'26.51.2','ГЛОНАСС/GPS-терминалы и телематика для мониторинга транспорта','Москва',        'navtelecom.ru', true),
(4,'5047004056','АО "Кронт-М"',                 1646,653,39.7,174,'26.60.1','Медицинское оборудование (облучатели-рециркуляторы, мебель)','Московская обл.',   'kront.com',     true),
(5,'1657024909','ООО "Эндомедиум +"',           1557,668,42.9, 69,'26.60.4','Эндохирургическое оборудование и инструменты','Татарстан',                     'endomedium.ru', true);
TABLE parse_targets;
