"""Typo-tolerant matching. A swap of two neighbouring letters is one typo."""

from itertools import combinations


def typo_limit(word: str) -> int:
    """Typos allowed: none under 5 letters or with anything but letters."""
    if not word.isalpha() or len(word) < 5:
        return 0
    return 2 if len(word) >= 9 else 1


def percentage(typos: int, length: int) -> int:
    """Match percentage of a word found with typos."""
    return min(90, int(100 * (1 - typos / length) + 0.5))


def candidate_pieces(word: str, limit: int) -> set[str]:
    """Strings of which at least one occurs in every word within the limit.

    The word is cut into limit + 1 pieces: each typo spoils at most one, so one
    survives. A swap across a cut would spoil two, so the pieces of the word with
    the letters at the cuts swapped back are added as well.
    """
    count = limit + 1
    cuts = [len(word) * i // count for i in range(count + 1)]
    pieces: set[str] = set()
    for size in range(count):
        for swapped in combinations(cuts[1:-1], size):
            chars = list(word)
            for cut in swapped:
                chars[cut - 1], chars[cut] = chars[cut], chars[cut - 1]
            pieces.update("".join(chars[a:b]) for a, b in zip(cuts, cuts[1:], strict=False))
    return pieces


def pattern_masks(word: str) -> dict[str, int]:
    masks: dict[str, int] = {}
    for position, char in enumerate(word):
        masks[char] = masks.get(char, 0) | (1 << position)
    return masks


def typos_in(masks: dict[str, int], length: int, text: str) -> int:
    """Fewest typos between the pattern and any part of the text.

    Bit-parallel optimal string alignment distance (Hyyrö 2003) with a free
    start and end in the text.
    """
    full = (1 << length) - 1
    last = 1 << (length - 1)
    vp, vn, d0, previous = full, 0, 0, 0
    score = best = length
    for char in text:
        mask = masks.get(char, 0)
        swap = (((~d0) & mask) << 1) & previous
        d0 = ((((mask & vp) + vp) ^ vp) | mask | vn | swap) & full
        hp = vn | (~(d0 | vp) & full)
        hn = d0 & vp
        if hp & last:
            score += 1
        elif hn & last:
            score -= 1
        shifted = (hp << 1) & full
        vp = ((hn << 1) | ~(d0 | shifted)) & full
        vn = shifted & d0
        previous = mask
        if score < best:
            best = score
    return best
