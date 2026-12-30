# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""The check tool: the profiles pass, and each rule finds the fault made for it."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from profiles import PROFILES, TOOL, UCX2_DUMP, XTC_DUMP, profile, tool

UCX2, XTC, RAYDAT = "fireface-ucx-ii", "octamic-xtc", "raydat"
CARD = "snd-hdspe"  # the RayDAT's transport


def named(entries, name):
    """The entry of a list with this name, id, param or first address."""
    return next(e for e in entries if name in (e.get("name"), e.get("id"), e.get("param"), e.get("first")))


def transport(whole, name):
    return named(whole["transports"], name)


def param(whole, block, name):
    return named(named(whole["blocks"], block)["params"], name)


def evidence(whole):
    return param(whole, "hardware", "optical-out")["evidence"]


def findings_of(whole):
    findings = tool.Findings()
    schema = json.loads(tool.SCHEMA.read_text(encoding="utf-8"))
    tool.validate(whole, schema, schema, "file", findings)
    if not findings:
        tool.check_profile(whole, findings)
    return findings


# What is broken, and a part of what the tool must say about it.
FAULTS = [
    # the schema
    ("unknown key", lambda p: p.update(extra=1), "unknown key 'extra'"),
    ("another version", lambda p: p.update(format_version=1), "must be 2"),
    ("no evidence on a transport", lambda p: transport(p, "cc").pop("evidence"), "lacks 'evidence'"),
    ("unknown carrier", lambda p: transport(p, "cc")["spaces"]["registers"].update(by="pigeon"), "none of the kinds"),
    ("an address in decimal", lambda p: named(p["blocks"], "clock").update(base="3064"), "does not match"),
    ("an endpoint of the wrong direction", lambda p: transport(p, "usb")["spaces"]["registers"].update({"in": "0x05"}), "does not match"),
    # evidence
    ("partly without a note", lambda p: (evidence(p).update(state="partly"), evidence(p).pop("note", None)), "without a note"),
    ("tried on an unknown transport", lambda p: evidence(p).update(tried_on=["pcie"]), "unknown transport 'pcie'"),
    ("unverified, but tried", lambda p: evidence(p).update(state="unverified", tried_on=["cc"]), "unverified, but tried_on"),
    ("tried on another transport than its own", lambda p: transport(p, "usb")["audio"]["evidence"].update(tried_on=["cc"]), "is not the transport it stands in"),
    ("a session tried without it", lambda p: (transport(p, "cc").pop("session"), p["sessions"]["main"]["keepalive"]["evidence"].update(tried_on=["cc"])), "keepalive: tried_on: 'cc' does not use this session"),
    ("the class-compliant mix tried in USB mode", lambda p: p["cc_mix"]["evidence"].update(tried_on=["usb"]), "tried_on: 'usb' is not class compliant"),
    ("tried where nothing carries it", lambda p: param(p, "recording", "eq-and-dynamics")["evidence"].update(tried_on=["cc"]), "'cc' does not carry its space 'clock-word'"),
    ("tried where it has moved", lambda p: param(p, "clock", "clock-source")["evidence"].update(tried_on=["cc", "usb"]), "'usb' has it moved"),
    # lists and names
    ("run past its list", lambda p: named(p["blocks"], "outputs").update(runs=[[0, 21]]), "goes past the list's 20"),
    ("runs out of order", lambda p: named(p["blocks"], "outputs").update(runs=[[4, 2], [0, 2]]), "begins before"),
    ("unknown list", lambda p: named(p["blocks"], "outputs").update(instances="exits"), "unknown channel list 'exits'"),
    ("unknown kind", lambda p: p["channel_lists"]["inputs"]["channels"][0].update(kind="tape"), "'tape' is none of"),
    ("a kind its list lacks", lambda p: param(p, "inputs", "gain").update(kinds=["mic", "phones"]), "no channel of its list is of the kind 'phones'"),
    ("a channel twice", lambda p: p["channel_lists"]["inputs"]["channels"][1].update(name="Mic 1"), "repeated channel name"),
    ("a block twice", lambda p: p["blocks"].append(copy.deepcopy(named(p["blocks"], "clock"))), "repeated block name"),
    ("unknown label set", lambda p: param(p, "durec", "play-mode").update(labels="nothing"), "unknown label set 'nothing'"),
    ("a label set nobody names", lambda p: p["label_sets"].update(spare=[{"value": 0, "label": "off"}]), "nothing names it"),
    ("a label of a set past the field", lambda p: p["label_sets"]["play-modes"][0].update(value=70000), "does not fit the field"),
    ("unknown param set", lambda p: named(p["blocks"], "outputs")["params"].append({"include": "nothing"}), "unknown param set"),
    ("a name twice in one block", lambda p: named(p["blocks"], "room-eq")["params"].append({**param(p, "room-eq", "band2-gain"), "offset": "0x1F"}), "stands twice in its block"),
    ("a setting in two blocks", lambda p: named(p["blocks"], "loopback")["params"][0].update(name="volume"), "outputs/volume stands in outputs too"),
    # a param
    ("enum without labels", lambda p: param(p, "clock", "clock-source").pop("labels"), "enum without labels"),
    ("number without a range", lambda p: param(p, "clock", "pitch").update(encoding="number") or param(p, "clock", "pitch").pop("max"), "without min and max"),
    ("label wider than its field", lambda p: param(p, "clock", "clock-source")["labels"][0].update(value=70000), "does not fit the field"),
    ("mapping and range differ", lambda p: param(p, "setups", "store").update(max=7), "its mapping yields 1..6"),
    ("link without a pair flag", lambda p: param(p, "arc-leds", "lit").update(link="stereo-pair"), "pair_flag"),
    ("when wider than its bits", lambda p: param(p, "durec-control", "delete")["when"][0].update(value=2), "does not fit its 1 bits"),
    ("a volume in dB with the scale of tenths", lambda p: param(p, "outputs", "volume").update(min=-65, max=6, minus_infinity=-65), "its silence is above -30 dB"),
    ("silence inside the range", lambda p: param(p, "outputs", "volume").update(minus_infinity=-600), "minus_infinity above min"),
    ("tenths of a dB without their scale", lambda p: param(p, "outputs", "volume").pop("scale"), "reaches beyond 150 dB"),
    # places
    ("space without a carrier", lambda p: named(p["blocks"], "recording").update(space="nowhere"), "no transport carries its space"),
    ("two params on the same bits", lambda p: param(p, "hardware", "optical-out").update(offset=param(p, "hardware", "spdif-format")["offset"]), "on the bits of"),
    ("field past the value", lambda p: param(p, "arc-footswitch", "closed").update(field={"shift": 16, "width": 1}), "its field ends at bit 16"),
    ("field past a one-bit carrier", lambda p: param(p, "loopback", "loopback").update(field={"shift": 0, "width": 2}), "a value of 1 bits"),
    ("address past the carrier", lambda p: named(p["blocks"], "clock").update(base="0x8000"), "is beyond registers"),
    ("reading what is only written", lambda p: named(p["blocks"], "recording").update(access="read-write"), "is never read"),
    ("field no mask holds", lambda p: param(p, "recording", "eq-and-dynamics").update(field={"shift": 9, "width": 1}), "no mask of clock-word"),
    ("reserved holds a param", lambda p: p["reserved"][0].update(first="0x3064", count=1), "holds a param at 0x3064"),
    ("reserved holds a written param", lambda p: p["reserved"][0].update(first="0x3E06", count=1), "holds a param at 0x3E06"),
    ("reserved byte of a reply", lambda p: p["reserved"].append({"space": "status", "first": "0x03", "count": 1, "note": "?"}), "holds a param at 0x0003"),
    ("no mask in the space written to", lambda p: named(p["blocks"], "control-room").update(write={"base": "0x00", "space": "clock-word"}), "no mask of clock-word"),
    ("moved setting unknown", lambda p: transport(p, "usb")["moved"][0].update(param="clock/nothing"), "is no setting"),
    ("moved label too wide", lambda p: named(transport(p, "usb")["moved"], "clock/sample-rate").update(field={"shift": 4, "width": 3}), "does not fit the field"),
    # transports
    ("SysEx without a header", lambda p: transport(p, "cc")["midi"].pop("header"), "has no header"),
    ("half a wide request", lambda p: transport(p, "usb")["spaces"]["pitch"].pop("low_bits_shift"), "go together"),
    ("a session nobody names", lambda p: [t.pop("session", None) for t in p["transports"]], "sessions.main: nothing names it"),
    ("unknown session", lambda p: transport(p, "usb").update(session="nothing"), "unknown session"),
    ("a session that clears nothing written", lambda p: p["sessions"]["main"].update(clear=["arc-keys"]), "clears 'arc-keys'"),
    ("level words on each other", lambda p: transport(p, "usb")["levels"]["rms"].update(step=4), "runs into byte"),
    ("level block in no transfer", lambda p: transport(p, "cc")["levels"]["transfers"].pop(), "comes in no transfer"),
    ("tag without its place", lambda p: transport(p, "usb")["levels"].pop("tag_at"), "a tag needs its place"),
    ("slots past the start mask", lambda p: transport(p, "usb")["audio"].update(first_slot_bit=13), "do not fit the start request"),
    ("rate bits outside the mask", lambda p: transport(p, "usb")["audio"]["rate"]["bits"].update({"32000": "0x0100"}), "outside its mask"),
    ("a rate without bits", lambda p: transport(p, "usb")["audio"]["rate"]["bits"].pop("88200"), "no bits for 88200"),
    ("a family with two bits", lambda p: transport(p, "usb")["audio"]["rate"]["bits"].update({"96000": "0x0000"}), "one family"),
    ("MIDI input bits outside the mask", lambda p: transport(p, "usb")["din_midi"]["input_on"].update(index="0x0400"), "sets bits outside its mask"),
    ("capture wider than its own widths", lambda p: transport(p, "cc")["audio"]["speeds"][0].update(capture_widths=[2]), "more capture channels than the widest stream"),
    ("mix to an unknown channel", lambda p: p["cc_mix"]["routes"][0].update(outputs=["Nowhere"]), "a channel the lists lack"),
]


