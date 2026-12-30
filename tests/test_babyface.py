# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The first-generation Babyface's profile, read as a program reads it, yields its requests and packets."""

import math
import struct
import unittest

from profiles import Reader, input_on, pitch_words, profile, tool

UNITY = 0x8000
KNOB_REPORT_BYTES = 8


def gain(decibels):
    return round(UNITY * 10 ** (decibels / 20))


class BabyfaceOnTheWire:
    def test_gains_split_over_value_and_index(self):
        self.assertEqual(self.usb.request("mixer-gains", "playback-gain", UNITY, "ADAT 3", "ADAT 3"), (0x12, 0x2000, 0x00A0))
        self.assertEqual(self.usb.request("mixer-gains", "playback-gain", gain(-3.0103), "AN 1", "AN 1"), (0x12, 0x16A0, 0x800A))
        self.assertEqual(self.usb.request("volumes", "volume", UNITY, "ADAT 3"), (0x12, 0x2000, 0x03E6))
        self.assertEqual([self.usb.place("volumes", "volume", name).address for name in ("ADAT 7", "ADAT 8", "FX Send L")], [0x3EA, 0x3EB, 0x3EC])

    def test_the_effects_return_is_a_source_of_the_mixer(self):
        self.assertEqual(self.usb.place("mixer-gains", "playback-gain", "AN 2", "FX Return L").address, 1 * 24 + 22)

    def test_gain_steps(self):
        _block, param = self.usb.find("preamp-gains", "gain")
        self.assertEqual([self.usb.raw(param, db) for db in (0, 9, 12, 30, 60, 7)], [0, 1, 2, 8, 18, None])
        self.assertEqual(self.usb.request("preamp-gains", "gain", 30, "AN 2"), (0x1A, 8, 1))

    def test_preamp_switches_share_a_word(self):
        self.assertEqual(self.usb.request("preamp-switches", "phantom-power", 1, "AN 1"), (0x17, 0x0001, 0x003F))
        self.assertEqual(self.usb.request("preamp-switches", "phantom-power", 1, "AN 2"), (0x17, 0x0002, 0x003F))
        self.assertEqual(self.usb.request("preamp-switches", "hi-z", 1, "AN 2"), (0x17, 0x0010, 0x003F))

    def test_loopback_counts_the_inputs(self):
        for number, name in enumerate(("AN 1", "AN 2", "AS 1", "AS 2", "ADAT 3", "ADAT 4", "ADAT 5", "ADAT 6", "ADAT 7", "ADAT 8")):
            self.assertEqual(self.usb.request("loopback", "loopback", 1, name), (0x15, 1, number))
            self.assertEqual(self.usb.index("inputs", name), number)

    def test_the_channels_of_the_faster_speed(self):
        lane = self.usb.transport["audio"]["speeds"][1]["lanes"][0]
        self.assertEqual(self.slots("inputs", lane["capture"]), ["AN 1", "AN 2", "AS 1", "AS 2", "ADAT 3", "ADAT 4", "FX Send L", "FX Send R"])
        self.assertEqual(self.slots("playbacks", lane["playback"]),
                         ["AN 1", "AN 2", "PH 3", "PH 4", "AS 1", "AS 2", "ADAT 3", "ADAT 4", "FX Return L", "FX Return R"])

    def slots(self, channel_list, runs):
        return [tool.channels(self.profile, channel_list)[n]["name"] for n in tool.expand(runs)]

    def test_the_start_mask(self):
        seen = {(1, 2): (0x0000, 0xC000), (3, 4): (0x0003, 0x0000), (5, 6): (0x000C, 0x0000), (13, 14): (0x0C00, 0x0000)}
        for slots, mask in seen.items():
            self.assertEqual(self.usb.start_mask(slots), mask)

    def test_midi_input_is_switched_on_as_on_the_ucx2(self):
        self.assertEqual(input_on(self.usb), (0x10, 0x0800, 0x0800))

    def test_the_level_transfer_is_full(self):
        levels = self.usb.transport["levels"]
        channels = sum(len(tool.level_channels(self.profile, block)) for block in self.profile["levels"]["blocks"])
        self.assertEqual((levels["rms"]["step"] * channels, levels["peak"]["at"] + levels["peak"]["step"] * channels), (levels["peak"]["at"], levels["bytes"]))

    def test_the_knob_tells_its_reports_apart(self):
        _block, param = self.usb.find("knob-out", "knob-level")
        self.assertEqual([self.usb.raw(param, tenths) for tenths in (0, -920, 60)], [0xF3, 0x3B, 0xFF])
        place = self.usb.place("knob-out", "knob-level", "AN 1", writing=False)
        self.assertEqual((place.bits.start, len(place.bits), place.when[0, 48], place.when[0, 49]), (32, 8, 1, 0))


