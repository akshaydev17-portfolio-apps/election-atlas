"""The seat directory: which seat of the atlas map each seat of a publisher's list is.

The atlas's map is the reference: every Lok Sabha seat has an id there
(`S19_11`), and a publisher spells states and seats its own way ("Keralam",
"NCT of Delhi", "Guwahati" for the map's "Gauhati"). pair() matches a
publisher's list to the map, state by state, and keeps no list of spellings:

  states   by name; else the map state with the same set of seat names.
  seats    inside a state, by name once case, punctuation and bracketed notes
           ("(SC)", "(ex ...)") are dropped; else the closest spelling, taken
           only when it is close and clearly ahead of the next closest, for
           both names.

Every seat of the map must be paired exactly once, and every seat of the
publisher's list too. Anything else raises Unmatched and pairs nothing: a seat
or a state that cannot be placed is never guessed at, not even when it is the
only one left on each side.

Standard library only.
"""
import difflib
import json
import re
from pathlib import Path

CLOSE = 0.6       # a spelling at least this like the other, on difflib's 0 to 1
AHEAD = 0.15      # and this much more like it than the next closest is


class Unmatched(RuntimeError):
    """The publisher's list and the map could not be paired seat for seat."""


def fold(name):
    """A name as a key: lower case, `&` as `and`, bracketed notes and everything but letters and digits dropped."""
    text = re.sub(r'\([^)]*\)?', ' ', str(name or '').lower()).replace('&', ' and ')
    return re.sub(r'[^a-z0-9]', '', text)


def map_states(data):
    """The atlas map, from data/regions.json and data/geo/ls/*.json:
    {state code: {'names': [...], 'seats': {seat id: seat name}}}."""
    data = Path(data)
    out = {}
    for region in json.loads((data / 'regions.json').read_text(encoding='utf-8'))['regions']:
        path = data / 'geo' / 'ls' / f'{region["code"]}.json'
        if not path.is_file():
            continue
        shapes = [g['properties'] for g in json.loads(path.read_text(encoding='utf-8'))['objects']['pcs']['geometries']]
        seats = {p['unique_id']: p['ls_seat_name'] for p in shapes}
        if len(seats) != len(shapes):
            raise Unmatched(f'{path.name}: two seats of the map share an id')
        names = [region['name'], *region.get('sourceNames', []), *sorted({p['state_ut_name'] for p in shapes if p.get('state_ut_name')})]
        out[region['code']] = {'names': list(dict.fromkeys(names)), 'seats': seats}
    return out


def _place_states(theirs, ours):
    """({their state name: (our state code, how)}, their names not placed, the map's codes not placed)."""
    found, left = {}, dict(ours)
    by_name = {}
    for code, state in ours.items():
        for name in state['names']:
            by_name.setdefault(fold(name), set()).add(code)
    for name in theirs:
        codes = by_name.get(fold(name), set())
        if len(codes) == 1 and next(iter(codes)) in left:
            code = next(iter(codes))
            found[name] = (code, 'name')
            del left[code]
    for name in [n for n in theirs if n not in found]:
        seats = {fold(seat) for seat in theirs[name]}
        same = [code for code, state in left.items() if {fold(seat) for seat in state['seats'].values()} == seats]
        if len(same) == 1:
            found[name] = (same[0], 'seats')
            del left[same[0]]
    return found, [n for n in theirs if n not in found], sorted(left)


def _states(theirs, ours):
    """{their state name: (our state code, how)}. Raises Unmatched unless every state on both sides is placed."""
    found, rest, left = _place_states(theirs, ours)
    if rest or left:
        raise Unmatched(f'states not paired: the publisher\'s {sorted(rest)}, the map\'s {left}')
    return found


