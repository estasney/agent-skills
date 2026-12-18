from collections import Counter

from data_atlas.classing import answered_class
from data_atlas.config import settings
from data_atlas.linking import Refusal, answered_item, item_number, spans
from data_atlas.store import Answer, Store, UnknownQuestion
from data_atlas.work import Closed, Page, decoded_cursor, encoded_cursor, person, prepared


class Option(Closed):
    id: str
    label: str


class QuestionView(Closed):
    id: str
    about: str
    label: str
    options: list[Option]


def option_label(store: Store, option: str) -> str:
    match option:
        case "new":
            return "a new entity"
        case "none":
            return "no thing"
        case "approve":
            return "approve this class"
        case entity:
            return store.label(entity) or entity


def about_label(store: Store, about: str) -> str:
    match about[:1]:
        case "N":
            quotes = [each.quote for each in spans(store, "s.item = ?", item_number(about))]
            return Counter(quotes).most_common(1)[0][0] if quotes else about
        case _:
            return store.label(about) or about


def list_questions(store: Store, cursor: str | None) -> Page[QuestionView]:
    with store.transaction():
        prepared(store)
    after = decoded_cursor(cursor)
    size = settings().page_size
    found = [each for each in store.questions() if after is None or int(each.id[1:]) > int(after[1:])]
    page = found[:size]
    return Page[QuestionView](
        items=[
            QuestionView(
                id=each.id,
                about=each.about,
                label=about_label(store, each.about),
                options=[Option(id=option, label=option_label(store, option)) for option in each.options],
            )
            for each in page
        ],
        next_cursor=encoded_cursor(page[-1].id) if len(found) > size else None,
    )


def answer(store: Store, question: str, option: str) -> None:
    with store.transaction():
        prepared(store)
        try:
            asked = store.question(question)
        except UnknownQuestion as missing:
            raise Refusal(f"no question {question!r}") from missing
        if asked.answer is not None:
            raise Refusal(f"{question} is answered: {asked.answer}")
        if option not in asked.options:
            raise Refusal(f"{question} has no option {option!r}; the options are {asked.options}")
        store.apply(person(), [Answer(question=question, option=option)])
        match asked.about[:1]:
            case "N":
                answered_item(store, person(), asked.about, option)
            case _:
                answered_class(store, person(), asked.about, option)