class Rules(unittest.TestCase):
    def test_profiles_are_clean(self):
        for unit in PROFILES:
            with self.subTest(unit=unit):
                self.assertEqual(findings_of(profile(unit)), [])

    def test_each_fault_is_found(self):
        for name, breaks, message in FAULTS:
            with self.subTest(fault=name):
                whole = profile(UCX2)
                breaks(whole)
                found = findings_of(whole)
                self.assertTrue(any(message in finding for finding in found), f"{message!r} not in {found[:5]}")

    def test_a_setting_without_a_place_has_its_range_alone(self):
        """The settings behind an EQ packet: any range and choice, but no address, field or condition."""
        def frequency_of(whole):
            return next(p for p in whole["param_sets"]["eq-and-low-cut"] if p["name"] == "eq-band1-frequency")

        whole = profile("babyface")
        frequency_of(whole).update(max=70000)
        self.assertEqual(findings_of(whole), [])
        for key, value in (("offset", "0x01"), ("field", {"shift": 0, "width": 8}), ("when", [{"offset": "0x00", "width": 1, "value": 1}])):
            whole = profile("babyface")
            frequency_of(whole)[key] = value
            self.assertTrue(any(f"{key}, but its space has no places" in finding for finding in findings_of(whole)), key)

    def test_the_faults_only_the_xtcs_profile_can_have(self):
        faults = [
            ("tenths past the field", lambda p: param(p, "outputs", "volume").update(max=700), "-650..700 does not fit"),
            ("a magnitude past the field", lambda p: param(p, "outputs", "balance").update(max=128), "-100..128 does not fit"),
            ("tenths without a range", lambda p: param(p, "outputs", "volume").pop("min"), "tenths-v1 without min and max"),
            ("a broadcast id the menu has", lambda p: transport(p, "cc")["midi"]["broadcast_id"].update(id="0x07"), "is none of them"),
            ("a broadcast id alone", lambda p: transport(p, "cc")["midi"].pop("device_ids"), "goes beside device_ids"),
        ]
        for name, breaks, message in faults:
            with self.subTest(fault=name):
                whole = profile(XTC)
                breaks(whole)
                self.assertTrue(any(message in finding for finding in findings_of(whole)), findings_of(whole))

    def test_the_faults_only_the_raydats_profile_can_have(self):
        faults = [
            ("a card with a USB id", lambda p: transport(p, CARD).update(usb={"vendor": "0x2A39", "product": "0x3FD9"}), "pcie a PCI id"),
            ("a card without its id", lambda p: transport(p, CARD).pop("pci"), "pcie a PCI id"),
            ("controls of no driver", lambda p: transport(p, CARD).pop("alsa"), "alsa does not name it"),
            ("a value past the control's", lambda p: transport(p, CARD)["spaces"]["sync-states"].update(values=8), "its address 0x0008 is beyond sync-states"),
            ("a source past the mixer's", lambda p: named(p["blocks"], "mixer-gains").update(base="0x2000"), "is beyond gains"),
            ("two settings on one control", lambda p: transport(p, CARD)["spaces"]["spdif-in"].update(name="ADAT1 Internal"), "two spaces on one alsa-control"),
            ("more channels than a level block", lambda p: transport(p, CARD)["levels"].update(block_channels=32), "more channels than a block has places"),
            ("level blocks on each other", lambda p: transport(p, CARD)["levels"].update(block_channels=128), "runs into byte"),
            ("levels from two sides", lambda p: transport(p, CARD)["levels"].update(send="02"), "or a driver's ioctl"),
            ("a channel twice in a stream", lambda p: transport(p, CARD)["audio"]["speeds"][0].update(capture=[[4, 32], [0, 5]]), "begins before"),
        ]
        for name, breaks, message in faults:
            with self.subTest(fault=name):
                whole = profile(RAYDAT)
                breaks(whole)
                self.assertTrue(any(message in finding for finding in findings_of(whole)), findings_of(whole))

    def test_a_free_byte_of_a_reply_may_be_reserved(self):
        whole = profile(UCX2)
        whole["reserved"].append({"space": "status", "first": "0x00", "count": 3, "note": "?"})
        self.assertEqual(findings_of(whole), [])

    def test_a_moved_setting_keeps_its_space(self):
        whole = profile(UCX2)
        transport(whole, "usb")["moved"].append({"param": "recording/eq-and-dynamics", "access": "command", "evidence": {"state": "verified"}})
        del transport(whole, "usb")["spaces"]["registers"]
        found = findings_of(whole)
        self.assertFalse([f for f in found if "eq-and-dynamics" in f], found)
        self.assertTrue(any("'usb' does not carry its space 'registers'" in f for f in found), "the checks ended before the places")


