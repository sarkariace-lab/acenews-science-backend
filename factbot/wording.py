"""Is a story told in its own words?

The news articles use a harder rule, five equal words in a row (acenews.editor.Guard). For a story of one
sentence with one fact it is too hard: 'killed at least 17 people' or 'was established on 28 January 1950'
cannot be said in many ways, and good corrections were refused. Here names, numbers, dates and small words do
not count, and what counts is a longer run, or a sentence put together from pieces of the source.
Wikipedia lets everybody use its text when its name is shown, as it is in every story, so more is allowed there."""
from __future__ import annotations

import re

from acenews import editor as E

RUNS = {8: 5, 12: 3}    # so many words in a row, of which so many could have been chosen otherwise
SHARE = 0.3             # of the groups of four words
FREE_RUNS, FREE_SHARE = {12: 6}, 0.6
SMALL = set("a an and are as at be been by for from had has have in into is it its of on or s than that the their "
            "there this to was were which will with when while who".split())
MONTHS = {m.casefold() for m in "January February March April May June July August September October November "
                                "December".split()}


class StoryGuard:
    """Takes the place of acenews.editor.Guard for stories."""

    def __init__(self, title: str, source: str, free: bool = False):
        self.title = E.norm(title)
        self.share = FREE_SHARE if free else SHARE
        self.quotes = [E.norm(q) for part in (source, title)
                       for q in re.findall(r'["“‘](.+?)["”’]', part) + re.findall(r"(?<!\w)'([^']+)'", part)
                       if len(E.words(q)) > 3]             # 'dark energy' in quotation marks is a term
        self.long = {size: self._runs(source, size, chosen) for size, chosen in (FREE_RUNS if free else RUNS).items()}
        self.short = self._runs(source, 4, 3)

    @staticmethod
    def _runs(source: str, size: int, chosen: int) -> set[tuple[str, ...]]:
        tokens = E.words(source)
        free = [not (t[0].isupper() or t[0].isdigit() or t.casefold() in SMALL | MONTHS) for t in tokens]
        lower = [t.casefold() for t in tokens]
        return {tuple(lower[i:i + size]) for i in range(len(tokens) - size + 1) if sum(free[i:i + size]) >= chosen}

    def copied(self, text: str) -> str:
        """The words that are too close to the source, or an empty string."""
        words = E.norm(text).split()
        padded = f" {' '.join(words)} "
        for quote in [self.title, *self.quotes]:
            if quote and f" {quote} " in padded:
                return quote
        for size, known in self.long.items():
            if run := next((r for r in E.runs(words, size) if r in known), None):
                return " ".join(run)
        same = [run for run in E.runs(words, 4) if run in self.short]
        if len(same) > max(1, self.share * (len(words) - 3)):
            return ", ".join(" ".join(run) for run in same[:3])
        return ""

    def ok(self, text: str) -> bool:
        return not self.copied(text)
