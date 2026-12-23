from dataclasses import dataclass

from data_atlas.chunks import ChunkStore
from data_atlas.committing import Committer
from data_atlas.correcting import Corrector
from data_atlas.counting import RangeCounter
from data_atlas.database import Database
from data_atlas.deciding import Decider
from data_atlas.decisions import DecisionStore
from data_atlas.editing import Editor
from data_atlas.entities import Entities
from data_atlas.export import Exporter
from data_atlas.indexing import TermIndex
from data_atlas.leasing import Leaser
from data_atlas.listing import ListingStore
from data_atlas.log import Log
from data_atlas.lookup import Lookup
from data_atlas.marking import Marker
from data_atlas.marks import MarkStore
from data_atlas.mentions import MentionStore
from data_atlas.merging import Merger
from data_atlas.places import Places
from data_atlas.reading import FileReader
from data_atlas.search import Search
from data_atlas.statements import StatementStore
from data_atlas.surveying import Surveyor
from data_atlas.tagging import Tagger
from data_atlas.terms import TermStore


@dataclass(frozen=True)
class Atlas:
    database: Database
    statements: StatementStore
    terms: TermStore
    mentions: MentionStore
    log: Log
    entities: Entities
    places: Places
    reader: FileReader
    search: Search
    editor: Editor
    merger: Merger
    corrector: Corrector
    surveyor: Surveyor
    tagger: Tagger
    chunks: ChunkStore
    marks: MarkStore
    marker: Marker
    leaser: Leaser
    decisions: DecisionStore
    decider: Decider
    committer: Committer
    counter: RangeCounter
    lookup: Lookup
    exporter: Exporter


def build_atlas(database: Database) -> Atlas:
    statements = StatementStore(database.connection)
    terms = TermStore(database.connection)
    mentions = MentionStore(database.connection)
    log = Log(database.connection, [statements, terms, mentions, TermIndex(database.connection, terms)])
    entities = Entities(log, statements, terms)
    places = Places(database.connection, statements, terms, entities)
    search = Search(database.connection, terms)
    editor = Editor(log, statements, terms, mentions, entities)
    merger = Merger(log, statements, terms, mentions, entities, places, editor)
    corrector = Corrector(terms, entities, places, editor)
    reader = FileReader(database.connection, places)
    listings = ListingStore(database.connection)
    surveyor = Surveyor(log, statements, places, editor, reader, listings)
    tagger = Tagger(log, places, editor, listings)
    chunks = ChunkStore(database.connection, places, reader)
    marks = MarkStore(database.connection, reader)
    marker = Marker(chunks, marks, search)
    leaser = Leaser(chunks, marks, marker)
    decisions = DecisionStore(database.connection, marks)
    decider = Decider(database, chunks, marks, mentions, entities, editor, decisions)
    committer = Committer(chunks, decisions)
    counter = RangeCounter(database.connection, places, reader, chunks)
    lookup = Lookup(database.connection, log, terms, places, marks)
    exporter = Exporter(database, log, statements, terms, entities)
    return Atlas(
        database=database,
        statements=statements,
        terms=terms,
        mentions=mentions,
        log=log,
        entities=entities,
        places=places,
        reader=reader,
        search=search,
        editor=editor,
        merger=merger,
        corrector=corrector,
        surveyor=surveyor,
        tagger=tagger,
        chunks=chunks,
        marks=marks,
        marker=marker,
        leaser=leaser,
        decisions=decisions,
        decider=decider,
        committer=committer,
        counter=counter,
        lookup=lookup,
        exporter=exporter,
    )
