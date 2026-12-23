from dataclasses import dataclass

from agent_skills_mcp.atlas.chunks import ChunkStore
from agent_skills_mcp.atlas.committing import Committer
from agent_skills_mcp.atlas.correcting import Corrector
from agent_skills_mcp.atlas.counting import RangeCounter
from agent_skills_mcp.atlas.database import Database
from agent_skills_mcp.atlas.deciding import Decider
from agent_skills_mcp.atlas.decisions import DecisionStore
from agent_skills_mcp.atlas.editing import Editor
from agent_skills_mcp.atlas.entities import Entities
from agent_skills_mcp.atlas.export import Exporter
from agent_skills_mcp.atlas.finding import RangeFinder
from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.indexing import TermIndex
from agent_skills_mcp.atlas.leasing import Leaser
from agent_skills_mcp.atlas.listing import ListingStore
from agent_skills_mcp.atlas.log import Log
from agent_skills_mcp.atlas.lookup import Lookup
from agent_skills_mcp.atlas.marking import Marker
from agent_skills_mcp.atlas.marks import MarkStore
from agent_skills_mcp.atlas.mentions import MentionStore
from agent_skills_mcp.atlas.merging import Merger
from agent_skills_mcp.atlas.places import Places
from agent_skills_mcp.atlas.reading import FileReader
from agent_skills_mcp.atlas.search import Search
from agent_skills_mcp.atlas.setting_store import SettingStore
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.surveying import Surveyor
from agent_skills_mcp.atlas.tagging import Tagger
from agent_skills_mcp.atlas.terms import TermStore


@dataclass(frozen=True)
class Atlas:
    database: Database
    statements: StatementStore
    terms: TermStore
    mentions: MentionStore
    settings: SettingStore
    ids: IdStore
    log: Log
    entities: Entities
    places: Places
    reader: FileReader
    search: Search
    editor: Editor
    merger: Merger
    corrector: Corrector
    listings: ListingStore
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
    settings = SettingStore(database.connection)
    ids = IdStore(database.connection)
    log = Log(database.connection, [statements, terms, mentions, TermIndex(database.connection, terms)])
    entities = Entities(ids, statements, terms)
    places = Places(database.connection, statements, terms, entities)
    search = Search(database.connection, terms)
    editor = Editor(log, ids, statements, terms, mentions, entities)
    merger = Merger(log, statements, terms, mentions, entities, places, editor)
    corrector = Corrector(terms, entities, places, editor)
    reader = FileReader(database.connection, places)
    listings = ListingStore(database.connection)
    surveyor = Surveyor(ids, statements, places, editor, reader, listings)
    tagger = Tagger(ids, places, editor, listings)
    chunks = ChunkStore(database.connection)
    finder = RangeFinder(chunks, places, reader)
    marks = MarkStore(database.connection)
    marker = Marker(finder, chunks, marks, search)
    leaser = Leaser(chunks, finder, marks, marker)
    decisions = DecisionStore(database.connection, marks)
    decider = Decider(database, finder, chunks, marks, mentions, entities, editor, decisions)
    committer = Committer(finder, chunks, decisions)
    counter = RangeCounter(places, reader, chunks)
    lookup = Lookup(ids, terms, places, marks)
    exporter = Exporter(settings, ids, statements, terms, entities, marks)
    return Atlas(
        database=database,
        statements=statements,
        terms=terms,
        mentions=mentions,
        settings=settings,
        ids=ids,
        log=log,
        entities=entities,
        places=places,
        reader=reader,
        search=search,
        editor=editor,
        merger=merger,
        corrector=corrector,
        listings=listings,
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
