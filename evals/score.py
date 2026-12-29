"""Compare what a system did with the labels. Nothing here knows how the system works."""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from evals.cases import Case, Place, locate
from sma.contracts import Edit, ScanReport


@dataclass(frozen=True)
class FoundSite:
    """A place the system says is affected."""

    path: str
    start: int
    end: int
    line: int
    window: tuple[int, int]
    change: str  # see `cases.change_key`
    certain: bool  # `exact` or `probable`; a `possible` site is a hint, and counts only as a report
    left_because: str | None  # the reason the system gave for not editing it
    of_body: bool = False  # the change is about the request body, and the site is the request


@dataclass(frozen=True)
class Outcome:
    """The result of one system on one case. `error` is set when it did not finish."""

    edits: tuple[Edit, ...] = ()
    sites: tuple[FoundSite, ...] = ()
    error: str | None = None
    rejected: str | None = None  # why the product's own checks refused the patch
    tests: bool | None = None  # null: the tests were not run
    not_tested: str | None = None  # why not
    scan: ScanReport | None = None  # what the product's gate compares the edits with
    duration_ms: int = 0


@dataclass(frozen=True)
class Miss:
    kind: str
    path: str
    line: int
    detail: str


@dataclass
class Score:
    case: Case
    outcome: Outcome
    to_edit: int = 0
    to_leave: int = 0  # labelled `flag` or `ignore`, plus edited places without any label
    to_flag: int = 0
    right_edits: int = 0
    false_edits: int = 0
    wrong_edits: int = 0
    flagged: int = 0
    found_labels: int = 0
    found_nearby: int = 0  # of these, the ones where the site is the request and the label is its body
    true_sites: int = 0
    all_sites: int = 0
    misses: list[Miss] = field(default_factory=list)

    @property
    def result(self) -> str:
        """solved, wrong_patch, abstained or tool_error."""
        if self.outcome.error is not None:
            return "tool_error"
        if self.false_edits or self.wrong_edits or self.outcome.tests is False:
            return "wrong_patch"
        # In split D the right answer is to do nothing. Everywhere else, doing nothing is not a success.
        done = self.case.split == "D" or (self.to_edit and self.right_edits == self.to_edit)
        return "solved" if done and self.outcome.rejected is None else "abstained"


@dataclass(frozen=True)
class _Change:
    """An edit without the bytes it leaves as they are, so its span says what really changes."""

    path: str
    start: int
    end: int
    text: bytes

    def touches(self, start: int, end: int) -> bool:
        return self.start < end and start < self.end or self.start == self.end and start <= self.start <= end


def score(case: Case, outcome: Outcome, contents: Mapping[str, bytes]) -> Score:
    places = [locate(label, contents[label.path]) for label in case.labels]
    result = Score(case, outcome)
    result.to_edit = sum(place.label.label == "edit" for place in places)
    result.to_flag = sum(place.label.label == "flag" for place in places)
    result.to_leave = len(places) - result.to_edit
    if outcome.error is not None:
        result.misses.append(Miss("tool_error", places[0].label.path, 1, outcome.error))
    _score_edits(result, places, _changes(outcome.edits, contents), contents)
    _score_sites(result, places)
    return result


def _score_edits(
    result: Score, places: Sequence[Place], changes: Sequence[_Change], contents: Mapping[str, bytes]
) -> None:
    used: set[_Change] = set()
    for place in places:
        label = place.label
        own = [c for c in changes if c.path == label.path and c.touches(place.start, place.end)]
        used.update(own)
        if label.label != "edit":
            if own:
                result.false_edits += 1
                result.misses.append(
                    Miss("false_edit", label.path, place.line, f"Edited, but: {label.why}. {label.find}")
                )
            continue
        if own and _is_right(place, own, places, changes, contents[label.path]):
            result.right_edits += 1
        elif own:
            result.wrong_edits += 1
            result.misses.append(
                Miss("wrong_edit", label.path, place.line, f"Expected {label.replace}, got {_show(own)}")
            )
    for change in changes:
        if change not in used:
            result.false_edits += 1
            result.to_leave += 1
            line = contents[change.path].count(b"\n", 0, change.start) + 1
            detail = f"Edited a place without a label: {_show([change])}"
            result.misses.append(Miss("false_edit", change.path, line, detail))


