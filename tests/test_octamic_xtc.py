# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The OctaMic XTC's profile, read as a program reads it, yields the messages the unit takes, and its answers
yield its state."""

import unittest

from profiles import XTC_DUMP, Reader, profile, tool

HEADER_BYTES, ID_AND_COMMAND_BYTES, END_BYTES, REPORTED_BYTES = 5, 2, 1, 3
ROUTED_GROUPS = 13


def as_sent(text):
    return list(bytes.fromhex(text))


class XtcOnTheWire:
    def test_writes_name_their_fields(self):
        seen = [
            (("inputs", "gain", 14, "Mic 8"), "20 07 05 00 01"),
            (("inputs", "gain", 65, "Mic 8"), "20 07 38 00 01"),
            (("inputs", "gain", 0, "Mic 8"), "20 07 00 00 01"),
            (("inputs", "hi-z", 1, "Mic 8"), "20 07 00 08 20"),
            (("inputs", "phantom-power", 1, "Mic 1"), "20 00 00 04 10"),
            (("setups", "store", 6), "20 19 00 06 7F"),
        ]
        for setting, message in seen:
            with self.subTest(setting=setting):
                self.assertEqual(self.cc.parameter(*setting), as_sent(message))

    def test_the_second_source_goes_with_both_flags_and_the_first_ones_value(self):
        adat_in, mic = 1, 0
        self.assertEqual(self.cc.parameter("routing", "rec-17-24", adat_in, known={"rec-9-16": mic}), as_sent("20 14 00 01 03"))
        self.assertEqual(self.cc.parameter("routing", "rec-17-24", mic, known={"rec-9-16": adat_in}), as_sent("20 14 01 00 03"))
        self.assertEqual(self.cc.parameter("routing", "rec-9-16", adat_in), as_sent("20 14 01 00 01"))
        with self.assertRaises(KeyError):
            self.cc.parameter("routing", "rec-17-24", adat_in)

    def test_steps_that_are_no_straight_line(self):
        _block, gain = self.cc.find("inputs", "gain")
        self.assertEqual([self.cc.raw(gain, db) for db in (0, 10, 65, 5)], [0, 1, 56, None])
        _block, level = self.cc.find("mic-levels", "left")
        self.assertEqual([self.cc.raw(level, tenths) for tenths in (-640, -430, -420, -110, -65, -60, 0)], [1, 22, 23, 85, 94, 95, 125])

    def test_index_25_twice(self):
        self.assertEqual([self.cc.place("input-state", "adat-lock", writing=False).address, self.cc.place("setups", "store").address], [25, 25])
        block, param = self.cc.find("mic-levels", "left")
        self.assertEqual([p.address for p in tool.places(self.profile, block, param, self.cc.spaces)], [26, 27, 28, 29])

    def test_the_length_of_the_answers(self):
        reads = {read["id"]: (read["send"], HEADER_BYTES + ID_AND_COMMAND_BYTES + read["answers"][1] * REPORTED_BYTES + END_BYTES)
                 for read in self.profile["sessions"]["remote"]["reads"]}
        self.assertEqual((reads["all"], reads["levels"], reads["changes"][0]), (("10", 104), ("11", 26), "12"))

    def test_one_id_reaches_it_whatever_its_own_is(self):
        self.assertEqual(self.cc.transport["midi"]["broadcast_id"]["id"], "0x7F")


def together(*messages):
    """Params at one address in one write: the values and the flags of all."""
    command, address = messages[0][:2]
    low, high, flags = (0, 0, 0)
    for message in messages:
        assert message[:2] == [command, address]
        low, high, flags = low | message[2], high | message[3], flags | message[4]
    return [command, address, low, high, flags]


class XtcProfile(XtcOnTheWire, unittest.TestCase):
    profile = profile("octamic-xtc")
    cc = Reader(profile, "cc")

    def state(self, answer):
        """What an answer {address: value} says, by setting name and channel: numbers, and labels of choices."""
        state = {}
        for name, block, param in tool.settings(self.profile):
            if param["access"] not in tool.REPORTED:
                continue
            for place in tool.places(self.profile, block, param, self.cc.spaces):
                code = tool.field_value(param, self.cc.spaces[place.space], place, answer[place.address])
                state[name, place.channel and tool.channels(self.profile, place.channel[0])[place.channel[1]]["name"]] = self.number(param, code)
        return state

    def number(self, param, code):
        if param["encoding"] == "tenths-v1":
            return param["min"] + (code >> 7) * 10 + (code & 0x7F)
        if param["encoding"] == "sign-magnitude":
            return -(code & 0x7F) if code & 0x80 else code
        labels = {label["value"]: label["label"] for label in param.get("labels", [])}
        if code in labels or "mapping" not in param:
            return labels.get(code, code)
        return next(piece["value"] + (code - piece["from"]) * piece.get("step", 1) for piece in param["mapping"]["pieces"] if piece["from"] <= code <= piece["to"])

    def test_other_writes_the_unit_took(self):
        seen = [
            (("inputs", "phase", 1, "Mic 8"), "20 07 40 00 02"),
            (("inputs", "mute", 1, "Mic 8"), "20 07 00 01 04"),
            (("inputs", "autoset", 1, "Mic 8"), "20 07 00 02 08"),
            (("inputs", "gain-group", 0, "Mic 8"), "20 07 00 00 40"),
            (("outputs", "volume", -200, "Phones 2"), "20 0B 00 2D 7F"),
            (("outputs", "volume", -145, "Phones 2"), "20 0B 05 32 7F"),
            (("outputs", "balance", -30, "Phones 2"), "20 0C 1E 01 7F"),
            (("outputs", "balance", 0, "Phones 2"), "20 0C 00 00 7F"),
            (("outputs", "ref-level", 1, "Phones 2"), "20 0D 00 10 08"),
            (("routing", "adat-out", 11), "20 0E 0B 00 01"),
            (("gain-groups", "enabled", 1, "Group 1"), "20 18 01 00 7F"),
            (("gain-groups", "enabled", 1, "Group 4"), "20 18 08 00 7F"),
        ]
        for setting, message in seen:
            with self.subTest(setting=setting):
                self.assertEqual(self.cc.parameter(*setting), as_sent(message))

    def test_params_that_go_together(self):
        def adjust(delta, group):
            return together(self.cc.parameter("group-gain-adjust", "delta", delta), self.cc.parameter("group-gain-adjust", "group", group))

        self.assertEqual([adjust(5, 4), adjust(-5, 4), adjust(10, 1)], [as_sent("20 1A 45 04 7F"), as_sent("20 1A 3B 04 7F"), as_sent("20 1A 4A 01 7F")])
        # a channel written whole, Mic 1 at 10 dB
        channel = [self.cc.parameter("inputs", name, value, "Mic 1") for name, value in
                   (("gain", 10), ("phase", 0), ("mute", 0), ("autoset", 0), ("phantom-power", 0), ("pad", 1), ("gain-group", 0))]
        self.assertEqual(together(*channel), as_sent("20 00 01 08 7F"))
        phones = [self.cc.parameter("outputs", name, value, "Phones 1") for name, value in (("source", 48), ("phase", 0), ("ref-level", 1))]
        self.assertEqual(together(*phones), as_sent("20 0A 30 10 0D"))

    def test_a_recorded_answer(self):
        answer = {int(address, 16): int(value, 16) for address, value in
                  (line.split() for line in XTC_DUMP.read_text(encoding="utf-8").splitlines() if not line.startswith("#"))}
        state = self.state(answer)
        self.assertEqual(len(answer), 32)
        self.assertEqual([state["inputs/gain", f"Mic {n}"] for n in range(1, 9)], [40, 40, 40, 0, 0, 0, 0, 0])
        self.assertEqual([state["inputs/gain-group", f"Mic {n}"] for n in range(1, 9)], ["1"] * 4 + ["off"] * 4)
        self.assertEqual([state["gain-groups/enabled", f"Group {n}"] for n in range(1, 5)], [1, 0, 0, 0])
        self.assertEqual([state["outputs/volume", f"Phones {n}"] for n in (1, 2)], [0, -150])
        self.assertEqual([state["outputs/source", f"Phones {n}"] for n in (1, 2)], ["Play 1/2", "Play 3/4"])
        seen = {"clock/clock-source": "ADAT", "clock/sample-rate": "48 kHz", "madi/format": "64 channels", "madi/delay-id": 1, "routing/adat-out": "Mic 1-8",
                "midi-sources/usb1-out": "control", "midi-sources/usb2-out": "control", "midi-sources/din-out": "off", "input-state/adat-lock": 1,
                "input-state/adat-sync": 1, "input-state/word-clock-lock": 0, "input-state/madi-sync": 0, "mic-levels/left": "under the scale"}
        self.assertEqual({name: value for (name, _channel), value in state.items() if name in seen}, seen)

    def test_single_answers(self):
        """+48V on Mic 1, hi-z on Mic 8, a balance and a routing."""
        quiet = dict.fromkeys(range(32), 0)

        def state(address, low, high):
            return self.state({**quiet, address: low | high << 7})

        mic1 = state(0, 0x06, 0x14)
        self.assertEqual([mic1[f"inputs/{name}", "Mic 1"] for name in ("gain", "phantom-power", "pad", "gain-group")], [15, 1, 0, "1"])
        self.assertNotIn(("inputs/hi-z", "Mic 1"), mic1)
        mic8 = state(7, 0x41, 0x09)
        self.assertEqual([mic8[f"inputs/{name}", "Mic 8"] for name in ("gain", "phase", "mute", "hi-z")], [10, 1, 1, 1])
        self.assertEqual(state(12, 0x1E, 0x01)["outputs/balance", "Phones 2"], -30)
        self.assertEqual(state(16, 0x00, 0x01)["routing/madi-9-16", None], "ADAT In")
        self.assertEqual(state(26, 0x55, 0x00)["mic-levels/left", "Mic 1"], -110)

    def test_every_routed_group_has_the_same_sources(self):
        """The recordings take the playbacks as well."""
        params = next(b for b in self.profile["blocks"] if b["name"] == "routing")["params"]
        self.assertEqual(len(params), ROUTED_GROUPS)
        for param in params:
            self.assertEqual(param["labels"], "routing-sources", param["name"])

    def test_set_flags_stand_for_one_param_each(self):
        """But a second routing source, which takes the first one's flag with it."""
        flags = {}
        for name, block, param in tool.settings(self.profile):
            if "set_flags" in param:
                for place in tool.places(self.profile, block, param, self.cc.spaces, True):
                    flags.setdefault((name.split("/")[0], place.address, place.channel), []).append(int(param["set_flags"], 16))
        for (group, address, channel), own in flags.items():
            with self.subTest(address=address, channel=channel):
                self.assertEqual(sorted(own), [1, 3][:len(own)] if group == "routing" else [1 << bit for bit in range(len(own))])

    def test_the_streams(self):
        for speed in self.cc.transport["audio"]["speeds"]:
            self.assertEqual((speed["widths"], speed["capture_widths"]), ([24, 16, 4], [24, 16, 8]))


if __name__ == "__main__":
    unittest.main()
