from collections.abc import Iterable


def cycles_of(pairs: Iterable[tuple[str, str]]) -> list[tuple[str, ...]]:
    """
    Each group of two or more keys that the pairs lead from each one to each other one. A pair leads from its first
    key to its second. Each group once, its keys in order, the groups in the order of their first keys. The
    boundary refuses a derivation from its own target and an element as its own home, so no group holds one key.
    """
    successors: dict[str, set[str]] = {}
    for source, target in pairs:
        successors.setdefault(source, set()).add(target)
        successors.setdefault(target, set())
    order: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    groups: list[tuple[str, ...]] = []
    for root in sorted(successors):
        if root in order:
            continue
        walk: list[tuple[str, list[str]]] = [(root, sorted(successors[root]))]
        order[root] = low[root] = len(order)
        stack.append(root)
        on_stack.add(root)
        while walk:
            node, pending = walk[-1]
            if pending:
                successor = pending.pop(0)
                if successor not in order:
                    order[successor] = low[successor] = len(order)
                    stack.append(successor)
                    on_stack.add(successor)
                    walk.append((successor, sorted(successors[successor])))
                elif successor in on_stack:
                    low[node] = min(low[node], order[successor])
                continue
            walk.pop()
            if walk:
                parent = walk[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == order[node]:
                group: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    group.append(member)
                    if member == node:
                        break
                if len(group) > 1:
                    groups.append(tuple(sorted(group)))
    return sorted(groups)
