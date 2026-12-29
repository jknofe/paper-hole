import random

from paper_hole.fuzzy import candidate_pieces, pattern_masks, percentage, typo_limit, typos_in


def typos(word, text):
    return typos_in(pattern_masks(word), len(word), text)


def test_typo_limit_follows_length_and_digits():
    assert [typo_limit(w) for w in ("abcd", "abcde", "abcdefgh", "abcdefghi")] == [0, 1, 1, 2]
    assert typo_limit("abc12345") == 0


def test_typos_count_inside_a_longer_word():
    assert typos("rechnung", "stromrechnungen") == 0
    assert typos("rehcnung", "stromrechnung") == 1  # swap
    assert typos("vetrag", "vertrag") == 1  # missing letter
    assert typos("vertrrag", "vertrag") == 1  # extra letter
    assert typos("vartrag", "vertrag") == 1  # wrong letter
    assert typos("stormrechnong", "stromrechnung") == 2


def reference(word, text):
    """Plain dynamic programming version of the same distance."""
    before, row = None, [0] * (len(text) + 1)
    for i in range(1, len(word) + 1):
        current = [i] + [0] * len(text)
        for j in range(1, len(text) + 1):
            cost = word[i - 1] != text[j - 1]
            current[j] = min(row[j] + 1, current[j - 1] + 1, row[j - 1] + cost)
            swapped = i > 1 and j > 1 and word[i - 1] == text[j - 2] and word[i - 2] == text[j - 1]
            if swapped:
                current[j] = min(current[j], before[j - 2] + 1)
        before, row = row, current
    return min(row)


def test_bit_parallel_distance_and_candidates_match_the_reference():
    rng = random.Random(1)
    for _ in range(20000):
        word = "".join(rng.choices("abc", k=rng.randint(5, 11)))
        text = "".join(rng.choices("abc", k=rng.randint(1, 16)))
        distance = reference(word, text)
        assert typos(word, text) == distance, (word, text)
        limit = typo_limit(word)
        if distance <= limit:
            pieces = candidate_pieces(word, limit)
            assert any(piece in text for piece in pieces), (word, text)


def test_percentage():
    assert percentage(2, 13) == 85
    assert percentage(1, 8) == 88
    assert percentage(1, 20) == 90  # a typo never reaches the exact range
