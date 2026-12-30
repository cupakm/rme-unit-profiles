# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""A profile read as a program reads it yields the messages of the UCX II."""

import unittest

from profiles import Reader, input_on, ones, pitch_words, profile, register_word, tool

FINE_SCALE_BELOW = 0.5  # rme-gain-v1
MINUS_HALF = 0x4000  # on the fine scale


def rme_gain(gain):
    """rme-gain-v1 as docs/codecs.md has it: the fine scale below a half, unless it would round to -0.5."""
    if abs(gain) >= FINE_SCALE_BELOW or round(gain * 0x8000) == MINUS_HALF:
        return 0x8000 | round(gain * 0x1000) & 0x7FFF
    return round(gain * 0x8000) & 0x7FFF


class RmeGain(unittest.TestCase):
    def test_the_scales(self):
        """A positive gain that would round to 4000, which is -0.5, goes on the coarse scale."""
        seen = {0: 0x0000, 0.49998: 0x3FFF, 0.49999: 0x8800, 0.5: 0x8800, 1: 0x9000, -0.49999: 0x4000, -0.5: 0xF800}
        for gain, value in seen.items():
            with self.subTest(gain=gain):
                self.assertEqual(rme_gain(gain), value)


class Ucx2OnTheWire:
    def test_clock_source_is_a_masked_request_in_usb_mode(self):
        self.assertEqual(self.usb.request("clock", "clock-source", 4), (0x10, 0x0008, 0x000F))

    def test_clock_source_is_a_register_in_class_compliant_mode(self):
        self.assertEqual(self.cc.register("clock", "clock-source", 4), (0x3064, 4))

    def test_eq_for_record_goes_with_the_widest_mask(self):
        self.assertEqual(self.usb.request("recording", "eq-and-dynamics", 1), (0x10, 0x0100, 0x05CF))

    def test_loopback_on_both_connections(self):
        self.assertEqual(self.usb.request("loopback", "loopback", 1, "ADAT 7"), (0x15, 1, 18))
        self.assertEqual(self.cc.place("loopback", "loopback", "ADAT 7").address, 18)

    def test_dump_request(self):
        send = self.profile["sessions"]["main"]["reads"][0]["send"]
        word = register_word(int(send["address"], 16), int(send["value"], 16))
        self.assertEqual(word & 0x7FFFFFFF, 0x3E0467CD)
        self.assertEqual(ones(word) % 2, 1)

    def test_level_words_follow_one_another(self):
        for transport in self.profile["transports"]:
            levels = transport["levels"]
            if "tag_at" in levels:
                self.assertEqual((levels["rms"]["step"] * 22, levels["peak"]["at"] + levels["peak"]["step"] * 22), (levels["peak"]["at"], levels["tag_at"]))


