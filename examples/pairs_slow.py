"""The original: count index pairs i < j with items[i] + items[j] == target, the slow way."""


def count_pairs(items, target):
    total = 0
    n = len(items)
    for i in range(n):
        a = items[i]
        for j in range(i + 1, n):
            if a + items[j] == target:
                total += 1
    return total