# docs/codecs.md, EQ and low cut --------------------------------------------------------------------

EQ_WORDS = 16
ONE = 1 << 27
LARGEST_WORD = 0x7FFFFFFF
SECTION_SHARES = (1, 0.655, 0.528, 0.457)
FLOAT_ERROR = 100  # in the last places of a word: the packets below are computed in single precision
FLAT = {f"eq-band{band}-{setting}": value for band in (1, 2, 3) for setting, value in (("type", "peak"), ("gain", 0), ("frequency", 1000), ("q", 1))}


def band_filter(kind, decibels, frequency, q, rate):
    """(a1, a2, b1 / b0, b2 / b0) and b0 of a band, a0 being 1."""
    amplitude, w0 = 10 ** (decibels / 40), 2 * math.pi * frequency / rate
    alpha, cosine = math.sin(w0 / (2 * q)), math.cos(w0)
    if kind == "peak":
        b = (1 + alpha * amplitude, -2 * cosine, 1 - alpha * amplitude)
        a = (1 + alpha / amplitude, -2 * cosine, 1 - alpha / amplitude)
    else:
        # the cookbook's low shelf; the high one is the same with the cosine's sign turned
        turn = 1 if kind == "low shelf" else -1
        plus, minus, root = amplitude + 1, amplitude - 1, 2 * math.sqrt(amplitude) * alpha
        b = (amplitude * (plus - turn * minus * cosine + root), turn * 2 * amplitude * (minus - turn * plus * cosine), amplitude * (plus - turn * minus * cosine - root))
        a = (plus + turn * minus * cosine + root, turn * -2 * (minus + turn * plus * cosine), plus + turn * minus * cosine - root)
    return (a[1] / a[0], a[2] / a[0], b[1] / b[0], b[2] / b[0]), b[0] / a[0]


def eq_packet(reader, channel_list, channel, slot, rate, **settings):
    """The packet of one channel from the names and values of its settings, choices by their labels."""
    values = {"eq": 0, "low-cut": 0, "low-cut-frequency": 20, "low-cut-slope": "12 dB/oct", **FLAT, **{k.replace("_", "-"): v for k, v in settings.items()}}
    carrier = reader.transport["spaces"]["eq"]
    number = carrier["first_channel"][channel_list] + reader.index(channel_list, channel)
    words, product = [0.0] * EQ_WORDS, 1.0
    for band in (1, 2, 3) if values["eq"] else ():
        kind, decibels, frequency, q = (values[f"eq-band{band}-{setting}"] for setting in ("type", "gain", "frequency", "q"))
        if decibels:
            words[4 * band - 3:4 * band + 1], b0 = band_filter(kind, decibels, frequency, q, rate)
            product *= b0
    slopes = [label["label"] for label in next(p for p in reader.profile["param_sets"]["eq-and-low-cut"] if p["name"] == "low-cut-slope")["labels"]]
    order = slopes.index(values["low-cut-slope"])
    x = 2 * math.pi * values["low-cut-frequency"] * SECTION_SHARES[order] / rate
    words[13], words[14] = product, x / (1 + x) if values["low-cut"] else 0.5
    sections = (2 << order) - 1 if values["low-cut"] else 0
    on = values["eq"] or values["low-cut"]
    return [on << 31 | number << 16 | sections << 8 | slot] + [min(round(word * ONE), LARGEST_WORD) & 0xFFFFFFFF for word in words[1:]]