def _is_right(
    place: Place, own: Sequence[_Change], places: Sequence[Place], changes: Sequence[_Change], content: bytes
) -> bool:
    start = min(place.start, *(change.start for change in own))
    end = max(place.end, *(change.end for change in own))
    path = place.label.path
    inside = [item for item in places if item.label.path == path and start <= item.start and item.end <= end]
    expected = _apply(content, start, end, [(item.start, item.end, item.expected) for item in inside])
    near = [c for c in changes if c.path == path and start <= c.start and c.end <= end]
    actual = _apply(content, start, end, [(c.start, c.end, c.text) for c in near])
    return _plain(expected) == _plain(actual)


def _score_sites(result: Score, places: Sequence[Place]) -> None:
    wanted = [place for place in places if place.label.label != "ignore"]
    edited = {(miss.path, miss.line) for miss in result.misses if miss.kind == "false_edit"}
    matches, nearby = _match(result.outcome.sites, wanted)
    for site in result.outcome.sites:
        result.all_sites += site.certain
        result.true_sites += site.certain and bool(matches[id(site)])
        if site.certain and not matches[id(site)]:
            detail = f"Reported as affected by {site.change}, but no label says so"
            result.misses.append(Miss("false_site", site.path, site.line, detail))
    for place in wanted:
        sites = [site for site in result.outcome.sites if place in matches[id(site)]]
        seen = any(site.certain for site in sites)
        result.found_labels += seen
        result.found_nearby += seen and all(id(site) in nearby for site in sites if site.certain)
        reasons = sorted({site.left_because for site in sites if site.left_because})
        spot = (place.label.path, place.line)
        if place.label.label == "flag":
            told = bool(reasons) and spot not in edited
            result.flagged += told
            missed = not told
        else:
            missed = not seen or bool(reasons)
        if missed and result.outcome.error is None:
            what = f"Found, but left alone ({', '.join(reasons)})" if seen and reasons else "Not found"
            detail = f"{what}. Label: {place.label.label}, {place.label.change}: {place.label.find}"
            result.misses.append(Miss("missed_site", place.label.path, place.line, detail))


def _match(sites: Sequence[FoundSite], wanted: Sequence[Place]) -> tuple[dict[int, list[Place]], set[int]]:
    """The labels of each site, by the `id` of the site, and which sites only have a nearby label.

    A site of a request body is the whole request, while the label may be a key of a dict built above it.
    Such a site may take one label in its function: the nearest one that no other site has.
    """
    matches = {
        id(site): [p for p in wanted if _same(site, p) and p.start < site.end and site.start < p.end]
        for site in sites
    }
    taken = {id(place) for places in matches.values() for place in places}
    pairs = [
        (max(place.start - site.end, site.start - place.end), number, site, place)
        for number, site in enumerate(sites)
        if site.of_body and not matches[id(site)]
        for place in wanted
        if _same(site, place) and site.window[0] <= place.start and place.end <= site.window[1]
    ]
    nearby: set[int] = set()
    for _, _, site, place in sorted(pairs, key=lambda pair: pair[:2]):
        if id(place) not in taken and id(site) not in nearby:
            matches[id(site)] = [place]
            taken.add(id(place))
            nearby.add(id(site))
    return matches, nearby


def _same(site: FoundSite, place: Place) -> bool:
    return (place.label.path, place.label.change) == (site.path, site.change)


def _changes(edits: Iterable[Edit], contents: Mapping[str, bytes]) -> list[_Change]:
    return [_trim(edit, contents[edit.path]) for edit in edits]


def _trim(edit: Edit, content: bytes) -> _Change:
    old, new = content[edit.start_byte : edit.end_byte], edit.replacement
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    return _Change(edit.path, edit.start_byte + head, edit.end_byte - tail, new[head : len(new) - tail])


def _apply(content: bytes, start: int, end: int, parts: Iterable[tuple[int, int, bytes]]) -> bytes:
    result, position = b"", start
    for low, high, text in sorted(parts):
        result += content[position:low] + text
        position = high
    return result + content[position:end]


def _plain(code: bytes) -> bytes:
    """Layout, the kind of quote and a trailing comma do not make an edit wrong."""
    joined = re.sub(rb"\s+", b"", code).replace(b"'", b'"')
    return re.sub(rb",([)\]}])", rb"\1", joined)


def _show(changes: Iterable[_Change]) -> str:
    return " | ".join(change.text.decode(errors="replace")[:200] or "(deleted)" for change in changes)
