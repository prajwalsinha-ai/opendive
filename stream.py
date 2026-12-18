"""Streaming commands: act on each clause as it completes.

Other agents wait for the full sentence, then plan. Opendive
splits a partial transcript into clauses as they finish, so
"open Chrome" executes while the user is still saying "and
then open YouTube and play lofi beats".

A clause is complete when a connector follows it ("and then",
"then", "and", a comma, a full stop) or when the transcript
ends. Partial words at the tail are held back until they
settle, because speech recognition revises its last words.
"""

import re

CONNECTORS = (" and then ", " then ", " after that ", " and ",
              ", ", ". ", "; ")


def split_clauses(text, final=False):
    """Return (complete_clauses, remainder).

    With final=True the remainder counts as a clause too.
    """
    clauses = []
    rest = " " + text.strip() + " "
    while True:
        cut = None
        for connector in CONNECTORS:
            idx = rest.lower().find(connector, 1)
            if idx > 0 and (cut is None or idx < cut[0]):
                cut = (idx, len(connector))
        if cut is None:
            break
        idx, length = cut
        clause = rest[:idx].strip(" ,.;")
        if clause:
            clauses.append(clause)
        rest = " " + rest[idx + length:].strip() + " "
    remainder = rest.strip(" ,.;")
    if final and remainder:
        clauses.append(remainder)
        remainder = ""
    return clauses, remainder


class ClauseStream:
    """Feed partial transcripts, get back newly complete clauses.

    Speech recognition revises: "open chrome and then open you"
    becomes "open chrome and then open youtube". Clauses already
    emitted are never taken back, which is why only clauses
    followed by a connector are emitted early. The tail is
    always held until the next update or finish().
    """

    def __init__(self):
        self.emitted = []
        self._seen_text = ""

    def feed(self, partial_text):
        clauses, _ = split_clauses(partial_text, final=False)
        new = clauses[len(self.emitted):]
        # Guard against recogniser revisions changing an emitted
        # clause: if the prefix no longer matches, emit nothing
        # new this round rather than acting on a contradiction.
        if clauses[:len(self.emitted)] != self.emitted:
            return []
        self.emitted.extend(new)
        self._seen_text = partial_text
        return new

    def finish(self, final_text=None):
        text = final_text if final_text is not None else self._seen_text
        clauses, _ = split_clauses(text, final=True)
        new = clauses[len(self.emitted):]
        if clauses[:len(self.emitted)] != self.emitted:
            # Revision changed history; only run the final clause
            # if it was never emitted in any form.
            new = [c for c in clauses if c not in self.emitted]
        self.emitted.extend(new)
        return new
