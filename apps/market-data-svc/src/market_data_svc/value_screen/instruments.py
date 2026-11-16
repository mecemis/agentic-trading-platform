"""Telling a company's shares from the other things it has listed.

SEC keys financial facts to a filer, not to a security, and the Nasdaq universe
lists every line a filer has on the exchange. So Prudential's preferred series,
Chimera's senior notes and Alphabet's 1/20th depositary shares all inherit the
issuer's entire income statement — against their own, far smaller market
capitalisation.

The first run of the US screen was almost entirely this. Its top of the list was
MGRD, RZC, PRS, PRH, ACGLN — a preferred series and four notes — each carrying
its parent's full earnings over a fraction of its parent's market value, and
each therefore reading as spectacularly cheap. Two of them had identical quality
and safety scores, which is the tell: they are the same company twice.

The test is the security description the exchange itself publishes, not the
shape of the ticker. Ticker shape has already misled this platform once, and the
description is a fact from the source rather than an inference about it.

It is a DENY list rather than an allow list, and that is a decision the data
forced. An allow list on "Common Stock" drops Visa, AT&T, TSMC and ASML, whose
descriptions are simply the company name or a foreign-listing phrasing. The
things that are definitively not common equity, on the other hand, say so:
preferred, notes, debentures, warrants, rights, units, a named percentage
series, or depositary shares representing a fraction of another share.
"""

from __future__ import annotations

import re

#: Definitively not a company's ordinary equity. Word boundaries matter: "Notes"
#: must not match "Notestein", and "Unit" must not match "United".
_NOT_COMMON_EQUITY = re.compile(
    r"""
      preferred
    | \b notes? \b
    | debenture
    | warrant
    | \b rights? \b
    | \b units? \b
    | % \s* series
    | depositary \s+ shares? \s+ representing
    | \b zones \b
    | capital \s+ securities
    """,
    re.IGNORECASE | re.VERBOSE,
)


def is_common_equity(description: str | None) -> bool:
    """Whether a listed line is the company's ordinary shares.

    A missing description is treated as ordinary equity: 296 lines in the
    universe carry only a company name, and nearly all of them are the common
    stock. Excluding them would cost more real companies than the handful of
    exotic instruments it would catch — and the gates downstream still refuse
    anything whose numbers do not hold together.
    """
    if not description:
        return True
    return not _NOT_COMMON_EQUITY.search(description)
