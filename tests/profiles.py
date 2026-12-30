# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""What the tests share: the tool, the profiles, and a small reader that turns a setting and a value into the
message a program would send."""

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "rme_unit_profile.py"
UCX2_DUMP = ROOT / "tests" / "data" / "fireface-ucx-ii-dump.txt"
XTC_DUMP = ROOT / "tests" / "data" / "octamic-xtc-dump.txt"
RAYDAT_READINGS = ROOT / "tests" / "data" / "raydat-readings.json"

sys.dont_write_bytecode = True  # no cache lands in the source tree
spec = importlib.util.spec_from_file_location("rme_unit_profile", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

PROFILES = {path.stem: path for path in sorted((ROOT / "profiles").glob("*.json"))}


def profile(unit):
    return json.loads(PROFILES[unit].read_text(encoding="utf-8"))


# A program's side --------------------------------------------------------------------------------


class Reader:
    """Reads one profile on one of its transports."""

    def __init__(self, whole, transport):
        self.profile = whole
        self.transport = next(t for t in whole["transports"] if t["id"] == transport)
        self.spaces = tool.spaces_of(self.transport)

    def find(self, block_name, param_name, kind=None):
        for _name, block, param in tool.on_transport(self.profile, self.transport):
            if (block["name"], param["name"]) == (block_name, param_name) and (kind is None or kind in param["kinds"]):
                return block, param
        raise KeyError(f"{block_name}.{param_name}")

    def index(self, name, channel):
        return next(n for n, entry in enumerate(tool.channels(self.profile, name)) if entry["name"] == channel)

    def place(self, block_name, param_name, channel=None, element=None, writing=True, kind=None):
        """Where a setting lies: its first Place."""
        block, param = self.find(block_name, param_name, kind)
        wanted = None if channel is None else (block["instances"], self.index(block["instances"], channel))
        part = 0 if element is None else self.index(param["elements"], element)
        return next(p for p in tool.places(self.profile, block, param, self.spaces, writing) if p.channel == wanted and p.element == part)

    def raw(self, param, number):
        """The field value of a number, None where the param has none for it."""
        if param["encoding"] == "tenths-v1":
            whole, tenths = divmod(number - param["min"], 10)
            return whole << 7 | tenths
        if param["encoding"] == "sign-magnitude":
            return abs(number) | (1 << param["field"]["width"] - 1 if number < 0 else 0)
        if "mapping" not in param:
            return number
        for piece in param["mapping"]["pieces"]:
            steps, rest = divmod(number - piece["value"], piece.get("step", 1))
            if rest == 0 and 0 <= steps <= piece["to"] - piece["from"]:
                return piece["from"] + steps
        return None

    def value(self, place, param, number):
        """The space's value with the setting in it and the bits its `when` wants."""
        field = self.raw(param, number) & (1 << len(place.bits)) - 1
        return field << place.bits.start | sum(value << bit for (_place, bit), value in place.when.items())

    def request(self, block_name, param_name, number, channel=None, element=None):
        """A write as a vendor request: (request, wValue, wIndex)."""
        _block, param = self.find(block_name, param_name)
        place = self.place(block_name, param_name, channel, element)
        carrier = self.transport["spaces"][place.space]
        value, request = self.value(place, param, number), int(carrier["request"], 16)
        if carrier["by"] == "masked-request":
            field = sum(1 << bit for bit in place.bits)
            masks = [int(mask, 16) for mask in carrier["masks"] if int(mask, 16) & field == field]
            return request, value, min(masks, key=ones)
        low = carrier.get("value_bits", 16) - 16
        return request, value >> low, place.address | (value & (1 << low) - 1) << carrier.get("low_bits_shift", 0)

    def along(self, block, param, place, goes, known):
        """The values of the block's other params that this write sets too; a KeyError where one is not known."""
        value = 0
        for other in tool.params_of(self.profile, block):
            if other["name"] == param["name"] or not goes(other):
                continue
            for there in tool.places(self.profile, block, other, self.spaces, True):
                if (there.address, there.channel, there.when) == (place.address, place.channel, place.when):
                    value |= self.value(there, other, known[other["name"]])
        return value

    def register(self, block_name, param_name, number, channel=None, element=None, kind=None, known=None):
        """A write as a register and its value; known: the values of what else lies in the register."""
        block, param = self.find(block_name, param_name, kind)
        place = self.place(block_name, param_name, channel, element, kind=kind)
        others = 0 if element is not None else self.along(block, param, place, lambda _other: True, known or {})
        return place.address, self.value(place, param, number) | others

    def parameter(self, block_name, param_name, number, channel=None, known=None):
        """A write as the bytes of an XTC's parameter message after its device id; known: the values of the
        params whose flags it carries too."""
        block, param = self.find(block_name, param_name)
        place = self.place(block_name, param_name, channel)
        flags = int(param.get("set_flags", "0x7F"), 16)

        def carries_its_flag(other):
            return "set_flags" in param and "set_flags" in other and int(other["set_flags"], 16) & ~flags == 0

        value = self.value(place, param, number) | self.along(block, param, place, carries_its_flag, known or {})
        set_command = int(self.transport["spaces"][place.space]["set"], 16)
        return [set_command, place.address, value & 0x7F, value >> 7, flags]

    def start_mask(self, slots):
        """The start request's (wValue, wIndex) for playback slots counted from 1."""
        first = self.transport["audio"]["first_slot_bit"]
        mask = sum(1 << first + slot - 1 for slot in slots)
        return mask >> 16, mask & 0xFFFF

    def packet_bytes(self, speed, direction):
        """The packet size of each lane."""
        return [len(tool.expand(lane[direction])) * speed["frames_per_packet"] * 4 for lane in speed["lanes"]]


def ones(word):
    """The number of one bits."""
    return format(word, "b").count("1")


def register_word(register, value):
    """rme-register-word: the parity bit makes the ones odd."""
    word = register << 16 | value
    return word | (ones(word) + 1) % 2 << 31


def pitch_words(percent):
    """rme-pitch-v1 as docs/codecs.md has it."""
    periods = [int(1.6e9 * 256 / round(rate * (1 + percent / 100))) for rate in (32000, 44100, 48000)]
    return [*periods, 32000 * 256]


def input_on(reader):
    """The request before the first read of the DIN input: (request, wValue, wIndex)."""
    request = reader.transport["din_midi"]["input_on"]
    return tuple(int(request[key], 16) for key in ("request", "value", "index"))
