"""A rewrite of pairs_slow.count_pairs: one pass, remembering what has been seen."""


def count_pairs(items, target):
    seen = {}
    total = 0
    for x in items:
        total += seen.get(target - x, 0)
        seen[x] = seen.get(x, 0) + 1
    return total