class Ucx2Profile(Ucx2OnTheWire, unittest.TestCase):
    profile = profile("fireface-ucx-ii")
    usb, cc = Reader(profile, "usb"), Reader(profile, "cc")

    def test_other_settings_by_request(self):
        self.assertEqual(self.usb.request("clock", "word-clock-single-speed", 1), (0x10, 0x0040, 0x0040))
        self.assertEqual(self.usb.request("clock", "word-clock-termination", 1), (0x17, 0x0001, 0x0001))
        self.assertEqual(self.usb.request("clock", "word-clock-out", 1), (0x17, 0x0002, 0x0002))
        self.assertEqual(self.usb.request("hardware", "optical-out", 1), (0x10, 0x0400, 0x0400))
        self.assertEqual(self.usb.request("hardware", "spdif-format", 1), (0x10, 0x0080, 0x0080))

    def test_midi_input_is_switched_on_by_a_masked_request(self):
        self.assertEqual(input_on(self.usb), (0x10, 0x0800, 0x0800))

    def test_the_start_mask_as_seen(self):
        self.assertEqual(self.usb.start_mask([1, 2]), (0x0000, 0x000C))
        self.assertEqual(self.usb.start_mask([19, 20]), (0x0030, 0x0000))

    def test_the_rate_bits(self):
        bits = self.usb.transport["audio"]["rate"]["bits"]
        families = {0x0000: (32000, 64000, 128000), 0x0010: (44100, 88200, 176400), 0x0020: (48000, 96000, 192000)}
        self.assertEqual({int(rate): int(value, 16) for rate, value in bits.items()},
                         {rate: value for value, rates in families.items() for rate in rates})

    def test_packets_have_the_size_of_the_endpoints(self):
        speeds = self.usb.transport["audio"]["speeds"]
        for direction in ("capture", "playback"):
            self.assertEqual([self.usb.packet_bytes(speed, direction) for speed in speeds], [[640], [1024], [1024, 768]])

    def test_the_rate_in_the_status_reply(self):
        _block, param = self.usb.find("clock", "sample-rate")
        place = self.usb.place("clock", "sample-rate", writing=False)
        seen = {0x00: 32000, 0x11: 44100, 0x22: 48000, 0x40: 64000, 0x51: 88200, 0x62: 96000, 0x80: 128000, 0x91: 176400, 0xA2: 192000}
        numbers = {label["value"]: label["number"] for label in param["labels"]}
        for byte, rate in seen.items():
            reply = int.from_bytes(bytes([0x88, 0xFF, 0xF1, byte]), "little")
            self.assertEqual(numbers[reply >> place.bits.start & 0xF], rate)

    def test_the_pitch_as_the_settings_dialog_sent_it(self):
        block, param = self.usb.find("clock", "pitch")
        addresses = [place.address for place in tool.places(self.profile, block, param, self.usb.spaces, True)]
        self.assertEqual(addresses, [0, 1, 2, 3])
        carrier = self.usb.transport["spaces"]["pitch"]
        low = carrier["value_bits"] - 16
        # percent: the four requests' (wValue, wIndex); None is not checked
        seen = {0: [(0xC350, 0x0000), (0x8DB9, 0x2D01), (0x8235, 0x5502), (0x7D00, 0x0003)],
                4: [(0xBBCC, 0xEC00), (0x8845, 0xBF01), (0x7D33, 0x4802), (0x7D00, 0x0003)],
                -4: [(0xCB73, 0x5500), (0x93A0, 0xE501), (0x87A2, 0x3802), (0x7D00, 0x0003)],
                0.1: [(0xC31E, 0x0C00), (0x8D95, 0x0401), None, (0x7D00, 0x0003)],
                -0.1: [(0xC382, 0x0C00), (0x8DDD, 0x6A01), (0x8256, 0xB302), (0x7D00, 0x0003)]}
        for percent, requests in seen.items():
            for address, word, request in zip(addresses, pitch_words(percent), requests):
                if request:
                    self.assertEqual((word >> low, address | (word & (1 << low) - 1) << carrier["low_bits_shift"]), request)

    def test_registers_as_measured(self):
        seen = [
            (("mixer-gains", "playback-gain", rme_gain(1), "ADAT 7", "PB 19"), (0x44B2, 0x9000)),
            (("mixer-gains", "input-gain", rme_gain(-1), "ADAT 7", "Mic 1"), (0x4480, 0xF000)),
            (("outputs", "volume", -650, "ADAT 7"), (0x0980, 0xFD76)),
            (("mixer-volume-pan", "input-volume", -650, "ADAT 7", "Mic 1"), (0x2480, 0x7D76)),
            (("mixer-volume-pan", "input-volume", -880, "ADAT 7", "Mic 1"), (0x2480, 0x7C90)),
            (("mixer-volume-pan", "input-pan", -100, "ADAT 7", "Mic 1"), (0x2480, 0xFF9C)),
            (("room-eq", "band1-q", 7, "Line 1"), (0x3405, 7)),
            (("room-eq", "delay", 1000, "ADAT 7"), (0x3640, 1000)),
            (("setups", "store", 4), (0x3E06, 0x0913)),
            (("durec-control", "transport", 33058), (0x3E9A, 0x8122)),
            (("durec-control", "play-mode", 5), (0x3EA0, 0x8005)),
            (("durec-control", "select-file", 1), (0x3E9C, 0x8001)),
            (("playback-fx-sends", "fx-send-right", rme_gain(1), "PB 19"), (0x47F2, 0x9000)),
            (("arc-leds", "lit", 1, "Speaker B"), (0x3E02, 0x2000)),
        ]
        for setting, message in seen:
            with self.subTest(setting=setting):
                self.assertEqual(self.cc.register(*setting), message)

    def test_a_write_holds_everything_in_its_register(self):
        no_cue = 255
        self.assertEqual(self.cc.register("cue", "cue-to", 18, known={"cue-from": 16}), (0x3E00, 0x1012))
        self.assertEqual(self.cc.register("cue", "cue-to", no_cue, known={"cue-from": no_cue}), (0x3E00, 0xFFFF))
        self.assertEqual(self.cc.register("unit-clock", "minute", 37, known={"hour": 13}), (0x3E08, 0x0D25))
        self.assertEqual(self.cc.register("unit-clock", "year", 2031, known={"month": 3, "day": 14}), (0x3E09, 0x3E6E))
        with self.assertRaises(KeyError):
            self.cc.register("unit-clock", "year", 2031)

    def test_where_the_unit_reports(self):
        room_eq = self.cc.place("room-eq", "band1-q", "Line 1", writing=False)
        self.assertEqual(room_eq.address, 0x35D5)
        block, param = self.cc.find("autolevel-gains", "left")
        pairs = {place.channel: place for place in tool.places(self.profile, block, param, self.cc.spaces)}
        self.assertEqual((pairs["inputs", 18].address, pairs["outputs", 0].address, pairs["inputs", 18].bits.start), (0x3389, 0x338A, 8))

    def test_the_wheel(self):
        _block, param = self.cc.find("arc-wheel", "steps")
        place = self.cc.place("arc-wheel", "steps", writing=False)
        geometry = self.cc.spaces["registers"]
        self.assertEqual(place.address, 0x3083)
        self.assertEqual([tool.field_value(param, geometry, place, raw) for raw in (0x8000, 0x8100, 0xBF00)], [0, 1, -1])


if __name__ == "__main__":
    unittest.main()
