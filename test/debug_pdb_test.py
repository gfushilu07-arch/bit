"""Cross-platform regression for matching MSVC procedure records."""
from struct import pack
import unittest

from debug_pdb import _procedure_names


def record(kind, name):
    body = pack("<HIIH", kind, 0, 12, 1) + name + b"\0"
    body += b"\0" * (-(len(body) + 2) % 4)
    return pack("<H", len(body)) + body


class ProcedureNames(unittest.TestCase):
    def test_exact_procedures(self):
        symbols = (record(0x1127, b"calc_area_g4") + record(0x1125, b"main_g")
                   + record(0x1126, b"area_g4"))  # S_DATAREF
        self.assertEqual(_procedure_names(symbols), {b"calc_area_g4", b"main_g"})

    def test_truncated_record(self):
        with self.assertRaises(ValueError):
            _procedure_names(record(0x1127, b"calc_area_g4")[:-1])


if __name__ == "__main__":
    unittest.main()
