"""Merge an ordered batch without changing the source entry or its metadata."""
from dataclasses import dataclass, replace

from .domain import RelatedWord, WordEntry
from .related_links import name


@dataclass(frozen=True)
class WordPaste:
    entry: WordEntry
    # Original owner of each resulting related word. None denotes an insertion.
    sources: tuple[int | None, ...]
    replaced: frozenset[int]
    focus: int

    def owners(self, old_count):
        positions = {old: new for new, old in enumerate(self.sources) if old is not None}
        return {old: positions.get(old) for old in range(old_count)}

    def after(self, previous):
        """Compose preview positions when pasting again before a commit."""
        def original(i):
            return previous.sources[i] if i is not None and i >= 0 else i
        sources = tuple(original(i) for i in self.sources)
        changed = frozenset(original(i) for i in self.replaced) - {None}
        return replace(self, sources=sources, replaced=previous.replaced | changed)

    def edited(self, word):
        if self.focus == -1:
            entry = replace(self.entry, text=word.text, phonetic=word.phonetic, senses=word.senses)
        else:
            related = list(self.entry.related)
            related[self.focus] = word
            entry = replace(self.entry, related=related)
        return replace(self, entry=entry)


def merge_words(entry: WordEntry, owner: int, words: list[RelatedWord]) -> WordPaste:
    """Reuse the target slot, even if removing an earlier duplicate shifts it."""
    changed = set()
    draft = replace(entry, related=[])
    incoming = {name(word.text): word for word in words}
    if owner == -1:
        first = incoming.pop(name(words[0].text))
        draft.text = first.text
    else:
        first = incoming.pop(name(entry.text), None)
    if first is not None:
        draft.phonetic, draft.senses = first.phonetic, first.senses
        changed.add(-1)

    # A batch consisting only of the main word leaves the targeted child alone.
    if owner >= 0 and incoming:
        changed.add(owner)
    names = set(incoming)
    if first is not None:
        names.add(name(draft.text))
    kept = [(i, item) for i, item in enumerate(entry.related)
            if i not in changed and (i == owner or name(item.text) not in names)]
    position = sum(i < owner for i, _ in kept)
    additions = [(owner if owner >= 0 and offset == 0 else None, item)
                 for offset, item in enumerate(incoming.values())]
    kept[position:position] = additions
    draft.related = [word for _, word in kept]
    sources = tuple(i for i, _ in kept)
    return WordPaste(draft, sources, frozenset(changed), -1 if owner == -1 else position)
