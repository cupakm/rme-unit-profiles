# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The ARC USB's profile, read as a program reads it, tells what its messages say and yields the messages that
light its keys."""

import unittest

from profiles import Reader, profile, tool

KEYS = 15
FOOTSWITCH_BIT, WHEEL_SHIFT = 15, 16
STEPS_MASK = 0xFF
DATA_BITS, DATA_MASK = 7, 0x7F  # of a MIDI data byte
# arc-words-v1
CONTACT_CLOSED = 0xA0
LAST_KEY_BIT = 14
STEP_FIELD, STEP_SIGN = 0x07, 0x04
LIGHTS, LIGHTS_WITH_LAST = 0xA7, 0xAF
# arc-notes-v1
NOTE_ON, CONTROL_CHANGE = 0x90, 0xB0
WHEEL_CONTROLLER, BACKWARD = 16, 0x40


def value_of_word(status, high, low):
    """The space's value in a word from the unit."""
    steps = (status & STEP_FIELD ^ STEP_SIGN) - STEP_SIGN
    footswitch = status & 0xF0 == CONTACT_CLOSED
    return low | high << DATA_BITS | (status >> 3 & 1) << LAST_KEY_BIT | footswitch << FOOTSWITCH_BIT | (steps & STEPS_MASK) << WHEEL_SHIFT


def value_after_note(value, first_note, status, number, data):
    """The space's value after a message from the unit, the steps those of this message alone."""
    value &= (1 << WHEEL_SHIFT) - 1
    if (status, number) == (CONTROL_CHANGE, WHEEL_CONTROLLER):
        steps = -(data & ~BACKWARD) if data & BACKWARD else data
        return value | (steps & STEPS_MASK) << WHEEL_SHIFT
    bit = 1 << number - first_note
    return value | bit if data else value & ~bit


def lights_word(value):
    return [LIGHTS_WITH_LAST if value >> LAST_KEY_BIT & 1 else LIGHTS, value >> DATA_BITS & DATA_MASK, value & DATA_MASK]


