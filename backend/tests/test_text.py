from paper_hole.text import clean, fold, fts_quote, has_whole_word, query_words


def test_fold_ignores_case_and_accents():
    assert fold("Müller") == fold("MULLER") == "muller"
    assert fold("Straße") == "strasse"


def test_clean_joins_words_hyphenated_at_a_line_end():
    assert clean("Strom-\n  rechnung") == "stromrechnung"
    assert clean("Strom\u00ad\nrechnung") == "stromrechnung"
    assert clean("E-Mail-\nAdresse") == "e-mail-adresse"


def test_short_words_are_ignored_and_reported():
    assert query_words("ab Strom, 12  strom €") == (["strom"], ["ab", "12", "€"])
    assert query_words("   ") == ([], [])


def test_query_operators_are_plain_text():
    assert fts_quote('a"b OR c*') == '"a""b OR c*"'


def test_whole_word_needs_boundaries():
    assert has_whole_word("die strom-rechnung.", "strom")
    assert has_whole_word("strom_2024", "strom")
    assert not has_whole_word("stromrechnung", "strom")
