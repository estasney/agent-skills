BEGIN TRANSACTION;
CREATE TABLE alias (entity TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY (entity, alias)) STRICT;
INSERT INTO "alias" VALUES('Q3','location');
INSERT INTO "alias" VALUES('Q4','a.sql');
INSERT INTO "alias" VALUES('Q5','b.sql');
INSERT INTO "alias" VALUES('Q6','c.bin');
CREATE TABLE annotation (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL, exact TEXT NOT NULL, UNIQUE (file, version, start, stop)) STRICT;
INSERT INTO "annotation" VALUES(1,'Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',6,12,'ledger');
INSERT INTO "annotation" VALUES(2,'Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',4,10,'orders');
CREATE TABLE change (
        number INTEGER PRIMARY KEY AUTOINCREMENT,
        entity TEXT NOT NULL REFERENCES entity (id),
        seq INTEGER NOT NULL,
        agent TEXT NOT NULL,
        at TEXT NOT NULL,
        body TEXT NOT NULL,
        UNIQUE (entity, seq)
    ) STRICT;
INSERT INTO "change" VALUES(1,'P1',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"instance of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(2,'P2',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"subclass of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(3,'P3',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"part of","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(4,'P4',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"path","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(5,'P5',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"content hash","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(6,'P6',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"location","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(7,'P7',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"inventory reason","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(8,'Q1',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"file","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(9,'Q2',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.938793+00:00','{"label":"directory","set_label":true,"description":null,"set_description":false,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[]}');
INSERT INTO "change" VALUES(10,'Q3',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.943821+00:00','{"label":"/old/location","set_label":true,"description":"directory in the inventory","set_description":true,"aliases_added":["location"],"aliases_removed":[],"redirect":null,"added":[{"id":"S1","subject":"Q3","property":"P1","value":{"type":"entity","id":"Q2"},"references":["R1"]},{"id":"S2","subject":"Q3","property":"P6","value":{"type":"string","value":"file:///old/location"},"references":["R1"]}],"removed":[]}');
INSERT INTO "change" VALUES(11,'Q4',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.944848+00:00','{"label":"/old/location/a.sql","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["a.sql"],"aliases_removed":[],"redirect":null,"added":[{"id":"S3","subject":"Q4","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S4","subject":"Q4","property":"P4","value":{"type":"string","value":"a.sql"},"references":["R1"]},{"id":"S5","subject":"Q4","property":"P5","value":{"type":"string","value":"82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b"},"references":["R1"]},{"id":"S6","subject":"Q4","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[]}');
INSERT INTO "change" VALUES(12,'Q5',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.945580+00:00','{"label":"/old/location/b.sql","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["b.sql"],"aliases_removed":[],"redirect":null,"added":[{"id":"S7","subject":"Q5","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S8","subject":"Q5","property":"P4","value":{"type":"string","value":"b.sql"},"references":["R1"]},{"id":"S9","subject":"Q5","property":"P5","value":{"type":"string","value":"8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9"},"references":["R1"]},{"id":"S10","subject":"Q5","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[]}');
INSERT INTO "change" VALUES(13,'Q6',1,'{"kind":"SoftwareAgent","name":"data-atlas"}','2026-12-23T17:18:21.946259+00:00','{"label":"/old/location/c.bin","set_label":true,"description":"file in the inventory","set_description":true,"aliases_added":["c.bin"],"aliases_removed":[],"redirect":null,"added":[{"id":"S11","subject":"Q6","property":"P1","value":{"type":"entity","id":"Q1"},"references":["R1"]},{"id":"S12","subject":"Q6","property":"P4","value":{"type":"string","value":"c.bin"},"references":["R1"]},{"id":"S13","subject":"Q6","property":"P5","value":{"type":"string","value":"06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8"},"references":["R1"]},{"id":"S14","subject":"Q6","property":"P3","value":{"type":"entity","id":"Q3"},"references":["R1"]}],"removed":[]}');
INSERT INTO "change" VALUES(14,'Q7',1,'{"kind":"SoftwareAgent","name":"model"}','2026-12-23T17:18:24.032100+00:00','{"label":"ledger","set_label":true,"description":"a database table","set_description":true,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[1],"mentions_removed":[]}');
INSERT INTO "change" VALUES(15,'Q8',1,'{"kind":"SoftwareAgent","name":"model"}','2026-12-23T17:18:24.075264+00:00','{"label":"orders","set_label":true,"description":"a database table","set_description":true,"aliases_added":[],"aliases_removed":[],"redirect":null,"added":[],"removed":[],"mentions_added":[2],"mentions_removed":[]}');
CREATE TABLE chunk (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL, UNIQUE (file, version, start)) STRICT;
INSERT INTO "chunk" VALUES(1,'Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',0,13);
INSERT INTO "chunk" VALUES(2,'Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',0,11);
CREATE TABLE counter (prefix TEXT PRIMARY KEY, last INTEGER NOT NULL) STRICT;
INSERT INTO "counter" VALUES('P',7);
INSERT INTO "counter" VALUES('R',1);
INSERT INTO "counter" VALUES('S',14);
INSERT INTO "counter" VALUES('Q',8);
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
CREATE TABLE decision (lease INTEGER NOT NULL REFERENCES lease (id), item INTEGER NOT NULL REFERENCES item (id), entity TEXT NOT NULL, PRIMARY KEY (lease, item)) STRICT;
INSERT INTO "decision" VALUES(1,1,'Q7');
INSERT INTO "decision" VALUES(2,2,'Q8');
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
CREATE TABLE entity_mention (annotation INTEGER PRIMARY KEY, entity TEXT NOT NULL) STRICT;
INSERT INTO "entity_mention" VALUES(1,'Q7');
INSERT INTO "entity_mention" VALUES(2,'Q8');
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
CREATE TABLE item (id INTEGER PRIMARY KEY AUTOINCREMENT, range INTEGER NOT NULL, name TEXT NOT NULL, UNIQUE (range, name)) STRICT;
INSERT INTO "item" VALUES(1,1,'ledger');
INSERT INTO "item" VALUES(2,2,'orders');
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
CREATE TABLE lease (id INTEGER PRIMARY KEY AUTOINCREMENT, chunk INTEGER NOT NULL REFERENCES chunk (id), held_until REAL NOT NULL) STRICT;
INSERT INTO "lease" VALUES(1,1,1798046904.042804);
INSERT INTO "lease" VALUES(2,2,1798046904.0841606);
CREATE TABLE listed_text (file TEXT NOT NULL, version TEXT NOT NULL, text INTEGER NOT NULL CHECK (text IN (0, 1)), PRIMARY KEY (file, version)) STRICT;
INSERT INTO "listed_text" VALUES('Q4','82bf70218614ba961bf5b275345545806e9d8134b5380ae8828e9c8a08b12e9b',1);
INSERT INTO "listed_text" VALUES('Q5','8d3a28fdd6b6dcd38c5892ed33a592d67f78ef19104d74cf2b27711f86aa64a9',1);
INSERT INTO "listed_text" VALUES('Q6','06eb7d6a69ee19e5fbdf749018d3d2abfa04bcbd1365db312eb86dc7169389b8',0);
CREATE TABLE mention (item INTEGER NOT NULL REFERENCES item (id), annotation INTEGER NOT NULL REFERENCES annotation (id), PRIMARY KEY (item, annotation)) STRICT;
INSERT INTO "mention" VALUES(1,1);
INSERT INTO "mention" VALUES(2,2);
CREATE TABLE redirect (entity TEXT PRIMARY KEY, target TEXT NOT NULL) STRICT;
CREATE TABLE reference (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        material TEXT NOT NULL,
        UNIQUE (agent, material)
    ) STRICT;
INSERT INTO "reference" VALUES('R1','{"kind":"SoftwareAgent","name":"data-atlas"}','file:///old/location');
CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
INSERT INTO "setting" VALUES('base','urn:data-atlas:15982413-3e5b-493e-838e-a7705e231d92:');
INSERT INTO "setting" VALUES('projection','terms-2');
CREATE TABLE stage_commit (chunk INTEGER NOT NULL REFERENCES chunk (id), stage TEXT NOT NULL CHECK (stage IN ('mark', 'resolve')), lease INTEGER NOT NULL REFERENCES lease (id), PRIMARY KEY (chunk, stage)) STRICT;
INSERT INTO "stage_commit" VALUES(1,'mark',1);
INSERT INTO "stage_commit" VALUES(1,'resolve',1);
INSERT INTO "stage_commit" VALUES(2,'mark',2);
INSERT INTO "stage_commit" VALUES(2,'resolve',2);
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
CREATE TRIGGER change_kept BEFORE UPDATE ON change BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
CREATE TRIGGER change_never_removed BEFORE DELETE ON change
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
CREATE TRIGGER reference_kept BEFORE UPDATE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
CREATE TRIGGER reference_never_removed BEFORE DELETE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
CREATE INDEX current_subject ON current (subject, property);
CREATE INDEX current_value ON current (property, value_type, value);
CREATE INDEX history_subject ON history (subject, from_seq);
CREATE INDEX description_key ON description (key);
CREATE INDEX entity_mention_entity ON entity_mention (entity);
CREATE INDEX lease_chunk ON lease (chunk, held_until);
DELETE FROM "sqlite_sequence";
INSERT INTO "sqlite_sequence" VALUES('change',15);
INSERT INTO "sqlite_sequence" VALUES('lease',2);
INSERT INTO "sqlite_sequence" VALUES('item',2);
COMMIT;
PRAGMA application_id = 1145132108;
