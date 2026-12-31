# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The RayDAT's profile, read as a program reads it, fits what the driver lists on a card and what its meters read."""

import json
import math
import unittest

from profiles import RAYDAT_READINGS, Reader, profile, tool

KHZ = 1000
COUNT_BITS = 4  # of a peak, the samples at full scale
PEAK_SHIFT, FULL_PEAK, FULL_RMS = 8, 1 << 23, 1 << 62  # rme-level-v2 as docs/codecs.md has it
FIRST_TONE_DB = -40
SINGLE, DOUBLE, QUAD = range(3)
HIGHEST_RATES = (48000, 96000)  # of single and double speed
# What a card's list calls the profile's channels and labels, where the words differ in more than case and signs.
DRIVER_WORDS = {"wordclk": "wordclock", "intern": "internal", "na": "notavailable", "": "nosignal"}


def plain(word):
    """A name without its signs and capitals, in the profile's words."""
    word = "".join(sign for sign in word.lower() if sign.isalnum())
    return DRIVER_WORDS.get(word, word)


def peak_db(raw):
    return 20 * math.log10((raw >> PEAK_SHIFT) / FULL_PEAK)


class RayDat(unittest.TestCase):
    profile = profile("raydat")
    card = Reader(profile, "snd-hdspe")
    readings = json.loads(RAYDAT_READINGS.read_text(encoding="utf-8"))

    @classmethod
    def setUpClass(cls):
        cls.controls = {(control["iface"], control["name"]): control for control in cls.readings["controls"]}

    def names(self, channel_list):
        return [channel["name"] for channel in tool.channels(self.profile, channel_list)]

    def numbers(self, channel_list, speed):
        """The unit's number of each channel that a speed has."""
        audio = self.card.transport["audio"]
        names, runs = self.names(channel_list), audio["speeds"][speed]["capture" if channel_list == audio["capture"] else "playback"]
        return {names[channel]: number for number, channel in enumerate(sorted(tool.expand(runs)))}

    def test_the_card_is_found(self):
        pci, alsa = self.card.transport["pci"], self.card.transport["alsa"]
        self.assertEqual([int(pci[key], 16) for key in ("vendor", "device")] + pci["revisions"],
                         [int(self.readings["pci"]["vendor"], 16), int(self.readings["pci"]["device"], 16), f'0x{self.readings["pci"]["revision"]:02X}'])
        self.assertEqual(alsa["driver"], self.readings["card"]["driver"])
        self.assertTrue(self.readings["card"]["name"].startswith(alsa["name_prefix"]))

    def test_the_driver_has_every_control(self):
        for name, carrier in self.card.transport["spaces"].items():
            with self.subTest(space=name):
                count = 3 if carrier["by"] == "alsa-crosspoints" else carrier.get("values", 1)
                self.assertEqual(len(self.controls[carrier["iface"], carrier["name"]]["values"]), count)

    def test_labels_access_and_values_are_the_controls(self):
        for name, block, param in tool.settings(self.profile):
            space = param.get("space", block.get("space"))
            carrier = self.card.transport["spaces"][space]
            if carrier["by"] != "alsa-control":
                continue
            with self.subTest(setting=name):
                control = self.controls[carrier["iface"], carrier["name"]]
                self.assertEqual(param["access"] == "read-write", "w" in control["access"])
                if control["items"]:
                    self.assertEqual([plain(label["label"]) for label in param["labels"]], [plain(item) for item in control["items"]])
                    self.assertEqual([label["value"] for label in param["labels"]], list(range(len(control["items"]))))
                for place in tool.places(self.profile, block, param, self.card.spaces):
                    self.assertIsNone(tool.in_range(param, control["values"][place.address], len(place.bits)))
                for label in param.get("labels", []):
                    if "number" in label:
                        self.assertEqual(float(label["label"].split()[0]) * KHZ, label["number"])

    def test_the_state_of_an_input(self):
        def read(block_name, param_name, source):
            _block, param = self.card.find(block_name, param_name)
            place = self.card.place(block_name, param_name, source, writing=False)
            carrier = self.card.transport["spaces"][place.space]
            value = self.controls[carrier["iface"], carrier["name"]]["values"][place.address]
            return next(label["label"] for label in param["labels"] if label["value"] == value)

        sources = self.names("clock-sources")
        self.assertEqual([read("sync-states", "sync-state", source) for source in sources],
                         ["no lock"] * 3 + ["sync"] * 2 + ["no lock"] * 2 + ["not available", "no lock"])
        self.assertEqual([read("sync-rates", "sync-rate", source) for source in sources], ["no signal"] * 3 + ["44.1 kHz"] * 2 + ["no signal"] * 4)

    def test_the_sources_are_the_labels(self):
        for name in ("preferred-reference", "current-reference"):
            _block, param = self.card.find("clock", name)
            self.assertEqual([label["label"] for label in param["labels"]][:len(self.names("clock-sources"))], self.names("clock-sources"))

    def test_the_channels_of_a_stream(self):
        """Their count at every rate; at single speed also their order and numbers, as the driver lists them."""
        audio = self.card.transport["audio"]
        for direction in ("capture", "playback"):
            counts = {str(rate): len(tool.expand(speed[direction])) for speed in audio["speeds"] for rate in speed["rates"]}
            self.assertEqual(counts, self.readings["stream_channels"])
            names, numbers = self.names(audio[direction]), self.numbers(audio[direction], SINGLE)
            stream = [names[channel] for channel in tool.expand(audio["speeds"][SINGLE][direction])]
            self.assertEqual([[plain(name), numbers[name]] for name in stream], [[plain(name), number] for name, number in self.readings["channels"]])

    def test_the_speeds_are_those_of_the_rule(self):
        """by_speed goes by the bounds in docs/codecs.md: every rate of a stream lies in the entry of its speed."""
        speeds = self.card.transport["audio"]["speeds"]
        self.assertEqual(len(speeds), len((SINGLE, DOUBLE, QUAD)))
        for index, speed in enumerate(speeds):
            for rate in speed["rates"]:
                self.assertEqual(sum(rate > highest for highest in HIGHEST_RATES), index, rate)

    def test_numbers_move_with_the_speed(self):
        self.assertTrue(self.card.find("mixer-gains", "input-gain")[0].get("by_speed") and self.card.transport["levels"].get("by_speed"))
        for channel_list in ("inputs", "outputs", "playbacks"):
            for channel, numbers in (("AES L", (0, 0, 0)), ("SPDIF R", (3, 3, 3)), ("ADAT1 1", (4, 4, 4)), ("ADAT2 1", (12, 8, 6)),
                                     ("ADAT3 2", (21, 13, 9)), ("ADAT4 4", (31, 19, None)), ("ADAT4 8", (35, None, None))):
                with self.subTest(channel_list=channel_list, channel=channel):
                    self.assertEqual(tuple(self.numbers(channel_list, speed).get(channel) for speed in (SINGLE, DOUBLE, QUAD)), numbers)

    def test_a_gains_address_names_source_and_output(self):
        for (param, output, source), numbers in ((("playback-gain", "ADAT2 1", "ADAT1 1"), (64 + 4, 12)), (("input-gain", "AES R", "ADAT4 8"), (35, 1))):
            address = self.card.place("mixer-gains", param, output, source).address
            self.assertEqual(tuple(reversed(divmod(address, tool.MIXER_SOURCES))), numbers)

    def test_the_meters_show_a_gain(self):
        """A playback's peak times the gain, as the profile scales it, is the output's peak."""
        _block, param = self.card.find("mixer-gains", "playback-gain")
        for playback, output, gain, before, after in self.readings["gains"]:
            with self.subTest(playback=playback, output=output):
                self.assertAlmostEqual(peak_db(after), peak_db(before) + 20 * math.log10(gain / int(param["unity"], 16)), places=2)

    def test_the_meters_read_a_tone(self):
        """Each channel of the stream had a level of its own: its number at each speed, the words and what 0 dB is."""
        self.assertEqual(self.profile["levels"]["words"], "rme-level-v2")
        names = self.names("playbacks")
        for index, speed in enumerate(self.card.transport["audio"]["speeds"]):
            (rate, tone), = ((rate, tone) for rate, tone in self.readings["tone"].items() if int(rate) in speed["rates"])
            numbers, stream = self.numbers("playbacks", index), tool.expand(speed["playback"])
            self.assertEqual(len(stream), len(tone))
            for place, channel in enumerate(stream):
                peak, rms = tone[numbers[names[channel]]]
                with self.subTest(rate=rate, channel=names[channel]):
                    self.assertEqual(peak & (1 << COUNT_BITS) - 1, 0)
                    self.assertAlmostEqual(peak_db(peak), FIRST_TONE_DB - place, delta=0.01)
                    self.assertAlmostEqual(10 * math.log10(rms / FULL_RMS), FIRST_TONE_DB - place, delta=0.02)

    def test_the_meters_read_up_to_full_scale(self):
        """The peak is right at each level, and its lowest bits count at full scale alone."""
        for level, peak in self.readings["levels"]:
            with self.subTest(level=level):
                self.assertAlmostEqual(peak_db(peak), level, delta=0.01)
                self.assertEqual(peak & (1 << COUNT_BITS) - 1, int(level == 0))

    def test_the_rates_are_the_labels(self):
        """The first number by the second is the rate that the label of sample-rate names."""
        _block, param = self.card.find("clock", "sample-rate")
        self.assertEqual([round(first / second) for first, second in self.readings["rates"]], [label["number"] for label in param["labels"]])

    def test_the_meters_layout(self):
        """Peaks, then RMS, of three blocks of 64 channels fill the answer but for its last eight bytes."""
        levels = self.card.transport["levels"]
        self.assertEqual((levels["ioctl"], levels["transfers"]), ("0x89084842", [{"blocks": ["inputs", "playbacks", "outputs"]}]))
        blocks = len(levels["transfers"][0]["blocks"])
        self.assertEqual(levels["rms"]["at"], blocks * levels["block_channels"] * levels["peak"]["step"])
        self.assertEqual(levels["bytes"], levels["rms"]["at"] + blocks * levels["block_channels"] * levels["rms"]["step"] + 8)


if __name__ == "__main__":
    unittest.main()
