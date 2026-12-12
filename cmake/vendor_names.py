"""Build sparse Unicode filename keys with Python's reference case folding rules."""
from pathlib import Path
import sys
import unicodedata as u

# NFC equality is equivalent to NFD equality. Store only the individual
# expansions and combining classes; the reader reorders across boundaries.
rows = []
for cp in range(0x110000):
    char = chr(cp)
    folded = u.normalize("NFD", char.casefold())
    order = u.combining(char)
    if order or folded != char:
        rows.append((cp, order, [ord(c) for c in folded]))
width = max(len(seq) for _, _, seq in rows)
with Path(sys.argv[1]).open("w", encoding="ascii", newline="\n") as out:
    print("// Generated from Unicode", u.unidata_version, "by cmake/vendor_names.py", file=out)
    print("struct Fold { unsigned code, order, parts[%d]; };" % width, file=out)
    print("static constexpr Fold folds[] = {", file=out)
    for cp, order, seq in rows:
        print("    {%d, %d, {%s}}," % (cp, order, ",".join(map(str, seq))), file=out)
    print("};", file=out)
