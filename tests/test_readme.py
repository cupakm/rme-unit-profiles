# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The README and the unit pages: the tables are those of the profiles, the example does what the text says, and links lead somewhere."""

import json
import re
import unittest

from profiles import PROFILES, ROOT, Reader, profile, register_word, tool

README = tool.README.read_text(encoding="utf-8")
SEVEN_BITS, WORD_GROUPS = 7, 5


def code_of(language):
    return re.findall(rf"```{language}\n(.*?)```", README, re.DOTALL)


class Tables(unittest.TestCase):
    """Stale? Run tools/rme_unit_profile.py tested."""

    whole = tuple(profile(unit) for unit in PROFILES)

    def test_the_page_is_the_profiles_evidence(self):
        self.assertEqual(tool.TESTED_PAGE.read_text(encoding="utf-8"), tool.tested_page(self.whole))

    def test_the_readme_has_the_same_table(self):
        self.assertEqual(README, tool.with_summary(README, self.whole))

    def test_no_evidence_is_left_out(self):
        for whole in self.whole:
            counted = sum(len(entries) for _part, entries in tool.tested_parts(whole))
            self.assertEqual(counted, json.dumps(whole).count('"evidence": {'), whole["unit"]["id"])


class Example(unittest.TestCase):
    whole = profile("fireface-ucx-ii")

    def test_the_lines_shown_are_the_profiles(self):
        shown = json.loads(code_of("json")[0])
        block = next(block for block in self.whole["blocks"] if block["name"] == shown["name"])
        volume = next(param for param in block["params"] if param.get("name") == "volume")
        self.assertEqual(shown, {**{key: value for key, value in block.items() if key != "note"}, "params": [{key: value for key, value in volume.items() if key != "evidence"}]})

    def test_the_messages(self):
        reader = Reader(self.whole, "cc")
        register, value = reader.register("outputs", "volume", -100, "ADAT 7")
        word = register_word(register, value & 0xFFFF)
        packed = bytes(word >> SEVEN_BITS * group & 0x7F for group in range(WORD_GROUPS))
        registers = reader.transport["spaces"]["registers"]
        sysex = bytes.fromhex(reader.transport["midi"]["header"]) + bytes([registers["sub_id"]]) + packed + b"\xf7"
        for shown in (f"0x{register:04X}", f"0x{value & 0xFFFF:04X}", f"0x{word:08X}", word.to_bytes(4, "little").hex(" ").upper(), sysex.hex(" ").upper()):
            self.assertIn(f"`{shown}`", README)

class Links(unittest.TestCase):
    def test_every_file_linked_is_there(self):
        for page in (tool.README, *(ROOT / "docs").glob("*.md")):
            for target in re.findall(r"\]\((?!https?:)([^)#]+)", page.read_text(encoding="utf-8")):
                self.assertTrue((page.parent / target).exists(), f"{page.name}: {target}")

    def test_every_unit_has_its_page(self):
        for unit in PROFILES:
            self.assertTrue((ROOT / "docs" / f"{unit}.md").exists(), unit)


if __name__ == "__main__":
    unittest.main()