def _seats(theirs, ours, where):
    """{our seat id: (their seat name, how)} for one state."""
    if len(set(theirs)) != len(theirs):
        raise Unmatched(f'{where}: the publisher lists a seat twice')
    if len(theirs) != len(ours):
        raise Unmatched(f'{where}: the publisher lists {len(theirs)} seats and the map has {len(ours)}')
    found, mine, yours = {}, dict(ours), list(theirs)
    keys = {}
    for uid, name in ours.items():
        keys.setdefault(fold(name), []).append(uid)
    for name in list(yours):
        uids = keys.get(fold(name), [])
        if len(uids) == 1 and uids[0] in mine:
            found[uids[0]] = (name, 'exact')
            del mine[uids[0]]
            yours.remove(name)
    like = {(name, uid): difflib.SequenceMatcher(None, fold(name), fold(mine[uid])).ratio() for name in yours for uid in mine}

    def clear_best(candidates, score):
        """The one candidate that is close and clearly ahead of every other, or None."""
        ranked = sorted(candidates, key=score, reverse=True)
        if not ranked or score(ranked[0]) < CLOSE or (len(ranked) > 1 and score(ranked[0]) - score(ranked[1]) < AHEAD):
            return None
        return ranked[0]
    pairs = []
    for name in yours:
        uid = clear_best(list(mine), lambda u: like[(name, u)])
        if uid is not None and clear_best(yours, lambda n: like[(n, uid)]) == name:
            pairs.append((name, uid))
    for name, uid in pairs:
        found[uid] = (name, 'spelling')
        del mine[uid]
        yours.remove(name)
    if yours or mine:
        raise Unmatched(f'{where}: seats not paired: the publisher\'s {sorted(yours)}, the map\'s {sorted(mine.values())}')
    return found


def pair(theirs, ours):
    """Pair a publisher's list {state name: [seat names]} with the map (map_states()).

    Returns {'states': {state code: {'name': theirs, 'how': ...}},
             'seats': {seat id: {'state': code, 'name': the map's, 'theirs': theirs, 'how': ...}}}.
    Raises Unmatched unless every seat on both sides is paired exactly once."""
    states = _states(theirs, ours)
    out = {'states': {}, 'seats': {}}
    for name, (code, how) in sorted(states.items(), key=lambda item: item[1][0]):
        out['states'][code] = {'name': name, 'how': how}
        for uid, (seat, seat_how) in sorted(_seats(theirs[name], ours[code]['seats'], f'{code} ({name})').items()):
            out['seats'][uid] = {'state': code, 'name': ours[code]['seats'][uid], 'theirs': seat, 'how': seat_how}
    return out


def pair_each(theirs, ours):
    """As pair(), judged state by state, for a publisher whose seats are asked for one state at a time.

    `theirs` is {state name: [seat names]}, with None for a state whose seats could not be read.
    Returns (the pairing, as pair() gives it, of every state whose seats pair one to one,
             {the map's state code: why none of its seats is paired}).

    A state is left out whole, and no seat of it is guessed at, when its seats could not be read or do
    not pair one to one with the map's. Every state whose seats were read must still be placed, by
    its name or by its set of seats, or Unmatched is raised and nothing is paired: a state that
    cannot be placed could be any of those left. A state whose seats could not be read is placed
    by its name alone; when its name is not the map's, the map's state left over is left out."""
    found, rest, left = _place_states({name: seats or [] for name, seats in theirs.items()}, ours)
    unread = sorted(name for name in rest if theirs[name] is None)
    if sorted(rest) != unread or len(left) != len(unread):
        raise Unmatched(f'states not paired: the publisher\'s {sorted(name for name in rest if theirs[name] is not None)}, the map\'s {left}')
    out = {'states': {}, 'seats': {}}
    left_out = {code: f'no state of the publisher\'s list is placed here: the seats of {unread} could not be read' for code in left}
    for name, (code, how) in sorted(found.items(), key=lambda item: item[1][0]):
        if theirs[name] is None:
            left_out[code] = f'the seats of {name!r} could not be read'
            continue
        try:
            seats = _seats(theirs[name], ours[code]['seats'], f'{code} ({name})')
        except Unmatched as error:
            left_out[code] = str(error)
            continue
        out['states'][code] = {'name': name, 'how': how}
        for uid, (seat, seat_how) in sorted(seats.items()):
            out['seats'][uid] = {'state': code, 'name': ours[code]['seats'][uid], 'theirs': seat, 'how': seat_how}
    return out, left_out