class ArcOnTheWire:
    def read(self, reader, value):
        """The keys held by number, the footswitch and the steps, read by the blocks."""
        geometry = reader.spaces["input"]

        def fields(block_name, param_name):
            block, param = reader.find(block_name, param_name)
            return [tool.field_value(param, geometry, place, value) for place in tool.places(self.profile, block, param, reader.spaces)]

        held = [n for n, down in enumerate(fields("keys", "held"), 1) if down]
        return held, *fields("footswitch", "closed"), *fields("wheel", "steps")

    def lights(self, reader, block_name, param_name, lit):
        """The value of a space of lights with these keys, by number, in it."""
        names = [channel["name"] for channel in tool.channels(self.profile, "keys")]
        _block, param = reader.find(block_name, param_name)
        return sum(reader.value(reader.place(block_name, param_name, names[n - 1]), param, 1) for n in lit)

    def first_note(self, space):
        return int(self.notes.transport["spaces"][space]["first_note"], 16)

    def test_words_from_the_unit(self):
        seen = {(0xB0, 0x00, 0x00): ([], 0, 0), (0xB0, 0x00, 0x02): ([2], 0, 0), (0xB0, 0x01, 0x00): ([8], 0, 0),
                (0xB0, 0x10, 0x00): ([12], 0, 0), (0xB0, 0x40, 0x00): ([14], 0, 0), (0xB8, 0x00, 0x00): ([15], 0, 0),
                (0xB8, 0x00, 0x01): ([1, 15], 0, 0), (0xA0, 0x00, 0x00): ([], 1, 0), (0xA0, 0x00, 0x08): ([4], 1, 0),
                (0xB1, 0x00, 0x00): ([], 0, 1), (0xB2, 0x00, 0x00): ([], 0, 2), (0xB7, 0x00, 0x00): ([], 0, -1),
                (0xB6, 0x00, 0x00): ([], 0, -2), (0xB4, 0x00, 0x00): ([], 0, -4)}
        for word, state in seen.items():
            with self.subTest(word=bytes(word).hex(" ")):
                self.assertEqual(self.read(self.words, value_of_word(*word)), state)

    def test_notes_from_the_unit(self):
        value = 0
        for message, state in [((NOTE_ON, 0x36, 0x7F), ([1], 0, 0)), ((NOTE_ON, 0x44, 0x7F), ([1, 15], 0, 0)),
                               ((NOTE_ON, 0x36, 0x00), ([15], 0, 0)), ((NOTE_ON, 0x45, 0x7F), ([15], 1, 0)),
                               ((CONTROL_CHANGE, 0x10, 0x01), ([15], 1, 1)), ((CONTROL_CHANGE, 0x10, 0x0A), ([15], 1, 10)),
                               ((CONTROL_CHANGE, 0x10, 0x48), ([15], 1, -8)), ((NOTE_ON, 0x45, 0x00), ([15], 0, 0)),
                               ((NOTE_ON, 0x44, 0x00), ([], 0, 0)), ((NOTE_ON, 0x3E, 0x7F), ([9], 0, 0))]:
            value = value_after_note(value, self.first_note("input"), *message)
            with self.subTest(message=bytes(message).hex(" ")):
                self.assertEqual(self.read(self.notes, value), state)

    def test_words_light_the_keys(self):
        seen = {(): [0xA7, 0x00, 0x00], (1,): [0xA7, 0x00, 0x01], (7,): [0xA7, 0x00, 0x40], (8,): [0xA7, 0x01, 0x00],
                (9,): [0xA7, 0x02, 0x00], (13,): [0xA7, 0x20, 0x00], (14,): [0xA7, 0x40, 0x00], (15,): [0xAF, 0x00, 0x00],
                (2, 3, 15): [0xAF, 0x00, 0x06]}
        for lit, word in seen.items():
            self.assertEqual(lights_word(self.lights(self.words, "lights", "lit", lit)), word)

    def test_notes_light_the_keys_and_make_them_blink(self):
        for block, param, velocity in (("lights", "lit", 0x7F), ("blinking", "blinks", 0x01)):
            carrier = self.notes.transport["spaces"][block]
            self.assertEqual(int(carrier["velocity"], 16), velocity)
            notes = [self.first_note(block) + self.lights(self.notes, block, param, [n]).bit_length() - 1 for n in range(1, KEYS + 1)]
            self.assertEqual(notes, list(range(0x36, 0x45)))

    def test_words_make_nothing_blink(self):
        self.assertNotIn("blinking", self.words.spaces)

    def test_the_messages_around_a_session(self):
        def sent(reader, key):
            messages = self.profile["sessions"][reader.transport["session"]].get(key, [])
            return [bytes.fromhex(f"{reader.transport['midi']['header']} {message} F7") for message in messages]

        start, end, middle = (bytes([0xF0, 0x00, 0x20, 0x0D, 0x70, command, 0xF7]) for command in (0x12, 0x11, 0x13))
        self.assertEqual(sent(self.words, "open"), [end, middle, start])
        self.assertEqual(sent(self.words, "close"), [end])
        self.assertEqual(sent(self.notes, "open"), [end])


class ArcProfile(ArcOnTheWire, unittest.TestCase):
    profile = profile("arc-usb")
    words, notes = Reader(profile, "words"), Reader(profile, "notes")

    def test_directly_on_the_ucx2_the_same_keys_are_bits_of_its_registers(self):
        """Key n of this profile and its bit in the interface's registers."""
        ucx2 = profile("fireface-ucx-ii")
        registers = Reader(ucx2, "cc")
        through = next(t["through"] for t in self.profile["transports"] if t["mode"] == "through")
        seen = {"Snap 1": 0x0001, "Mono": 0x0100, "Vol Ph 1": 0x0200, "Vol Ph 2": 0x0400, "Ext Inp": 0x0800,
                "Talkback": 0x1000, "Speaker B": 0x2000, "Dim": 0x4000}
        for key, bit in seen.items():
            self.assertEqual(registers.register(through["blocks"]["lights"], "lit", 1, key), (0x3E02, bit))
            place = registers.place(through["blocks"]["keys"], "held", key, writing=False)
            self.assertEqual((place.address, 1 << place.bits.start), (0x3084, bit))


if __name__ == "__main__":
    unittest.main()
