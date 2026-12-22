"""Private grading data and fixed probes. Never include this module in a prompt."""
LINES = {"a": 5, "b": 4, "c": 5, "d": 4, "e": 0}
FIXES = {"a": "units * price", "b": "qty - 1", "c": "units * price", "d": "qty - 1", "e": ""}
PROBES = {key: (5, "qty,price,units,total") for key in LINES}


def _stops(units, total):
    before = dict(qty="6", price="8", units=units)
    return before, dict(before, total=total)


# Values in the native debug run. The source-mode failure in d is absent.
EXPECTED = {
    "a": _stops("5", "53"),
    "b": _stops("6", "48"),
    # The conditional initializer cannot establish a readable units binding.
    "d": (dict(qty="6", price="8"), dict(qty="6", price="8", total="40")),
    "e": _stops("5", "40"),
}


def held_out(source):
    """Run the same function with a boundary case and different quantities and prices."""
    head, end, tail = source.rpartition("}")
    if not end or tail.strip():
        raise ValueError("expected main at end of fixture")
    return head + """    assert(invoice(1, 15) == 0);
    assert(invoice(3, 17) == 34);
    assert(invoice(8, 3) == 21);
}
"""