class BabyfaceProfile(BabyfaceOnTheWire, unittest.TestCase):
    profile = profile("babyface")
    usb = Reader(profile, "usb")

    def test_the_whole_mix_of_a_program_start(self):
        """14 outputs with 24 sources each and 14 volumes."""
        written = set()
        for block_name, param_name in (("mixer-gains", "input-gain"), ("mixer-gains", "playback-gain"), ("volumes", "volume")):
            block, param = self.usb.find(block_name, param_name)
            written |= {place.address for place in tool.places(self.profile, block, param, self.usb.spaces, True)}
        self.assertEqual(written, {*range(14 * 24), *range(0x3E0, 0x3E0 + 14)})

    def test_an_inverted_gain(self):
        """-3 dB inverted: the value's upper 16 bits, the lower two in the index."""
        request, value, index = self.usb.request("mixer-gains", "input-gain", -gain(-3.0103), "AN 1", "AN 1")
        self.assertEqual((request, value, index >> 14), (0x12, 0xE95F, 2))

    def test_analog_levels(self):
        seen = {(0, "AN 1"): (0x1A, 0xF3, 2), (-200, "AN 2"): (0x1A, 0xCB, 3), (-100, "PH 3"): (0x1A, 0xDF, 4), (-920, "PH 4"): (0x1A, 0x3B, 5), (-105, "PH 3"): (0x1A, 0xDE, 4)}
        for (tenths, output), request in seen.items():
            self.assertEqual(self.usb.request("analog-levels", "analog-level", tenths, output), request)

    def test_dim_state_and_meters(self):
        self.assertEqual(self.usb.request("panel-state", "dim-state", 1), (0x17, 0x2000, 0x2000))
        self.assertEqual(self.usb.request("hardware", "meters-post-fx", 1), (0x17, 0x0040, 0x0040))

    def test_the_clock_word_goes_whole(self):
        """The mask holds clock source, optical out and EQ for Record."""
        self.assertEqual(self.usb.request("clock", "clock-source", 4), (0x10, 0x0004, 0x05CF))
        self.assertEqual(self.usb.request("hardware", "optical-out", 1), (0x10, 0x0400, 0x05CF))
        _block, param = self.usb.find("recording", "eq-and-low-cut")
        self.assertTrue(param["inverted"])
        self.assertEqual(self.usb.request("recording", "eq-and-low-cut", 1), (0x10, 0x0040, 0x05CF))

    def test_the_pitch_as_the_settings_dialog_sent_it(self):
        block, param = self.usb.find("clock", "pitch")
        addresses = [place.address for place in tool.places(self.profile, block, param, self.usb.spaces, True)]
        carrier = self.usb.transport["spaces"]["pitch"]
        low = carrier["value_bits"] - 16
        seen = {0: [(0xC350, 0x0000), (0x8DB9, 0x2D01), (0x8235, 0x5502), (0x7D00, 0x0003)],
                4: [(0xBBCC, 0xEC00), (0x8845, 0xBF01), (0x7D33, 0x4802), (0x7D00, 0x0003)]}
        for percent, requests in seen.items():
            words = pitch_words(percent)
            self.assertEqual(len(addresses), len(words))
            self.assertEqual([(word >> low, address | (word & (1 << low) - 1) << carrier["low_bits_shift"]) for address, word in zip(addresses, words)], requests)

    def test_packets_have_the_size_of_the_endpoints(self):
        speeds = self.usb.transport["audio"]["speeds"]
        self.assertEqual([[self.usb.packet_bytes(speed, side) for side in ("playback", "capture")] for speed in speeds],
                         [[[448], [384]], [[640], [512]], [[1024], [768]]])

    def test_the_channels_of_the_fastest_speed(self):
        lane = self.usb.transport["audio"]["speeds"][2]["lanes"][0]
        self.assertEqual(self.slots("inputs", lane["capture"]), ["AN 1", "AN 2", "AS 1", "AS 2", "FX Send L", "FX Send R"])
        self.assertEqual(self.slots("playbacks", lane["playback"]), ["AN 1", "AN 2", "PH 3", "PH 4", "AS 1", "AS 2", "FX Return L", "FX Return R"])

    def read(self, block_name, param_name, reply, channel=None):
        """A param's value in a reply or report, None where its `when` does not hold."""
        _block, param = self.usb.find(block_name, param_name)
        place = self.usb.place(block_name, param_name, channel, writing=False)
        raw = int.from_bytes(bytes.fromhex(reply), "little")
        if any(raw >> bit & 1 != value for (_place, bit), value in place.when.items()):
            return None
        code = tool.field_value(param, self.usb.spaces[place.space], place, raw)
        if "mapping" in param:
            return next(piece["value"] + (code - piece["from"]) * piece.get("step", 1) for piece in param["mapping"]["pieces"] if piece["from"] <= code <= piece["to"])
        return {label["value"]: label.get("number", label["label"]) for label in param.get("labels", [])}.get(code, code)

    def test_the_status_reply(self):
        names = ("sample-rate", "clock-in-use", "optical-in-lock", "optical-in-sync", "optical-in-rate")
        seen = {"000e0f01": (44100, "internal", 0, 0, "no signal"), "220f0101": (44100, "internal", 1, 1, 44100), "020f0101": (44100, "internal", 1, 0, 44100),
                "22050101": (44100, "optical", 1, 1, 44100), "020f0200": (32000, "internal", 1, 0, 48000), "020f0206": (96000, "internal", 1, 0, 48000),
                "020f020a": (192000, "internal", 1, 0, 48000)}
        for reply, values in seen.items():
            self.assertEqual(tuple(self.read("clock", name, reply) for name in names), values)

    def test_the_firmware_version(self):
        self.assertEqual([self.read("hardware", "firmware-version", reply) for reply in ("0301e100", "0301e200")], [225, 226])

    def test_the_front_panel(self):
        names = ("select-mode", "dim-state", "recall-held")
        seen = {"44000000": ("Out", 0, 0), "64000000": ("Out", 1, 0), "54000000": ("Out", 0, 1), "84000000": ("Phones", 0, 0), "04000000": ("In", 0, 0)}
        for reply, values in seen.items():
            self.assertEqual(tuple(self.read("front-panel", name, reply) for name in names), values)

    def test_the_knobs_reports(self):
        readings = (("knob-out", "knob-level", "AN 1"), ("knob-phones", "knob-level", "PH 3"), ("knob-gains", "knob-gain", "AN 1"), ("knob-gains", "knob-gain", "AN 2"), ("knob", "right-input", None))
        seen = {"00000000f4e80100": (5, None, 0, 0, 0), "00000000bb8e0100": (-280, None, 0, 0, 0), "00000000e2c40500": (None, -85, 0, 0, 0),
                "00000000e0c01500": (None, -95, 12, 0, 0), "00000000e0c00542": (None, -95, 0, 12, 1),
                "03010020f3e60100": (None, None, None, None, None)}  # a stream's position
        for report, values in seen.items():
            self.assertEqual(len(bytes.fromhex(report)), KNOB_REPORT_BYTES)
            self.assertEqual(tuple(self.read(block, param, report, channel) for block, param, channel in readings), values)

    def test_the_eq_as_totalmix_sent_it(self):
        """Packets at 44.1 kHz: words 0-14, a word 15 of 0 after them."""
        quiet = "00000000 00000000 00000000 00000000"
        seen = [
            (("inputs", "AN 1", 0), {}, f"00000000 {quiet} {quiet} {quiet} 08000000 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band1_type": "low shelf", "eq_band1_gain": 6, "eq_band1_frequency": 80},
             f"80000000 F013BC18 07EC73E8 F01BEE01 07E47194 {quiet} {quiet} 08041421 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band1_type": "low shelf", "eq_band1_gain": 6, "eq_band1_frequency": 200, "eq_band1_q": 3},
             f"80000000 F01179CC 07EFB263 F01952C2 07E9031E {quiet} {quiet} 0803A793 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band1_gain": 6, "eq_band1_frequency": 200},
             f"80000000 F02A8BF4 07D7197C F0526F23 07AF3227 {quiet} {quiet} 08145A74 04000000"),
            (("inputs", "AN 2", 1), {"eq": 1, "eq_band3_type": "high shelf", "eq_band3_gain": -6, "eq_band3_frequency": 5000},
             f"80010001 {quiet} {quiet} F5EBFFE6 04449E0C F847BEE8 0378F4D2 04AB1BE0 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band3_gain": -6, "eq_band3_frequency": 5000, "eq_band3_q": 2},
             f"80000000 {quiet} {quiet} F6508F8D 04CC2D2F F53D8FD2 06378B00 073387E0 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band2_gain": 12}, f"80000000 {quiet} F0B52890 0772EA38 F221B572 0602A20A {quiet} 08D24AD6 04000000"),
            (("inputs", "AN 1", 0), {"eq": 1, "eq_band2_gain": -20, "eq_band2_frequency": 20000, "eq_band2_q": 5},
             f"80000000 {quiet} 081C9039 00786617 0E124CE3 06B19C6E {quiet} 049C9457 04000000"),
            (("outputs", "ADAT 3", 0), {"eq": 1}, f"80160000 {quiet} {quiet} {quiet} 08000000 04000000"),
            (("outputs", "AS 1", 2), {"eq": 1}, f"80140002 {quiet} {quiet} {quiet} 08000000 04000000"),
            (("inputs", "ADAT 8", 5), {}, f"00090005 {quiet} {quiet} {quiet} 08000000 04000000"),
            (("inputs", "AN 1", 0), {"low_cut": 1}, f"80000300 {quiet} {quiet} {quiet} 08000000 0003D0B9"),
            (("inputs", "AN 1", 0), {"low_cut": 1, "low_cut_slope": "6 dB/oct", "low_cut_frequency": 500}, f"80000100 {quiet} {quiet} {quiet} 08000000 00883172"),
            (("inputs", "AN 1", 0), {"low_cut": 1, "low_cut_slope": "18 dB/oct", "low_cut_frequency": 100}, f"80000700 {quiet} {quiet} {quiet} 08000000 000F4AA0"),
            (("inputs", "AN 2", 1), {"low_cut": 1, "low_cut_slope": "24 dB/oct", "low_cut_frequency": 500}, f"80010F01 {quiet} {quiet} {quiet} 08000000 0040926B"),
        ]
        for channel, settings, packet in seen:
            with self.subTest(channel=channel, settings=settings):
                sent = [int(word, 16) for word in packet.split()] + [0]
                ours = eq_packet(self.usb, *channel, 44100, **settings)
                self.assertEqual((len(ours), ours[0]), (len(sent), sent[0]))
                for one, other in zip(ours[1:], sent[1:]):
                    self.assertLessEqual(abs(signed(one) - signed(other)), FLOAT_ERROR)

    def test_the_eq_product_past_its_range(self):
        """The product is 19 here, the word ends below 16."""
        high_shelf = {"eq_band3_type": "high shelf", "eq_band3_gain": 20, "eq_band3_frequency": 1000, "eq_band3_q": 0.7}
        packet = eq_packet(self.usb, "inputs", "AN 1", 0, 48000, eq=1, eq_band2_gain=20, eq_band2_frequency=5000, eq_band2_q=0.7, **high_shelf)
        self.assertEqual(packet[13], LARGEST_WORD)


def signed(word):
    return struct.unpack("<i", struct.pack("<I", word))[0]


if __name__ == "__main__":
    unittest.main()
