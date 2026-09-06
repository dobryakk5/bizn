CREATE TABLE IF NOT EXISTS parse_targets (
    rank         smallint PRIMARY KEY,
    inn          varchar(10) NOT NULL,
    company_name text NOT NULL,
    income_mln   numeric,
    profit_mln   numeric,
    margin_pct   numeric,
    website      text,
    website_status text
);
TRUNCATE parse_targets;
INSERT INTO parse_targets VALUES
(1,'7801202516','ООО "Гостиничный комплекс "Прибалтийская"',1981.9,688.3,34.7,'cosmosgroup.ru','operates Cosmos Saint-Petersburg Pribaltiyskaya Hotel; chain/brand site, no standalone corp site'),
(2,'7810566781','ООО "АЙПИ-Техникс"',1961.1,686.2,35.0,NULL,'no public website found - B2B electronics wholesale, SPb'),
(3,'2815015122','ООО "Александровская 1"',1965.6,681.1,34.7,NULL,'no website found - gold mining artel, Zeya, Amur oblast'),
(4,'5047249923','НАО "Авиа Групп"',1993.1,678.7,34.0,'agroup-aero.ru','A-Group FBO / business-aviation Terminal A at SVO and LED; redirect from a-group.aero'),
(5,'7743218271','ООО "ПК Милеста"',1969.1,678.5,34.5,'milesta.ru','confirmed active corporate site - stainless-steel tanks and process equipment');
TABLE parse_targets;
