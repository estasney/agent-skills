from collections.abc import Mapping


class Refusal(Exception):
    def __init__(self, argument: str, wrong: str, accepted: str) -> None:
        super().__init__(wrong)
        self.argument = argument
        self.wrong = wrong
        self.accepted = accepted


class ItemsRefused(Exception):
    def __init__(self, refusals: Mapping[int, Refusal]) -> None:
        super().__init__(*(why.wrong for _, why in sorted(refusals.items())))
        self.refusals = refusals