class SeveralProfiles(unittest.TestCase):
    def names(self, change):
        one, other = profile(UCX2), profile(UCX2)
        other["unit"]["id"] = "other"
        change(other)
        findings = tool.Findings()
        tool.check_names([one, other], findings)
        return findings

    def test_the_same_names_are_clean(self):
        self.assertEqual(self.names(lambda _other: None), [])

    def test_a_name_of_another_kind(self):
        self.assertIn("clock/clock-source is a choice", self.names(lambda p: param(p, "clock", "clock-source").update(encoding="number"))[0])

    def test_one_param_under_two_names(self):
        self.assertIn("one name, or two", self.names(lambda p: named(p["blocks"], "recording").update(name="taking"))[0])

    def test_one_param_on_another_list(self):
        """A unit may have a setting on its inputs that others have on the outputs, but not a list of another name."""
        self.assertEqual(self.names(lambda p: named(p["blocks"], "loopback").update(instances="inputs")), [])

        def rename(whole):
            whole["channel_lists"]["exits"] = whole["channel_lists"].pop("outputs")
            named(whole["blocks"], "loopback").update(instances="exits")
        self.assertIn("outputs/loopback here is exits/loopback there", "\n".join(self.names(rename)))

    def test_a_hazard_only_one_file_has(self):
        found = self.names(lambda p: param(p, "control-room", "mute-enable").pop("hazard"))
        self.assertEqual(found, ["fireface-ucx-ii, other: control-room/mute-enable has the hazard level here and none there"])
        found = self.names(lambda p: param(p, "inputs", "gain").pop("hazard"))  # the first of three, each for its kinds
        self.assertEqual(found, ["fireface-ucx-ii, other: inputs/gain has the hazard level here and level and none there"])

    def test_the_arc_through_the_interface(self):
        arc, ucx2 = profile("arc-usb"), profile(UCX2)
        findings = tool.Findings()
        tool.check_through([arc, ucx2], findings)
        self.assertEqual(findings, [])
        keys = ucx2["channel_lists"]["arc-keys"]["channels"]
        keys.reverse()
        tool.check_through([arc, ucx2], findings)
        self.assertIn("is not for the same channels", "\n".join(findings))
        findings.clear()
        keys.reverse()
        named(ucx2["blocks"], "arc-keys")["runs"] = [[0, len(keys) + 1]]  # nobody has checked a neighbour's runs
        tool.check_through([arc, ucx2], findings)
        self.assertEqual(len(findings), 1)
        findings.clear()
        named(ucx2["blocks"], "arc-keys").pop("runs")
        param(ucx2, "arc-wheel", "steps")["name"] = "turns"
        tool.check_through([arc, ucx2], findings)
        self.assertEqual(len(findings), 1)


