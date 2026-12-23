BEGIN TRANSACTION;
CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
INSERT INTO "setting" VALUES('base','urn:data-atlas:27950c9e-dc98-4891-9df0-6db306e02229:');
INSERT INTO "setting" VALUES('projection','terms-5');
CREATE TABLE counter (prefix TEXT PRIMARY KEY, last INTEGER NOT NULL) STRICT;
INSERT INTO "counter" VALUES('P',7);
INSERT INTO "counter" VALUES('R',2);
INSERT INTO "counter" VALUES('S',15);
INSERT INTO "counter" VALUES('Q',8);
CREATE TABLE entity (id TEXT PRIMARY KEY) STRICT;
INSERT INTO "entity" VALUES('P1');
INSERT INTO "entity" VALUES('P2');
INSERT INTO "entity" VALUES('P3');
INSERT INTO "entity" VALUES('P4');
INSERT INTO "entity" VALUES('P5');
INSERT INTO "entity" VALUES('P6');
INSERT INTO "entity" VALUES('P7');
INSERT INTO "entity" VALUES('Q1');
INSERT INTO "entity" VALUES('Q2');
INSERT INTO "entity" VALUES('Q3');
INSERT INTO "entity" VALUES('Q4');
INSERT INTO "entity" VALUES('Q5');
INSERT INTO "entity" VALUES('Q6');
INSERT INTO "entity" VALUES('Q7');
INSERT INTO "entity" VALUES('Q8');
CREATE TABLE reference (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        material TEXT NOT NULL,
        UNIQUE (agent, material)
    ) STRICT;
INSERT INTO "reference" VALUES('R1','{"kind":"SoftwareAgent","name":"data-atlas"}','file:///old/location');
INSERT INTO "reference" VALUES('R2','{"kind":"SoftwareAgent","name":"model"}','file:///old/location/a.sql');
CREATE TABLE change (
        number INTEGER PRIMARY KEY AUTOINCREMENT,
        entity TEXT NOT NULL REFERENCES entity (id),
        seq INTEGER NOT NULL,
        agent TEXT NOT NULL,
        at TEXT NOT NULL,
        body TEXT NOT NULL,
        UNIQUE (entity, seq)
    ) STRICT;
