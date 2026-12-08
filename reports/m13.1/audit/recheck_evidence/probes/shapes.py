"""Auditor's adversarial input shapes for the AUD-01 targeted recheck (independent of the developer's bench).
Each shape(n) returns ONE sentence-like text of about n characters (no sentence-final dot inside)."""
import random

V = "обновляется ежечасно"


def _fill(unit: str, n: int) -> str:
    return unit * max(1, n // len(unit))


def _rand(seed: int, vocab: list[str], n: int) -> str:
    rnd = random.Random(seed)
    out, size = [], 0
    while size < n:
        t = rnd.choice(vocab)
        out.append(t)
        size += len(t)
    return "".join(out)


SHAPES = {
    # the original reproduction: a run of spaces between a governed name and the next name
    "ws_gap": lambda n: "INT-RELM-DEMO пишет в датасет вместо DATASET-RELA-DEMO" + " " * n + "DATASET-RELB-DEMO",
    # mixed Unicode whitespace (tab, NBSP, em space, single newline) instead of spaces
    "ws_gap_unicode": lambda n: "SYN-A " + V + " вместо SYN-B" + _fill("\t   \n", n) + "SYN-C",
    # whitespace run after a relation word, then a name
    "ws_after_word": lambda n: "SYN-A " + V + " вместо" + " " * n + "SYN-B",
    # many relation words far from the only name (out of reach)
    "words_far": lambda n: _fill("вместо ", n) + "раз два три четыре SYN-A " + V,
    # many relation words in one long token right before a name
    "words_one_token": lambda n: _fill("вместо/", n) + "SYN-A " + V,
    "source_one_token": lambda n: _fill("согласно/", n) + "SYN-A " + V,
    # every name governed: «вместо SYN-1 вместо SYN-2 …» then a subject
    "each_governed": lambda n: "".join(f"вместо SYN-{i} " for i in range(n // 12)) + "SYN-X " + V,
    # one long coordinated chain after an object word
    "chain": lambda n: "вместо " + " и ".join(f"SYN-{i}" for i in range(n // 10)) + " SYN-X " + V,
    # chain whose conjunction gaps are long whitespace runs
    "chain_ws": lambda n: "вместо SYN-1" + (" " * (n // 4)) + "и" + (" " * (n // 4)) + "SYN-2 SYN-X " + V,
    # many PENDING names (source word, no comma) in one clause
    "pending_many": lambda n: "".join(f"по данным мониторинга SYN-{i} " for i in range(n // 30)) + V,
    # many free names (no relation word) — roles/coordinated/unique
    "free_many": lambda n: " ".join(f"SYN-{i}" for i in range(n // 9)) + " " + V,
    "free_dupes": lambda n: _fill("SYN-A SYN-B ", n) + V,
    # many clauses, each with a name and a value
    "clauses_many": lambda n: _fill("SYN-A " + V + "; ", n) + "SYN-B " + V,
    "contrast_many": lambda n: _fill("SYN-A " + V + ", а ", n) + "SYN-B " + V,
    # clause break with a long whitespace run before «;» and a comma + spaces before «а»
    "ws_semicolon": lambda n: "SYN-A " + V + " " * n + "; SYN-B " + V,
    "ws_comma_a": lambda n: "SYN-A " + V + "," + " " * (n // 2) + "а" + " " * (n // 2) + "SYN-B " + V,
    # brackets before a governed name: unbalanced and balanced
    "open_brackets": lambda n: "SYN-A " + V + " вместо " + "(" * n + "SYN-B",
    "balanced_brackets": lambda n: "SYN-A " + V + " вместо " + _fill("(x)", n) + " SYN-B",
    "bracket_token": lambda n: "SYN-A " + V + " вместо a(" + "x" * n + " SYN-B",
    # a very long word right before a name after a source word (document-noun check)
    "long_doc_noun": lambda n: "согласно документ" + "а" * n + " SYN-A " + V,
    "long_word": lambda n: "согласно " + "ж" * n + " SYN-A " + V,
    # «see» in reference positions, many times
    "see_many": lambda n: _fill("(see ", n) + "SYN-A " + V,
    # random mixtures of all of the above tokens (fixed distribution, size scales)
    **{
        f"random_{s}": (lambda s: lambda n: _rand(s, [
            "вместо ", "согласно ", "по данным ", "в отличие от ", "противоречит ", "заменяет ", "see ", "см. ",
            "SYN-A ", "SYN-B ", "[[SYN-C]] ", "DEMO-INT-001 ", " и ", " или ", ", ", "; ", ", а ", "(", ")", "(x) ",
            " " * 7, "\t", "документ ", "регламенту ", "ежечасно ", "ежедневно ", "не ", "если ", "x ", "—", ": ",
        ], n))(s)
        for s in (1, 2, 3)
    },
    # long whitespace runs inside a random mixture
    "random_ws": lambda n: _rand(7, ["вместо", "SYN-A", "SYN-B", " и ", " " * 200, " " * 50, ",", "по данным"], n),
}