class CommandLine(unittest.TestCase):
    def run_tool(self, *arguments):
        return subprocess.run([sys.executable, TOOL, *arguments], capture_output=True, text=True, check=False)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_all_profiles_together(self):
        done = self.run_tool("check", *PROFILES.values())
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_files_that_do_not_fit_each_other(self):
        whole = profile(UCX2)
        param(whole, "inputs", "phantom-power").pop("hazard")
        param(whole, "arc-wheel", "steps")["name"] = "turns"
        file = self.folder / f"{UCX2}.json"
        file.write_text(tool.canonical(whole), encoding="utf-8")
        found = self.run_tool("check", file, *(path for unit, path in PROFILES.items() if unit != UCX2)).stdout
        self.assertIn("has not the same params", found)
        self.assertIn("inputs/phantom-power has the hazard", found)

    def test_the_dump_of_the_ucx2(self):
        done = self.run_tool("check", PROFILES[UCX2], "--dump", UCX2_DUMP)
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_the_dump_of_the_xtc(self):
        done = self.run_tool("check", PROFILES[XTC], "--dump", XTC_DUMP)
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_a_dump_that_does_not_fit(self):
        # UCX II: an unknown register, a clock source without a label, a mute of 5; the XTC: an index past its last,
        # a gain code past 65 dB, 12 tenths, a volume over the top, a balance past the right
        for unit, line, message in ((UCX2, "7000 0001", "neither a param"), (UCX2, "3064 0063", "has no label"), (UCX2, "0000 0005", "is no bool"),
                                    (UCX2, "# nothing", "holds no address"), (XTC, "0020 0000", "neither a param"), (XTC, "0000 0039", "in no piece"),
                                    (XTC, "0008 000C", "12 is no tenth"), (XTC, "0008 2400", "is outside -650..60"), (XTC, "0009 0065", "is outside -100..100")):
            dump = self.folder / "dump.txt"
            dump.write_text(line + "\n", encoding="utf-8")
            done = self.run_tool("check", PROFILES[unit], "--dump", dump)
            self.assertEqual(done.returncode, 1)
            self.assertIn(message, done.stdout)

    def test_format_restores_the_layout(self):
        file = self.folder / f"{UCX2}.json"
        file.write_text(json.dumps(profile(UCX2)), encoding="utf-8")
        self.assertIn("not in the one layout", self.run_tool("check", file).stdout)
        self.assertEqual(self.run_tool("format", file).returncode, 0)
        self.assertEqual(file.read_bytes(), PROFILES[UCX2].read_bytes())

    def test_a_key_twice_is_not_formatted_away(self):
        file = self.folder / f"{UCX2}.json"
        text = PROFILES[UCX2].read_text(encoding="utf-8").replace('"status": "sketch",', '"status": "released", "status": "sketch",')
        file.write_text(text, encoding="utf-8")
        done = self.run_tool("format", file)
        self.assertEqual(done.returncode, 1)
        self.assertIn("'status' stands twice", done.stdout)
        self.assertEqual(file.read_text(encoding="utf-8"), text)

    def test_a_file_that_is_no_profile(self):
        file = self.folder / "broken.json"
        file.write_text("{", encoding="utf-8")
        self.assertEqual(self.run_tool("check", file).returncode, 1)
        self.assertEqual(self.run_tool("check").returncode, 2)


if __name__ == "__main__":
    unittest.main()