INSERT INTO "change" VALUES(1,'P1',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"instance of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(2,'P2',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"subclass of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(3,'P3',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"part of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(4,'P4',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"path","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(5,'P5',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"content hash","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(6,'P6',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"location","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(7,'P7',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"inventory reason","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(8,'Q1',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"file","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(9,'Q2',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.147353+00:00','{"label":"directory","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(10,'Q3',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.154961+00:00','{"label":"/old/location","set_label":true,"description":"directory in the inventory","set_description":true,"aliases_added":["location"],"aliases_removed":[],"redirect":null,"added":[{"id":"S1","subject":"Q3","property":"P1","value":{"type":"entity","id":"Q2"},"references":["R1"]},{"id":"S2","subject":"Q3","property":"P6","value":{"type":"string","value":"file:///old/location"},"references":["R1"]}],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(11,'Q4',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.154961+00:00','{"label":"/old/location/a.sql","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["a.sql"],"aliases_removed":[],"redirect":null,"added":[{"id":"S3","subject":"Q4","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S4","subject":"Q4","property":"P4","value":{"type":"string","value":"a.sql"},"references":["R1"]},{"id":"S5","subject":"Q4","property":"P5","value":{"type":"string","value":"82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b"},"references":["R1"]},{"id":"S6","subject":"Q4","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(12,'Q5',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.154961+00:00','{"label":"/old/location/b.sql","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["b.sql"],"aliases_removed":[],"redirect":null,"added":[{"id":"S7","subject":"Q5","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S8","subject":"Q5","property":"P4","value":{"type":"string","value":"b.sql"},"references":["R1"]},{"id":"S9","subject":"Q5","property":"P5","value":{"type":"string","value":"8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9"},"references":["R1"]},{"id":"S10","subject":"Q5","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(13,'Q6',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T19:02:41.154961+00:00','{"label":"/old/location/c.bin","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["c.bin"],"aliases_removed":[],"redirect":null,"added":[{"id":"S11","subject":"Q6","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S12","subject":"Q6","property":"P4","value":{"type":"string","value":"c.bin"},"references":["R1"]},{"id":"S13","subject":"Q6","property":"P5","value":{"type":"string","value":"06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8"},"references":["R1"]},{"id":"S14","subject":"Q6","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(14,'Q4',2,'{"kind":"SoftwareAgent","name":"model"}','2026-12-23T19:02:41.293515+00:00','{"label":null,"set_label":false,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[{"id":"S15","subject":"Q4","property":"P7","value":{"type":"string","value":"source"},"references":["R2"]}],"removed":[],"mentions_added":[],"mentions_removed":[]}');
INSERT INTO "change" VALUES(15,'Q7',1,'{"kind":"SoftwareAgent","name":"model"}','2026-12-23T19:02:41.315009+00:00','{"label":"ledger","set_label":true,"description":"a database table","set_description":true,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[1],"mentions_removed":[]}');
INSERT INTO "change" VALUES(16,'Q8',1,'{"kind":"SoftwareAgent","name":"model"}','2026-12-23T19:02:41.335052+00:00','{"label":"orders","set_label":true,"description":"a database table","set_description":true,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[2],"mentions_removed":[]}');
CREATE TABLE current (
        statement TEXT PRIMARY KEY,
        subject TEXT NOT NULL,
        property TEXT NOT NULL,
        value_type TEXT NOT NULL,
        value TEXT NOT NULL
    ) STRICT;
INSERT INTO "current" VALUES('S1','Q3','P1','entity','Q2');
INSERT INTO "current" VALUES('S2','Q3','P6','string','file:///old/location');
INSERT INTO "current" VALUES('S3','Q4','P1','entity','Q1');
INSERT INTO "current" VALUES('S4','Q4','P4','string','a.sql');
INSERT INTO "current" VALUES('S5','Q4','P5','string','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b');
INSERT INTO "current" VALUES('S6','Q4','P3','entity','Q3');
INSERT INTO "current" VALUES('S7','Q5','P1','entity','Q1');
INSERT INTO "current" VALUES('S8','Q5','P4','string','b.sql');
INSERT INTO "current" VALUES('S9','Q5','P5','string','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9');
INSERT INTO "current" VALUES('S10','Q5','P3','entity','Q3');
INSERT INTO "current" VALUES('S11','Q6','P1','entity','Q1');
INSERT INTO "current" VALUES('S12','Q6','P4','string','c.bin');
INSERT INTO "current" VALUES('S13','Q6','P5','string','06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8');
INSERT INTO "current" VALUES('S14','Q6','P3','entity','Q3');
INSERT INTO "current" VALUES('S15','Q4','P7','string','source');
CREATE TABLE current_reference (
        statement TEXT NOT NULL,
        reference TEXT NOT NULL,
        PRIMARY KEY (statement, reference)
    ) STRICT;
INSERT INTO "current_reference" VALUES('S1','R1');
INSERT INTO "current_reference" VALUES('S2','R1');
INSERT INTO "current_reference" VALUES('S3','R1');
INSERT INTO "current_reference" VALUES('S4','R1');
INSERT INTO "current_reference" VALUES('S5','R1');
INSERT INTO "current_reference" VALUES('S6','R1');
INSERT INTO "current_reference" VALUES('S7','R1');
INSERT INTO "current_reference" VALUES('S8','R1');
INSERT INTO "current_reference" VALUES('S9','R1');
INSERT INTO "current_reference" VALUES('S10','R1');
INSERT INTO "current_reference" VALUES('S11','R1');
INSERT INTO "current_reference" VALUES('S12','R1');
INSERT INTO "current_reference" VALUES('S13','R1');
INSERT INTO "current_reference" VALUES('S14','R1');
INSERT INTO "current_reference" VALUES('S15','R2');
CREATE TABLE history (
        statement TEXT PRIMARY KEY,
        body TEXT NOT NULL,
        subject TEXT NOT NULL,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER
    ) STRICT;
INSERT INTO "history" VALUES('S1','{"id":"S1","subject":"Q3","property":"P1","value":{"type":"entity","id":"Q2"},"references":["R1"]}','Q3',1,NULL);
INSERT INTO "history" VALUES('S2','{"id":"S2","subject":"Q3","property":"P6","value":{"type":"string","value":"file:///old/location"},"references":["R1"]}','Q3',1,NULL);
INSERT INTO "history" VALUES('S3','{"id":"S3","subject":"Q4","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]}','Q4',1,NULL);
INSERT INTO "history" VALUES('S4','{"id":"S4","subject":"Q4","property":"P4","value":{"type":"string","value":"a.sql"},"references":["R1"]}','Q4',1,NULL);
INSERT INTO "history" VALUES('S5','{"id":"S5","subject":"Q4","property":"P5","value":{"type":"string","value":"82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b"},"references":["R1"]}','Q4',1,NULL);
INSERT INTO "history" VALUES('S6','{"id":"S6","subject":"Q4","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}','Q4',1,NULL);
INSERT INTO "history" VALUES('S7','{"id":"S7","subject":"Q5","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]}','Q5',1,NULL);
INSERT INTO "history" VALUES('S8','{"id":"S8","subject":"Q5","property":"P4","value":{"type":"string","value":"b.sql"},"references":["R1"]}','Q5',1,NULL);
INSERT INTO "history" VALUES('S9','{"id":"S9","subject":"Q5","property":"P5","value":{"type":"string","value":"8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9"},"references":["R1"]}','Q5',1,NULL);
INSERT INTO "history" VALUES('S10','{"id":"S10","subject":"Q5","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}','Q5',1,NULL);
INSERT INTO "history" VALUES('S11','{"id":"S11","subject":"Q6","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]}','Q6',1,NULL);
INSERT INTO "history" VALUES('S12','{"id":"S12","subject":"Q6","property":"P4","value":{"type":"string","value":"c.bin"},"references":["R1"]}','Q6',1,NULL);
INSERT INTO "history" VALUES('S13','{"id":"S13","subject":"Q6","property":"P5","value":{"type":"string","value":"06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8"},"references":["R1"]}','Q6',1,NULL);
INSERT INTO "history" VALUES('S14','{"id":"S14","subject":"Q6","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}','Q6',1,NULL);
INSERT INTO "history" VALUES('S15','{"id":"S15","subject":"Q4","property":"P7","value":{"type":"string","value":"source"},"references":["R2"]}','Q4',2,NULL);
CREATE TABLE label (entity TEXT PRIMARY KEY, label TEXT NOT NULL) STRICT;
INSERT INTO "label" VALUES('P1','instance of');
INSERT INTO "label" VALUES('P2','subclass of');
INSERT INTO "label" VALUES('P3','part of');
INSERT INTO "label" VALUES('P4','path');
INSERT INTO "label" VALUES('P5','content hash');
INSERT INTO "label" VALUES('P6','location');
INSERT INTO "label" VALUES('P7','inventory reason');
INSERT INTO "label" VALUES('Q1','file');
INSERT INTO "label" VALUES('Q2','directory');
INSERT INTO "label" VALUES('Q3','/old/location');
INSERT INTO "label" VALUES('Q4','/old/location/a.sql');
INSERT INTO "label" VALUES('Q5','/old/location/b.sql');
INSERT INTO "label" VALUES('Q6','/old/location/c.bin');
INSERT INTO "label" VALUES('Q7','ledger');
INSERT INTO "label" VALUES('Q8','orders');
CREATE TABLE label_history (
        entity TEXT NOT NULL,
        label TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
INSERT INTO "label_history" VALUES('P1','instance of',1,NULL);
INSERT INTO "label_history" VALUES('P2','subclass of',1,NULL);
INSERT INTO "label_history" VALUES('P3','part of',1,NULL);
INSERT INTO "label_history" VALUES('P4','path',1,NULL);
INSERT INTO "label_history" VALUES('P5','content hash',1,NULL);
INSERT INTO "label_history" VALUES('P6','location',1,NULL);
INSERT INTO "label_history" VALUES('P7','inventory reason',1,NULL);
INSERT INTO "label_history" VALUES('Q1','file',1,NULL);
INSERT INTO "label_history" VALUES('Q2','directory',1,NULL);
INSERT INTO "label_history" VALUES('Q3','/old/location',1,NULL);
INSERT INTO "label_history" VALUES('Q4','/old/location/a.sql',1,NULL);
INSERT INTO "label_history" VALUES('Q5','/old/location/b.sql',1,NULL);
INSERT INTO "label_history" VALUES('Q6','/old/location/c.bin',1,NULL);
INSERT INTO "label_history" VALUES('Q7','ledger',1,NULL);
INSERT INTO "label_history" VALUES('Q8','orders',1,NULL);
CREATE TABLE description (entity TEXT PRIMARY KEY, description TEXT NOT NULL, key TEXT NOT NULL) STRICT;
INSERT INTO "description" VALUES('Q3','directory in the inventory','directory in the inventory');
INSERT INTO "description" VALUES('Q4','file in the inventory','file in the inventory');
INSERT INTO "description" VALUES('Q5','file in the inventory','file in the inventory');
INSERT INTO "description" VALUES('Q6','file in the inventory','file in the inventory');
INSERT INTO "description" VALUES('Q7','a database table','a database table');
INSERT INTO "description" VALUES('Q8','a database table','a database table');
CREATE TABLE description_history (
        entity TEXT NOT NULL,
        description TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
INSERT INTO "description_history" VALUES('Q3','directory in the inventory',1,NULL);
INSERT INTO "description_history" VALUES('Q4','file in the inventory',1,NULL);
INSERT INTO "description_history" VALUES('Q5','file in the inventory',1,NULL);
INSERT INTO "description_history" VALUES('Q6','file in the inventory',1,NULL);
INSERT INTO "description_history" VALUES('Q7','a database table',1,NULL);
INSERT INTO "description_history" VALUES('Q8','a database table',1,NULL);
CREATE TABLE alias (entity TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY (entity, alias)) STRICT;
INSERT INTO "alias" VALUES('Q3','location');
INSERT INTO "alias" VALUES('Q4','a.sql');
INSERT INTO "alias" VALUES('Q5','b.sql');
INSERT INTO "alias" VALUES('Q6','c.bin');
CREATE TABLE redirect (entity TEXT PRIMARY KEY, target TEXT NOT NULL) STRICT;
CREATE TABLE entity_mention (annotation INTEGER PRIMARY KEY, entity TEXT NOT NULL) STRICT;
INSERT INTO "entity_mention" VALUES(1,'Q7');
INSERT INTO "entity_mention" VALUES(2,'Q8');
CREATE TABLE term (entity TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (key, entity)) STRICT;
INSERT INTO "term" VALUES('P1','instance of');
INSERT INTO "term" VALUES('P2','subclass of');
INSERT INTO "term" VALUES('P3','part of');
INSERT INTO "term" VALUES('P4','path');
INSERT INTO "term" VALUES('P5','content hash');
INSERT INTO "term" VALUES('P6','location');
INSERT INTO "term" VALUES('P7','inventory reason');
INSERT INTO "term" VALUES('Q1','file');
INSERT INTO "term" VALUES('Q2','directory');
INSERT INTO "term" VALUES('Q3','location');
INSERT INTO "term" VALUES('Q3','old location');
INSERT INTO "term" VALUES('Q4','a sql');
INSERT INTO "term" VALUES('Q4','old location a sql');
INSERT INTO "term" VALUES('Q5','b sql');
INSERT INTO "term" VALUES('Q5','old location b sql');
INSERT INTO "term" VALUES('Q6','c bin');
INSERT INTO "term" VALUES('Q6','old location c bin');
INSERT INTO "term" VALUES('Q7','ledger');
INSERT INTO "term" VALUES('Q8','orders');
CREATE TABLE term_name (
        entity TEXT NOT NULL,
        name TEXT NOT NULL,
        key TEXT NOT NULL,
        PRIMARY KEY (key, entity, name)
    ) STRICT;
INSERT INTO "term_name" VALUES('P1','instance of','instance of');
INSERT INTO "term_name" VALUES('P2','subclass of','subclass of');
INSERT INTO "term_name" VALUES('P3','part of','part of');
INSERT INTO "term_name" VALUES('P4','path','path');
INSERT INTO "term_name" VALUES('P5','content hash','content hash');
INSERT INTO "term_name" VALUES('P6','location','location');
INSERT INTO "term_name" VALUES('P7','inventory reason','inventory reason');
INSERT INTO "term_name" VALUES('Q1','file','file');
INSERT INTO "term_name" VALUES('Q2','directory','directory');
INSERT INTO "term_name" VALUES('Q3','/old/location','/old/location');
INSERT INTO "term_name" VALUES('Q3','location','location');
INSERT INTO "term_name" VALUES('Q4','/old/location/a.sql','/old/location/a.sql');
INSERT INTO "term_name" VALUES('Q4','a.sql','a.sql');
INSERT INTO "term_name" VALUES('Q5','/old/location/b.sql','/old/location/b.sql');
INSERT INTO "term_name" VALUES('Q5','b.sql','b.sql');
INSERT INTO "term_name" VALUES('Q6','/old/location/c.bin','/old/location/c.bin');
INSERT INTO "term_name" VALUES('Q6','c.bin','c.bin');
INSERT INTO "term_name" VALUES('Q7','ledger','ledger');
INSERT INTO "term_name" VALUES('Q8','orders','orders');
CREATE VIRTUAL TABLE term_words USING fts5 (entity UNINDEXED, key, tokenize = 'porter unicode61 remove_diacritics 2');
INSERT INTO "term_words" VALUES('P1','instance of');
INSERT INTO "term_words" VALUES('P2','subclass of');
INSERT INTO "term_words" VALUES('P3','part of');
INSERT INTO "term_words" VALUES('P4','path');
INSERT INTO "term_words" VALUES('P5','content hash');
INSERT INTO "term_words" VALUES('P6','location');
INSERT INTO "term_words" VALUES('P7','inventory reason');
INSERT INTO "term_words" VALUES('Q1','file');
INSERT INTO "term_words" VALUES('Q2','directory');
INSERT INTO "term_words" VALUES('Q3','location');
INSERT INTO "term_words" VALUES('Q3','old location');
INSERT INTO "term_words" VALUES('Q4','a sql');
INSERT INTO "term_words" VALUES('Q4','old location a sql');
INSERT INTO "term_words" VALUES('Q5','b sql');
INSERT INTO "term_words" VALUES('Q5','old location b sql');
INSERT INTO "term_words" VALUES('Q6','c bin');
INSERT INTO "term_words" VALUES('Q6','old location c bin');
INSERT INTO "term_words" VALUES('Q7','ledger');
INSERT INTO "term_words" VALUES('Q8','orders');
CREATE VIRTUAL TABLE term_grams USING fts5 (entity UNINDEXED, key, tokenize = 'trigram');
INSERT INTO "term_grams" VALUES('P1','instance of');
INSERT INTO "term_grams" VALUES('P2','subclass of');
INSERT INTO "term_grams" VALUES('P3','part of');
INSERT INTO "term_grams" VALUES('P4','path');
INSERT INTO "term_grams" VALUES('P5','content hash');
INSERT INTO "term_grams" VALUES('P6','location');
INSERT INTO "term_grams" VALUES('P7','inventory reason');
INSERT INTO "term_grams" VALUES('Q1','file');
INSERT INTO "term_grams" VALUES('Q2','directory');
INSERT INTO "term_grams" VALUES('Q3','location');
INSERT INTO "term_grams" VALUES('Q3','old location');
INSERT INTO "term_grams" VALUES('Q4','a sql');
INSERT INTO "term_grams" VALUES('Q4','old location a sql');
INSERT INTO "term_grams" VALUES('Q5','b sql');
INSERT INTO "term_grams" VALUES('Q5','old location b sql');
INSERT INTO "term_grams" VALUES('Q6','c bin');
INSERT INTO "term_grams" VALUES('Q6','old location c bin');
INSERT INTO "term_grams" VALUES('Q7','ledger');
INSERT INTO "term_grams" VALUES('Q8','orders');
CREATE TABLE trigram_name (
        id INTEGER PRIMARY KEY,
        entity TEXT NOT NULL,
        key TEXT NOT NULL,
        size INTEGER NOT NULL,
        UNIQUE (entity, key)
    ) STRICT;
INSERT INTO "trigram_name" VALUES(1,'P1','instance of',12);
INSERT INTO "trigram_name" VALUES(2,'P2','subclass of',12);
INSERT INTO "trigram_name" VALUES(3,'P3','part of',8);
INSERT INTO "trigram_name" VALUES(4,'P4','path',5);
INSERT INTO "trigram_name" VALUES(5,'P5','content hash',13);
INSERT INTO "trigram_name" VALUES(6,'P6','location',9);
INSERT INTO "trigram_name" VALUES(7,'P7','inventory reason',17);
INSERT INTO "trigram_name" VALUES(8,'Q1','file',5);
INSERT INTO "trigram_name" VALUES(9,'Q2','directory',10);
INSERT INTO "trigram_name" VALUES(10,'Q3','location',9);
INSERT INTO "trigram_name" VALUES(11,'Q3','old location',13);
INSERT INTO "trigram_name" VALUES(12,'Q4','a sql',6);
INSERT INTO "trigram_name" VALUES(13,'Q4','old location a sql',19);
INSERT INTO "trigram_name" VALUES(14,'Q5','b sql',6);
INSERT INTO "trigram_name" VALUES(15,'Q5','old location b sql',19);
INSERT INTO "trigram_name" VALUES(16,'Q6','c bin',6);
INSERT INTO "trigram_name" VALUES(17,'Q6','old location c bin',19);
INSERT INTO "trigram_name" VALUES(18,'Q7','ledger',7);
INSERT INTO "trigram_name" VALUES(19,'Q8','orders',7);
CREATE TABLE trigram (gram TEXT NOT NULL, name INTEGER NOT NULL, PRIMARY KEY (gram, name)) STRICT, WITHOUT ROWID;
INSERT INTO "trigram" VALUES('  a',12);
INSERT INTO "trigram" VALUES('  a',13);
INSERT INTO "trigram" VALUES('  b',14);
INSERT INTO "trigram" VALUES('  b',15);
INSERT INTO "trigram" VALUES('  b',16);
INSERT INTO "trigram" VALUES('  b',17);
INSERT INTO "trigram" VALUES('  c',5);
INSERT INTO "trigram" VALUES('  c',16);
INSERT INTO "trigram" VALUES('  c',17);
INSERT INTO "trigram" VALUES('  d',9);
INSERT INTO "trigram" VALUES('  f',8);
INSERT INTO "trigram" VALUES('  h',5);
INSERT INTO "trigram" VALUES('  i',1);
INSERT INTO "trigram" VALUES('  i',7);
INSERT INTO "trigram" VALUES('  l',6);
INSERT INTO "trigram" VALUES('  l',10);
INSERT INTO "trigram" VALUES('  l',11);
INSERT INTO "trigram" VALUES('  l',13);
INSERT INTO "trigram" VALUES('  l',15);
INSERT INTO "trigram" VALUES('  l',17);
INSERT INTO "trigram" VALUES('  l',18);
INSERT INTO "trigram" VALUES('  o',1);
INSERT INTO "trigram" VALUES('  o',2);
INSERT INTO "trigram" VALUES('  o',3);
INSERT INTO "trigram" VALUES('  o',11);
INSERT INTO "trigram" VALUES('  o',13);
INSERT INTO "trigram" VALUES('  o',15);
INSERT INTO "trigram" VALUES('  o',17);
INSERT INTO "trigram" VALUES('  o',19);
INSERT INTO "trigram" VALUES('  p',3);
INSERT INTO "trigram" VALUES('  p',4);
INSERT INTO "trigram" VALUES('  r',7);
INSERT INTO "trigram" VALUES('  s',2);
INSERT INTO "trigram" VALUES('  s',12);
INSERT INTO "trigram" VALUES('  s',13);
INSERT INTO "trigram" VALUES('  s',14);
INSERT INTO "trigram" VALUES('  s',15);
INSERT INTO "trigram" VALUES(' a ',12);
INSERT INTO "trigram" VALUES(' a ',13);
INSERT INTO "trigram" VALUES(' b ',14);
INSERT INTO "trigram" VALUES(' b ',15);
INSERT INTO "trigram" VALUES(' bi',16);
INSERT INTO "trigram" VALUES(' bi',17);
INSERT INTO "trigram" VALUES(' c ',16);
INSERT INTO "trigram" VALUES(' c ',17);
INSERT INTO "trigram" VALUES(' co',5);
INSERT INTO "trigram" VALUES(' di',9);
INSERT INTO "trigram" VALUES(' fi',8);
INSERT INTO "trigram" VALUES(' ha',5);
INSERT INTO "trigram" VALUES(' in',1);
INSERT INTO "trigram" VALUES(' in',7);
INSERT INTO "trigram" VALUES(' le',18);
INSERT INTO "trigram" VALUES(' lo',6);
INSERT INTO "trigram" VALUES(' lo',10);
INSERT INTO "trigram" VALUES(' lo',11);
INSERT INTO "trigram" VALUES(' lo',13);
INSERT INTO "trigram" VALUES(' lo',15);
INSERT INTO "trigram" VALUES(' lo',17);
INSERT INTO "trigram" VALUES(' of',1);
INSERT INTO "trigram" VALUES(' of',2);
INSERT INTO "trigram" VALUES(' of',3);
INSERT INTO "trigram" VALUES(' ol',11);
INSERT INTO "trigram" VALUES(' ol',13);
INSERT INTO "trigram" VALUES(' ol',15);
INSERT INTO "trigram" VALUES(' ol',17);
INSERT INTO "trigram" VALUES(' or',19);
INSERT INTO "trigram" VALUES(' pa',3);
INSERT INTO "trigram" VALUES(' pa',4);
INSERT INTO "trigram" VALUES(' re',7);
INSERT INTO "trigram" VALUES(' sq',12);
INSERT INTO "trigram" VALUES(' sq',13);
INSERT INTO "trigram" VALUES(' sq',14);
INSERT INTO "trigram" VALUES(' sq',15);
INSERT INTO "trigram" VALUES(' su',2);
INSERT INTO "trigram" VALUES('anc',1);
INSERT INTO "trigram" VALUES('art',3);
INSERT INTO "trigram" VALUES('ash',5);
INSERT INTO "trigram" VALUES('aso',7);
INSERT INTO "trigram" VALUES('ass',2);
INSERT INTO "trigram" VALUES('ath',4);
INSERT INTO "trigram" VALUES('ati',6);
INSERT INTO "trigram" VALUES('ati',10);
INSERT INTO "trigram" VALUES('ati',11);
INSERT INTO "trigram" VALUES('ati',13);
INSERT INTO "trigram" VALUES('ati',15);
INSERT INTO "trigram" VALUES('ati',17);
INSERT INTO "trigram" VALUES('bcl',2);
INSERT INTO "trigram" VALUES('bin',16);
INSERT INTO "trigram" VALUES('bin',17);
INSERT INTO "trigram" VALUES('cat',6);
INSERT INTO "trigram" VALUES('cat',10);
INSERT INTO "trigram" VALUES('cat',11);
INSERT INTO "trigram" VALUES('cat',13);
INSERT INTO "trigram" VALUES('cat',15);
INSERT INTO "trigram" VALUES('cat',17);
INSERT INTO "trigram" VALUES('ce ',1);
INSERT INTO "trigram" VALUES('cla',2);
INSERT INTO "trigram" VALUES('con',5);
INSERT INTO "trigram" VALUES('cto',9);
INSERT INTO "trigram" VALUES('der',19);
INSERT INTO "trigram" VALUES('dge',18);
INSERT INTO "trigram" VALUES('dir',9);
INSERT INTO "trigram" VALUES('eas',7);
INSERT INTO "trigram" VALUES('ect',9);
INSERT INTO "trigram" VALUES('edg',18);
INSERT INTO "trigram" VALUES('ent',5);
INSERT INTO "trigram" VALUES('ent',7);
INSERT INTO "trigram" VALUES('er ',18);
INSERT INTO "trigram" VALUES('ers',19);
INSERT INTO "trigram" VALUES('fil',8);
INSERT INTO "trigram" VALUES('ger',18);
INSERT INTO "trigram" VALUES('has',5);
INSERT INTO "trigram" VALUES('ile',8);
INSERT INTO "trigram" VALUES('in ',16);
INSERT INTO "trigram" VALUES('in ',17);
INSERT INTO "trigram" VALUES('ins',1);
INSERT INTO "trigram" VALUES('inv',7);
INSERT INTO "trigram" VALUES('ion',6);
INSERT INTO "trigram" VALUES('ion',10);
INSERT INTO "trigram" VALUES('ion',11);
INSERT INTO "trigram" VALUES('ion',13);
INSERT INTO "trigram" VALUES('ion',15);
INSERT INTO "trigram" VALUES('ion',17);
INSERT INTO "trigram" VALUES('ire',9);
INSERT INTO "trigram" VALUES('las',2);
INSERT INTO "trigram" VALUES('ld ',11);
INSERT INTO "trigram" VALUES('ld ',13);
INSERT INTO "trigram" VALUES('ld ',15);
INSERT INTO "trigram" VALUES('ld ',17);
INSERT INTO "trigram" VALUES('le ',8);
INSERT INTO "trigram" VALUES('led',18);
INSERT INTO "trigram" VALUES('loc',6);
INSERT INTO "trigram" VALUES('loc',10);
INSERT INTO "trigram" VALUES('loc',11);
INSERT INTO "trigram" VALUES('loc',13);
INSERT INTO "trigram" VALUES('loc',15);
INSERT INTO "trigram" VALUES('loc',17);
INSERT INTO "trigram" VALUES('nce',1);
INSERT INTO "trigram" VALUES('nst',1);
INSERT INTO "trigram" VALUES('nt ',5);
INSERT INTO "trigram" VALUES('nte',5);
INSERT INTO "trigram" VALUES('nto',7);
INSERT INTO "trigram" VALUES('nve',7);
INSERT INTO "trigram" VALUES('oca',6);
INSERT INTO "trigram" VALUES('oca',10);
INSERT INTO "trigram" VALUES('oca',11);
INSERT INTO "trigram" VALUES('oca',13);
INSERT INTO "trigram" VALUES('oca',15);
INSERT INTO "trigram" VALUES('oca',17);
INSERT INTO "trigram" VALUES('of ',1);
INSERT INTO "trigram" VALUES('of ',2);
INSERT INTO "trigram" VALUES('of ',3);
INSERT INTO "trigram" VALUES('old',11);
INSERT INTO "trigram" VALUES('old',13);
INSERT INTO "trigram" VALUES('old',15);
INSERT INTO "trigram" VALUES('old',17);
INSERT INTO "trigram" VALUES('on ',6);
INSERT INTO "trigram" VALUES('on ',7);
INSERT INTO "trigram" VALUES('on ',10);
INSERT INTO "trigram" VALUES('on ',11);
INSERT INTO "trigram" VALUES('on ',13);
INSERT INTO "trigram" VALUES('on ',15);
INSERT INTO "trigram" VALUES('on ',17);
INSERT INTO "trigram" VALUES('ont',5);
INSERT INTO "trigram" VALUES('ord',19);
INSERT INTO "trigram" VALUES('ory',7);
INSERT INTO "trigram" VALUES('ory',9);
INSERT INTO "trigram" VALUES('par',3);
INSERT INTO "trigram" VALUES('pat',4);
INSERT INTO "trigram" VALUES('ql ',12);
INSERT INTO "trigram" VALUES('ql ',13);
INSERT INTO "trigram" VALUES('ql ',14);
INSERT INTO "trigram" VALUES('ql ',15);
INSERT INTO "trigram" VALUES('rde',19);
INSERT INTO "trigram" VALUES('rea',7);
INSERT INTO "trigram" VALUES('rec',9);
INSERT INTO "trigram" VALUES('rs ',19);
INSERT INTO "trigram" VALUES('rt ',3);
INSERT INTO "trigram" VALUES('ry ',7);
INSERT INTO "trigram" VALUES('ry ',9);
INSERT INTO "trigram" VALUES('sh ',5);
INSERT INTO "trigram" VALUES('son',7);
INSERT INTO "trigram" VALUES('sql',12);
INSERT INTO "trigram" VALUES('sql',13);
INSERT INTO "trigram" VALUES('sql',14);
INSERT INTO "trigram" VALUES('sql',15);
INSERT INTO "trigram" VALUES('ss ',2);
INSERT INTO "trigram" VALUES('sta',1);
INSERT INTO "trigram" VALUES('sub',2);
INSERT INTO "trigram" VALUES('tan',1);
INSERT INTO "trigram" VALUES('ten',5);
INSERT INTO "trigram" VALUES('th ',4);
INSERT INTO "trigram" VALUES('tio',6);
INSERT INTO "trigram" VALUES('tio',10);
INSERT INTO "trigram" VALUES('tio',11);
INSERT INTO "trigram" VALUES('tio',13);
INSERT INTO "trigram" VALUES('tio',15);
INSERT INTO "trigram" VALUES('tio',17);
INSERT INTO "trigram" VALUES('tor',7);
INSERT INTO "trigram" VALUES('tor',9);
INSERT INTO "trigram" VALUES('ubc',2);
INSERT INTO "trigram" VALUES('ven',7);
CREATE TABLE listed_text (
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        text INTEGER NOT NULL CHECK (text IN (0, 1)),
        PRIMARY KEY (file, version)
    ) STRICT;
INSERT INTO "listed_text" VALUES('Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',1);
INSERT INTO "listed_text" VALUES('Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',1);
INSERT INTO "listed_text" VALUES('Q6','06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8',0);
CREATE TABLE latest_listing (location TEXT PRIMARY KEY, entries TEXT NOT NULL) STRICT;
INSERT INTO "latest_listing" VALUES('file:///old/location','["a.sql", "b.sql", "c.bin"]');
CREATE TABLE unopened (
        location TEXT NOT NULL,
        path TEXT NOT NULL,
        PRIMARY KEY (location, path)
    ) STRICT;
CREATE TABLE chunk (
        id INTEGER PRIMARY KEY,
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        start INTEGER NOT NULL,
        stop INTEGER NOT NULL,
        UNIQUE (file, version, start)
    ) STRICT;
INSERT INTO "chunk" VALUES(1,'Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',0,13);
INSERT INTO "chunk" VALUES(2,'Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',0,11);
CREATE TABLE lease (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chunk INTEGER NOT NULL REFERENCES chunk (id),
        held_until REAL NOT NULL
    ) STRICT;
INSERT INTO "lease" VALUES(1,1,1798053161.321346);
INSERT INTO "lease" VALUES(2,2,1798053161.33985);
CREATE TABLE stage_commit (
        chunk INTEGER NOT NULL REFERENCES chunk (id),
        stage TEXT NOT NULL CHECK (stage IN ('mark', 'resolve')),
        lease INTEGER NOT NULL REFERENCES lease (id),
        PRIMARY KEY (chunk, stage)
    ) STRICT;
INSERT INTO "stage_commit" VALUES(1,'mark',1);
INSERT INTO "stage_commit" VALUES(1,'resolve',1);
INSERT INTO "stage_commit" VALUES(2,'mark',2);
INSERT INTO "stage_commit" VALUES(2,'resolve',2);
CREATE TABLE annotation (
        id INTEGER PRIMARY KEY,
        file TEXT NOT NULL,
        version TEXT NOT NULL,
        start INTEGER NOT NULL,
        stop INTEGER NOT NULL,
        line INTEGER NOT NULL,
        exact TEXT NOT NULL,
        UNIQUE (file, version, start, stop)
    ) STRICT;
INSERT INTO "annotation" VALUES(1,'Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',6,12,2,'ledger');
INSERT INTO "annotation" VALUES(2,'Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',4,10,1,'orders');
CREATE TABLE item (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        range INTEGER NOT NULL,
        name TEXT NOT NULL,
        UNIQUE (range, name)
    ) STRICT;
INSERT INTO "item" VALUES(1,1,'ledger');
INSERT INTO "item" VALUES(2,2,'orders');
CREATE TABLE mention (
        item INTEGER NOT NULL REFERENCES item (id),
        annotation INTEGER NOT NULL REFERENCES annotation (id),
        PRIMARY KEY (item, annotation)
    ) STRICT;
INSERT INTO "mention" VALUES(1,1);
INSERT INTO "mention" VALUES(2,2);
CREATE TABLE decision (
        lease INTEGER NOT NULL REFERENCES lease (id),
        item INTEGER NOT NULL REFERENCES item (id),
        entity TEXT NOT NULL,
        PRIMARY KEY (lease, item)
    ) STRICT;
INSERT INTO "decision" VALUES(1,1,'Q7');
INSERT INTO "decision" VALUES(2,2,'Q8');
CREATE TRIGGER reference_kept BEFORE UPDATE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
CREATE TRIGGER reference_never_removed BEFORE DELETE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
CREATE TRIGGER change_kept BEFORE UPDATE ON change BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
CREATE TRIGGER change_never_removed BEFORE DELETE ON change
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
CREATE INDEX current_subject ON current (subject, property);
CREATE INDEX current_value ON current (property, value_type, value);
CREATE INDEX history_subject ON history (subject, from_seq);
CREATE INDEX description_key ON description (key);
CREATE INDEX entity_mention_entity ON entity_mention (entity);
CREATE INDEX lease_chunk ON lease (chunk, held_until);
CREATE INDEX mention_annotation ON mention (annotation);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('change',16);
INSERT INTO "sqlite_sequence" VALUES('lease',2);
INSERT INTO "sqlite_sequence" VALUES('item',2);
COMMIT;
PRAGMA application_id = 1145132108;
