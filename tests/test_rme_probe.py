# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""tools/rme_probe.py on made-up units (/sys, /proc/asound, /dev/snd, /dev/bus/usb and ioctl are faked), and its
data blocks against the kernel's headers."""

import contextlib
import ctypes as C
import errno
import importlib.util
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

if not sys.platform.startswith("linux") or C.sizeof(C.c_void_p) != C.sizeof(C.c_uint64):
    raise unittest.SkipTest("rme_probe.py needs 64-bit Linux")

sys.dont_write_bytecode = True  # no cache lands in the source tree
SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "rme_probe.py"
INCLUDES = "".join(
    f"#include <{name}>\n"
    for name in (
        "stddef.h",
        "stdint.h",
        "stdio.h",
        "sys/ioctl.h",
        "sys/types.h",
        "sound/asound.h",
        "sound/hdsp.h",
        "sound/hdspm.h",
        "linux/usbdevice_fs.h",
    )
)
CARD = 2  # the number of the made-up sound card
STREAM_START, STREAM_STEP = 64, 64
LOOKS_BEFORE_THE_END = 3  # reads of the meters before the made-up stream stands still
MOST_METER_READS = 100
NOBODY = 1000  # a user id that is not root
DIGIFACE_IDS = (0x3F8C, 0x3FA0)
DIGIFACE_CLASS_COMPLIANT = 0x3FB2
DIGIFACE_NODE = "dev/bus/usb/003/009"
STATUS_BYTES, FRAME_BYTES = 16, 1024
STATUS_READS, METER_READS = 30, 100  # in the seconds the script takes, on a clock that only its pauses move
STATUS_CHANGES = 9  # reads before the made-up status changes
KINDS, SECONDS = 3, 5  # of the meters' frames
SERIAL, TEXT_SERIAL = 12345670, "A1B2C3D4E5F"
SERIAL_FORMS = (
    SERIAL.to_bytes(4, "little"),
    SERIAL.to_bytes(4, "big"),
    str(SERIAL).encode(),
    TEXT_SERIAL.encode(),
    int(TEXT_SERIAL, 16).to_bytes(6, "little"),
    int(TEXT_SERIAL, 16).to_bytes(6, "big"),
)


def load():
    spec = importlib.util.spec_from_file_location("rme_probe", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


P = load()
STRUCTS = [
    ("CardInfo", "snd_ctl_card_info"),
    ("ControlId", "snd_ctl_elem_id"),
    ("ControlList", "snd_ctl_elem_list"),
    ("ControlInfo", "snd_ctl_elem_info"),
    ("ControlValue", "snd_ctl_elem_value"),
    ("HdspMeters", "hdsp_peak_rms"),
    ("HdspConfig", "hdsp_config_info"),
    ("HdspVersion", "hdsp_version"),
    ("HdspMixer", "hdsp_mixer"),
    ("Meters", "hdspm_peak_rms"),
    ("HdspmConfig", "hdspm_config"),
    ("Version", "hdspm_version"),
    ("Mixer", "hdspm_mixer"),
    ("MixerPointer", "hdspm_mixer_ioctl"),
    ("HdspmStatus", "hdspm_status"),
    ("UnitRequest", "usbdevfs_ctrltransfer"),
    ("UnitTransfer", "usbdevfs_bulktransfer"),
]
MADI = ["sync_wc", "sync_madi", "sync_tco", "sync_in", "madi_input", "channel_format", "frame_format"]
NUMBERS = {
    ("snd_hdsp", "version"): "HDSP_IOCTL_GET_VERSION",
    ("snd_hdsp", "settings"): "HDSP_IOCTL_GET_CONFIG_INFO",
    ("snd_hdsp", "mixer"): "HDSP_IOCTL_GET_MIXER",
    ("snd_hdsp", "meters"): "HDSP_IOCTL_GET_PEAK_RMS",
}
for q, n in (
    ("version", "VERSION"),
    ("settings", "CONFIG"),
    ("status", "STATUS"),
    ("mixer", "MIXER"),
    ("meters", "PEAK_RMS"),
):
    NUMBERS["snd_hdspm", q] = f"HDSPM_IOCTL_GET_{n}"
ALSA = {
    "card": "CARD_INFO",
    "list of controls": "ELEM_LIST",
    "description of a control": "ELEM_INFO",
    "value of a control": "ELEM_READ",
}
USB = {
    "request": "CONTROL",
    "transfer": "BULK",
    "hold an interface": "CLAIMINTERFACE",
    "release an interface": "RELEASEINTERFACE",
}


class Layout(unittest.TestCase):
    def test_against_the_headers(self):
        if not shutil.which("gcc"):
            self.skipTest("no gcc")
        if subprocess.run(
            ["gcc", "-E", "-x", "c", "-"], input=INCLUDES, capture_output=True, text=True, check=False
        ).returncode:
            self.skipTest("headers missing")
        out, want = [], []

        def check(expression, value, label):
            out.append(f'printf("%llu\\n", (unsigned long long)({expression}));')
            want.append((value, label))

        for ours, theirs in STRUCTS:
            struct = getattr(P, ours)
            s = f"struct {theirs}"
            check(f"sizeof({s})", C.sizeof(struct), theirs)
            for name, _ in struct._fields_:
                real = name
                if name == "indirect":
                    continue
                if theirs == "hdspm_status" and name in MADI:
                    real = "card_specific.madi." + name
                f = getattr(struct, name)
                check(f"offsetof({s}, {real})", f.offset, f"{theirs}.{name}")
                check(f"sizeof((({s} *)0)->{real})", f.size, f"{theirs}.{name} size")
        for member, o in {
            "integer.min": P.IntegerRange.min,
            "integer.max": P.IntegerRange.max,
            "integer.step": P.IntegerRange.step,
            "integer64.min": P.IntegerRange.min,
            "integer64.step": P.IntegerRange.step,
            "enumerated.items": P.EnumItem.items,
            "enumerated.item": P.EnumItem.item,
            "enumerated.name": P.EnumItem.name,
        }.items():
            check(f"offsetof(struct snd_ctl_elem_info, value.{member})", P.ControlInfo.value.offset + o.offset, member)
        for (driver, question), macro in NUMBERS.items():
            check("SNDRV_" + macro, P.CARD_QUESTIONS[driver][question][0], macro)
        for question, macro in ALSA.items():
            check("SNDRV_CTL_IOCTL_" + macro, P.QUESTIONS[question], macro)
        for question, macro in USB.items():
            check("USBDEVFS_" + macro, P.UNIT_QUESTIONS[question], macro)
        for t, n in (
            ("BOOLEAN", P.BOOLEAN),
            ("INTEGER", P.INTEGER),
            ("ENUMERATED", P.ENUMERATED),
            ("INTEGER64", P.INTEGER64),
        ):
            check("SNDRV_CTL_ELEM_TYPE_" + t, n, t)
        self.assertEqual(sum(len(q) for driver, q in P.CARD_QUESTIONS.items() if driver != "snd_hdspe"), len(NUMBERS))
        self.assertEqual(set(P.QUESTIONS), set(ALSA))
        self.assertEqual(set(P.UNIT_QUESTIONS), set(USB))
        with tempfile.TemporaryDirectory() as d:
            with open(d + "/a.c", "w") as f:
                f.write(INCLUDES + "int main(void){" + "\n".join(out) + "}\n")
            subprocess.run(["gcc", "-w", "-o", d + "/a", d + "/a.c"], check=True)
            got = subprocess.run([d + "/a"], check=True, capture_output=True, text=True).stdout.split()
        self.assertEqual(len(got), len(want))
        for g, (w, label) in zip(got, want):
            self.assertEqual(int(g), w, label)


CONTROLS = [
    ("Clock Mode", 3, 3, 1, ["AutoSync", "Master"], [1]),
    ("Mixer", 2, 7, 3, None, [0, 0, 0]),
    ("Serial", 2, 1, 1, None, [1234567]),
    ("Levels", 6, 1, 40, None, [0] * 39 + [7]),
    ("Write only", 1, 2, 1, None, [1]),
    ("Capture PID", 2, 1, 1, None, [54321]),
    ("Blob", 4, 1, 3, None, [0x0A0B0C]),
    ("IEC958", 5, 1, 1, None, [4]),
]


# All that the report may ask of a driver, by the number of the request, and read in its folder.
ASKED = {
    "snd_hdsp": {0x40, 0x41, 0x43, 0x44},
    "snd_hdspm": {0x41, 0x42, 0x44, 0x47, 0x48},
    "snd_hdspe": {0x42, 0x44, 0x48, 0x49},
}
READ_IN_PROC = r"(ports\.(in|out)|usbid|usbmixer|stream\d*|midi\d*|pcm\w+/info|pcm\w+/sub0/(hw_params|status))"
READ_FROM_DRIVER = 2
CHECK_FIRST = "follow a new question through the driver's source before it goes into this list"


class Fake(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        self.p = p = load()
        self.asked = []
        self.driver = None
        self.broken = set()
        self.advance = True
        self.opened = []
        self.denied = set()
        p.SYS, p.PROC_ASOUND, p.DEV_SND, p.DEV_USB = (
            os.path.join(self.d, x) for x in ("sys", "proc", "dev", "dev/bus/usb")
        )
        p.METER_SECONDS, p.CLOCK_CHECK_SECONDS = 0.2, 0.01
        os.makedirs(p.DEV_SND)
        os.makedirs(p.SYS + "/bus/pci/devices")
        os.makedirs(p.SYS + "/bus/usb/devices")
        self.write("proc/version", "ALSA test")
        real_open = os.open
        self.files = []

        def open_file(path, *arguments, **options):
            self.files.append(str(path))
            return open(path, *arguments, **options)

        p.open = open_file

        class Os:
            def __getattr__(s, n):
                return getattr(os, n)

            def geteuid(s):
                return NOBODY

            def open(s, path, flags):
                self.opened.append((path, flags))
                if path in self.denied:
                    raise PermissionError(errno.EACCES, "x")
                return real_open(path, flags)

        p.os = Os()

        class F:
            ioctl = staticmethod(self.ioctl)

        p.fcntl = F

        class T:
            monotonic = staticmethod(p.time.monotonic)

            @staticmethod
            def sleep(s):
                if self.advance and self.position is not None:
                    self.stream(self.position + STREAM_STEP)

        self.time = p.time
        p.time = T
        self.position = None

    def write(self, path, content):
        path = os.path.join(self.d, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(content if isinstance(content, bytes) else (content + "\n").encode())

    def stream(self, position):
        if position is None or self.position is None and position == STREAM_START:
            return
        self.position = position
        self.write(
            "proc/card2/pcm0p/sub0/status",
            f"state: RUNNING\nowner_pid   : 77\nhw_ptr      : {position}\nappl_ptr    : 5",
        )

    def pci(self, vendor, device, revision, driver, sound=True, index=2):
        base = f"sys/bus/pci/devices/0000:0{index}:00.0"
        ids = {"vendor": vendor, "device": device, "revision": revision}
        ids.update(subsystem_vendor="0x0000", subsystem_device="0x0000")
        for n, v in ids.items():
            self.write(f"{base}/{n}", v)
        self.write(f"{base}/class", "0x040100")
        os.makedirs(f"{self.d}/sys/bus/pci/drivers/{driver}", exist_ok=True)
        os.symlink(f"{self.d}/sys/bus/pci/drivers/{driver}", f"{self.d}/{base}/driver")
        if sound:
            os.makedirs(f"{self.d}/{base}/sound/card{index}")
            self.write(f"dev/controlC{index}", "")
            self.write(f"dev/hwC{index}D0", "")
            self.write(f"proc/card{index}/pcm0p/info", "card: 2")
            self.write(f"proc/card{index}/ports.in", "1=Analog.L")
        self.driver = driver
        self.type = 5

    def ioctl(self, fd, request, block, mutate):
        p = self.p
        self.asked.append(request)
        assert mutate
        if request in self.broken:
            raise OSError(errno.EIO, "x")
        if request == p.QUESTIONS["card"]:
            if self.driver == "snd-usb-audio":
                block.id, block.name = b"Pro12345670", b"Babyface Pro (12345670)"
                return 0
            if self.driver in ("snd_hdsp", None):
                block.id, block.name = b"DSP", b"Hammerfall DSP"
                return 0
            block.id, block.name, block.longname = (
                b"HDSPe01234567",
                b"RME AIO_01234567",
                b"RME AIO S/N 0x12d687 at 0xfc, irq 9",
            )
            return 0
        if request == p.QUESTIONS["list of controls"]:
            block.count = len(CONTROLS)
            block.used = min(block.space, len(CONTROLS))
            if block.space:
                ids = (p.ControlId * block.space).from_address(block.pids)
                for i, c in enumerate(CONTROLS):
                    ids[i].numid, ids[i].name, ids[i].iface = i + 1, c[0].encode(), 2
            return 0
        if request in (p.QUESTIONS["description of a control"], p.QUESTIONS["value of a control"]):
            name, kind, access, count, items, value = CONTROLS[block.id.numid - 1]
            if request == p.QUESTIONS["value of a control"]:
                assert access & 1 and name not in ("Serial", "Capture PID")
                target = block.value.enumerated if kind == p.ENUMERATED else block.value.integer
                for i, v in enumerate(value):
                    target[i] = v
                return 0
            block.type, block.access, block.count = kind, access, count
            if items:
                item = block.value.enumerated.item
                block.value.enumerated.items = len(items)
                block.value.enumerated.name = items[item].encode()
            else:
                block.value.integer.max = 65535
            return 0
        question = {n: q for q, (n, _) in p.CARD_QUESTIONS[self.driver].items()}[request]
        if question == "version":
            if self.driver == "snd_hdsp":
                block.io_type, block.firmware_rev = 0, 11
            else:
                block.card_type, block.cardname, block.serial, block.firmware_rev = (
                    self.type,
                    b"RME AIO Pro",
                    1234567,
                    212,
                )
        elif question == "settings":
            block.system_sample_rate = 48000
        elif question == "status":
            C.memset(C.addressof(block), 0x55, C.sizeof(block))
            block.card_type = self.type  # what the driver leaves unset
            if self.driver == "snd_hdspe":
                block.version, block.output_level, block.aebo = 3, 6, 1
                block.madi[0] = 9
            else:
                block.sync_madi = 2
        elif question == "mixer":
            if self.driver == "snd_hdsp":
                block.matrix[52 * 3 + 26 + 1] = 8192
            else:
                p.Mixer.from_address(block.mixer).ch[63][127] = 32768
        elif question == "meters":
            block.playback_peaks[4] = 0x7FFF00
            block.playback_rms[4] = 1 << 62
            self.on_meters()
        return 0

    def on_meters(self):
        pass

    def run_probe(self):
        self.p.lines.clear()
        old = os.getcwd()
        os.chdir(self.d)
        [os.remove(f) for f in os.listdir(".") if f.startswith("rme-report")]
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                self.p.main()
            newest = max((f for f in os.listdir(".") if f.startswith("rme-report")), key=len)
            text = Path(newest).read_text()
        finally:
            os.chdir(old)
            self.p.signal.signal(self.p.signal.SIGINT, self.p.signal.default_int_handler)
        for path, flags in self.opened:
            if flags & os.O_ACCMODE == os.O_RDONLY:
                self.assertRegex(path, r"/(controlC\d|hwC\dD0)$")
            else:
                self.assertEqual((path, flags & os.O_ACCMODE), (f"{self.d}/{DIGIFACE_NODE}", os.O_RDWR))
        for path in self.files:
            if path.startswith(f"{self.d}/proc/card"):
                self.assert_listed(self.driver, os.path.relpath(path, self.d).split("/", 2)[2])
        for secret in ("1234567", "12d687", "54321"):
            self.assertNotIn(secret, text)
        return text, out.getvalue()

    def assert_listed(self, driver, name):
        self.assertRegex(name, f"^({READ_IN_PROC}{'|hdsp' if driver == 'snd_hdsp' else ''})$", CHECK_FIRST)

    def test_only_the_listed_questions(self):
        for driver, questions in self.p.CARD_QUESTIONS.items():
            asked = {(number >> 30, number & 0xFF) for number, _ in questions.values()}
            self.assertEqual(asked, {(READ_FROM_DRIVER, number) for number in ASKED[driver]}, CHECK_FIRST)

    def test_only_the_listed_texts(self):
        for driver in ASKED:
            with self.subTest(driver=driver):
                card = self.p.Card(f"{self.d}/card2", driver)
                read = []
                self.p.glob = SimpleNamespace(glob=lambda path: [path])
                self.p.read_text = lambda *path, read=read: str(read.append(os.path.join(*path)))
                self.p.driver_texts(card)
                self.assertTrue(read)
                for path in read:
                    self.assert_listed(driver, os.path.relpath(path, card.proc).replace("[0-9]*", "0").replace("*", "0p"))

    def test_aio_pro(self):
        self.pci("0x1d18", "0x3fc6", "0xd4", "snd_hdspe")
        text, _ = self.run_probe()
        for part in (
            "AIO or AIO Pro",
            "output_level: 6",
            "output 63: 127:32768",
            "playback_peaks 4: 7fff00 to 7fff00",
            "39:7",
            "0='AutoSync' 1='Master' = 1",
            "'Blob' MIXER r--- BYTES x3 = 0c 0b 0a\n",
            "IEC958 x1 = 04" + " 00" * 23 + "\n",
            "aebo: 1",
            "Analog.L",
        ):
            self.assertIn(part, text)
        self.assertNotIn("FAILED:", text)

    def test_hdspe_asks_and_shows_only_what_is_filled(self):
        self.pci("0x1d18", "0x3fc6", "0xd4", "snd_hdspe")
        for kind, there, gone in (
            (5, ["output_level: 6"], ["xlr", "madi"]),
            (4, ["aebo: 1"], ["_level", "xlr", "madi"]),
            (1, ["madi: 9,"], ["aebo", "xlr"]),
            (2, ["xlr: "], ["madi", "aes:"]),
        ):
            self.type = kind
            text, _ = self.run_probe()
            status = text.split(": status\n")[1].split("\n\n")[0]
            for part in there:
                self.assertIn(part, status)
            for part in gone + ["_pid"]:
                self.assertNotIn(part, status)

    def test_hdspm_aio_has_no_madi_status(self):
        self.pci("0x1d18", "0x3fc6", "0xd4", "snd_hdspm")
        self.type = 2
        text, _ = self.run_probe()
        self.assertIn("master_period", text)
        self.assertNotIn("sync_madi", text)

    def test_madiface(self):
        self.pci("0x10ee", "0x3fc6", "0xd5", "snd_hdspm")
        self.type = 1
        text, _ = self.run_probe()
        self.assertIn("MADIface (ExpressCard)", text)
        self.assertIn("sync_madi: 2", text)
        self.assertNotIn("FAILED:", text)

    def test_digiface_playing(self):
        self.pci("0x10ee", "0x3fc5", "0x0b", "snd_hdsp")
        self.write(
            "proc/card2/hdsp", "RME Hammerfall DSP + Digiface\nIRQ: 9 Registers bus: 0xfc VM: 0xffffb2c140a80000"
        )
        self.stream(1000)
        text, _ = self.run_probe()
        for part in (
            "Digiface, Multiface or RPM",
            "output 3: 27:8192",
            "system_sample_rate: 48000",
            "playback_peaks 4",
            "Hammerfall DSP + Digiface\n",
            "VM: (hidden address)",
        ):
            self.assertIn(part, text)
        self.assertNotIn("left out:", text)

    def test_digiface_idle_or_stuck_never_loads_firmware(self):
        q = self.p.CARD_QUESTIONS["snd_hdsp"]
        self.pci("0x10ee", "0x3fc5", "0x0a", "snd_hdsp")
        self.write("proc/card2/hdsp", "NOT IN THE REPORT")
        for position in (None, 1000):  # no stream; a stream that does not move
            self.advance = False
            self.stream(position)
            self.p.told.clear()
            text, out = self.run_probe()
            self.assertNotIn("NOT IN THE REPORT", text)
            self.assertEqual((text.count("left out:"), out.count("Left out: nothing plays")), (3, 1))
            self.assertFalse({q["settings"][0], q["meters"][0]} & set(self.asked))
            self.assertIn(q["mixer"][0], self.asked)
        shutil.rmtree(self.d + "/proc/card2/pcm0p")
        self.asked.clear()
        self.run_probe()  # no firmware at all
        self.assertFalse({n for n, _ in q.values()} & set(self.asked))

    def test_digiface_stream_ends_during_the_meters(self):
        self.pci("0x10ee", "0x3fc5", "0x0b", "snd_hdsp")
        self.write("proc/card2/hdsp", "x")
        self.stream(1000)
        self.p.METER_SECONDS = 1
        meters = []
        self.p.METER_PAUSE = 0.001

        def on_meters():
            meters.append(self.position)
            if len(meters) == LOOKS_BEFORE_THE_END:
                self.advance = False

        self.on_meters = on_meters
        real = self.p.time.sleep
        import time

        self.p.time.sleep = staticmethod(lambda s: (time.sleep(s), real(s)))
        text, _ = self.run_probe()
        self.assertIn("stopped early", text)
        self.assertLess(len(meters), MOST_METER_READS)
        self.assertIn("playback_peaks 4", text)

    def test_hdsp_9632_is_named_only(self):
        self.pci("0x10ee", "0x3fc5", "0x98", "snd_hdsp")
        text, _ = self.run_probe()
        self.assertIn("HDSP 9632", text)
        self.assertEqual(self.opened, [])

    def usb(self, product, driver, sound, power="on"):
        base = "sys/bus/usb/devices/3-2"
        d = (
            bytes([18, 1, 0, 2, 0xEF, 2, 1, 64, 0x39, 0x2A, product & 255, product >> 8, 1, 0, 1, 2, 3, 1])
            + bytes([9, 2, 25, 0, 1, 1, 0, 0xC0, 50])
            + bytes([9, 4, 0, 1, 1, 255, 0, 0, 0])
            + bytes([7, 5, 0x81, 1, 0, 0x0C, 1])
            + bytes([9, 9])
        )
        files = {
            "idVendor": "2a39",
            "idProduct": f"{product:04x}",
            "product": "Babyface Pro (12345670)",
            "serial": "9876541",
            "descriptors": d,
        }
        for n, v in files.items():
            self.write(f"{base}/{n}", v)
        self.write(f"{base}/3-2:1.0/bAlternateSetting", "0")
        self.write(f"{base}/power/control", power)
        self.write(f"{base}/power/runtime_status", "suspended" if power == "auto" else "active")
        self.driver = driver
        if driver:
            os.makedirs(f"{self.d}/drv/{driver}")
            os.symlink(f"{self.d}/drv/{driver}", f"{self.d}/{base}/3-2:1.0/driver")
        if sound:
            os.makedirs(f"{self.d}/{base}/3-2:1.0/sound/card2")
            self.write("dev/controlC2", "")
            self.write("proc/card2/stream0", "Babyface Pro (12345670) : USB Audio")
            self.write("proc/card2/usbmixer", "Card: RME Babyface Pro (12345670) at usb")
            self.write(
                "proc/card2/midi0", "Babyface Pro (12345670)\nOutput 0\n  Owner PID    : 54321\n  Tx bytes     : 5"
            )

    def test_babyface_class_compliant(self):
        self.usb(0x3FB0, "snd-usb-audio", True)
        text, _ = self.run_probe()
        for part in (
            "2a39:3fb0 '",
            "isochronous, 1024 bytes x2",
            "rest, not understood: 09 09",
            "USB Audio",
            "8 controls",
            "id: Pro(hidden serial)",
            "Tx bytes",
            "driver's own copy",
            "power/control on",
        ):
            self.assertIn(part, text)
        for secret in ("12345670", "9876541"):
            self.assertNotIn(secret, text)
        self.assertNotIn("FAILED:", text)
        self.assertLessEqual(set(self.asked), set(self.p.QUESTIONS.values()))

    def test_babyface_that_may_sleep_is_not_woken(self):
        self.usb(0x3FB0, "snd-usb-audio", True, "auto")
        text, _ = self.run_probe()
        self.assertEqual((self.opened, self.asked), ([], []))
        self.assertNotIn("12345670", text)
        for part in (
            "power/control auto, power/runtime_status suspended",
            "On waking, the driver can write",
            "USB Audio",
        ):
            self.assertIn(part, text)

    def test_babyface_cut_and_hex_neighbours(self):
        self.usb(0x3FB0, "snd-usb-audio", True)
        real = self.ioctl
        for name in (b"Pro1234567", b"Babyface12345670", b"Pro1234567_1"):

            def ioctl(fd, request, block, mutate, name=name):
                real(fd, request, block, mutate)
                if request == self.p.QUESTIONS["card"]:
                    block.id = name[:15]
                return 0

            self.p.fcntl.ioctl = staticmethod(ioctl)
            text, _ = self.run_probe()
            self.assertNotRegex(text, r"1234567")

    def test_babyface_usb_mode_without_driver(self):
        self.usb(0x3FC0, None, False)
        text, out = self.run_probe()
        self.assertIn("driver none", text)
        self.assertIn("nothing but ids and descriptors", text)
        self.assertIn("No RME unit was found that runs", out)
        self.assertEqual((self.opened, self.asked), ([], []))

    def digiface(self, product=DIGIFACE_IDS[0], power="on", alternate="0"):
        """A Digiface USB on snd-usb-audio, with the interface of its meters free."""
        self.usb(product, "snd-usb-audio", True, power)
        base = "sys/bus/usb/devices/3-2"
        self.write(f"{base}/product", f"Digiface USB ({SERIAL})")
        self.write(f"{base}/serial", TEXT_SERIAL)
        self.write(f"{base}/busnum", "3")
        self.write(f"{base}/devnum", "9")
        self.write(f"{base}/3-2:1.1/bInterfaceNumber", "01")
        self.write(f"{base}/3-2:1.1/bAlternateSetting", alternate.rjust(2))
        self.write(f"{base}/3-2:1.1/ep_84/type", "Bulk")
        self.write(DIGIFACE_NODE, "")
        self.p.METER_SECONDS = P.METER_SECONDS
        self.now = 0.0
        self.p.time.monotonic = staticmethod(lambda: self.now)
        self.p.time.sleep = staticmethod(self.let_time_pass)
        self.sent = []  # what went to the unit, and the two questions that stay in the kernel
        self.fault = lambda question, count: None  # may raise what the kernel would, or give an answer
        for_cards = self.ioctl
        questions = {number: question for question, number in P.UNIT_QUESTIONS.items()}

        def ioctl(fd, request, block, mutate):
            if request not in questions:
                return for_cards(fd, request, block, mutate)
            assert mutate
            question = questions[request]
            count = sum(one[0] == question for one in self.sent)
            if question == "request":
                self.sent.append((question, block.bRequestType, block.bRequest, block.wValue, block.wIndex))
                size, answer = block.wLength, self.status(count)
            elif question == "transfer":
                self.sent.append((question, block.ep))
                size, answer = block.len, self.frame(count)
            else:
                self.sent.append((question, block.value))
                size, answer = 0, b""
            given = self.fault(question, count)
            answer = answer if given is None else given
            assert len(answer) <= size
            if answer:
                assert block.timeout
                C.memmove(block.data, answer, len(answer))
            return len(answer)

        self.p.fcntl.ioctl = staticmethod(ioctl)

    def unplug(self):
        """Takes the made-up USB unit away, for the next one."""
        for folder in ("sys/bus/usb/devices", "drv"):
            shutil.rmtree(f"{self.d}/{folder}", ignore_errors=True)
        self.p.fcntl.ioctl = staticmethod(self.ioctl)

    def let_time_pass(self, seconds):
        self.now = round(self.now + seconds, 3)

    @staticmethod
    def status(count):
        """The status changes once."""
        return bytes(range(0x10, 0x1F)) + bytes([count >= STATUS_CHANGES])

    @staticmethod
    def frame(count):
        kind = count % KINDS
        levels = bytes([kind + 1, 0, 0, count]) + SERIAL.to_bytes(4, "little")
        return levels.ljust(800, b"\0") + bytes([0xF0 | kind, 0xFF, 0xFF, 0xFF]) * 56

    def names_of_sent(self):
        return [one[0] for one in self.sent]

    def test_digiface_usb(self):
        for product in DIGIFACE_IDS:
            with self.subTest(product=product):
                self.unplug()
                self.digiface(product)
                text, _ = self.run_probe()
                self.assertNotIn("FAILED:", text)
                self.assertNotIn("left out:", text)
                for part in (
                    f"2a39:{product:04x} 'Digiface USB",
                    "8 controls",
                    f"{self.d}/{DIGIFACE_NODE}: opened",
                    "\n0.0: 10111213 14151617 18191a1b 1c1d1e00\n0.9: 10111213 14151617 18191a1b 1c1d1e01\n30 reads",
                    "\n-- read 1 at 0.00 seconds, kind 0, 1024 bytes\n000: 01000000 eeeeeeee 00000000",
                    "\n320: f0ffffff",
                    "\n100 reads. Their kinds, numbered as they first came: 0 1 2 0 1 2",
                ):
                    self.assertIn(part, text)
                self.assertEqual(len(re.findall("^-- read ", text, re.MULTILINE)), KINDS * SECONDS)
                self.assertNotIn("\n040: ", text)  # a row of zeros
                self.assertEqual(
                    self.sent,
                    [("request", 0xC0, 0x11, 0, 0)] * STATUS_READS
                    + [("hold an interface", 1)]
                    + [("transfer", 0x84)] * METER_READS
                    + [("release an interface", 1)],
                )

    def test_digiface_usb_serial_numbers_in_raw_answers(self):
        """Wherever they stand, also over the end of a group and of a row."""
        for form in SERIAL_FORMS:
            for before in range(26, 34):
                with self.subTest(form=form, before=before):
                    self.unplug()
                    self.digiface()
                    frame = b"\x01" * before + form + b"\x02" * 40
                    self.fault = lambda question, _, frame=frame: frame if question == "transfer" else None
                    text, _ = self.run_probe()
                    first = text.split("-- read 1 at")[1].split("\n--")[0]
                    rows = "".join(re.findall("^0[0-9a-f]{2}: (.*)$", first, re.MULTILINE)).replace(" ", "")
                    self.assertEqual(rows, "01" * before + "ee" * len(form) + "02" * 40)

    def test_digiface_usb_exchanged_during_the_run(self):
        """What is plugged in where the unit was is not asked, whatever it is."""
        self.digiface()

        def exchange(line="", real=self.p.note):
            if line == "8 controls":
                os.remove(f"{self.d}/{DIGIFACE_NODE}")
                self.write("sys/bus/usb/devices/3-2/devnum", "10")
                self.write("dev/bus/usb/003/010", "")
            real(line)

        self.p.note = exchange
        text, _ = self.run_probe()
        self.assertIn("FAILED: ENOENT", text)
        self.assertIn("The end.", text)
        self.assertEqual(self.sent, [])

    def test_digiface_usb_in_class_compliant_mode_is_named_only(self):
        self.digiface(DIGIFACE_CLASS_COMPLIANT)
        text, _ = self.run_probe()
        self.assertIn(f"2a39:{DIGIFACE_CLASS_COMPLIANT:04x} 'Digiface USB", text)
        self.assertEqual(self.sent, [])
        self.assertNotIn(DIGIFACE_NODE, text)

    def test_digiface_usb_without_a_driver_is_asked(self):
        self.digiface()
        shutil.rmtree(f"{self.d}/sys/bus/usb/devices/3-2/3-2:1.0")
        text, out = self.run_probe()
        self.assertNotIn("nothing but ids", text)
        self.assertIn("No RME unit was found that runs", out)
        self.assertIn("30 reads", text)
        self.assertIn("100 reads", text)

    def test_digiface_usb_without_access(self):
        self.digiface()
        self.denied = {f"{self.d}/{DIGIFACE_NODE}"}
        text, out = self.run_probe()
        for part in ("left out: no right", "8 controls", "The end."):
            self.assertIn(part, text)
        self.assertIn(f"sudo chmod o+rw {self.d}/{DIGIFACE_NODE}\n", out)
        self.assertEqual(self.sent, [])

    def test_digiface_usb_that_may_sleep_is_not_woken(self):
        self.digiface(power="auto")
        text, _ = self.run_probe()
        self.assertIn("opening its file would wake it", text)
        self.assertEqual((self.opened, self.sent), ([], []))

    def test_digiface_usb_whose_meters_are_held(self):
        def busy(question, _):
            if question == "hold an interface":
                raise OSError(errno.EBUSY, "x")

        for driver, holder in (("usbfs", "a mixer program. To get"), ("snd-other", "snd-other\n")):
            with self.subTest(driver=driver):
                self.unplug()
                self.digiface()
                self.fault = busy
                os.makedirs(f"{self.d}/drv/{driver}")
                os.symlink(f"{self.d}/drv/{driver}", f"{self.d}/sys/bus/usb/devices/3-2/3-2:1.1/driver")
                text, out = self.run_probe()
                for part in ("30 reads", f"left out: interface 1 is held by {holder}", "The end."):
                    self.assertIn(part, text)
                self.assertIn(f"Left out: interface 1 is held by {holder}", out)
                self.assertEqual(self.names_of_sent(), ["request"] * STATUS_READS + ["hold an interface"])

    def test_digiface_usb_never_makes_the_kernel_set_an_interface(self):
        self.digiface(alternate="1")
        text, _ = self.run_probe()
        self.assertIn("interface 1 does not have its first alternate setting", text)
        self.assertEqual(self.names_of_sent(), ["request"] * STATUS_READS)

    def test_digiface_usb_timeout_and_stall(self):
        for number, name in ((errno.ETIMEDOUT, "ETIMEDOUT"), (errno.EPIPE, "EPIPE")):
            for broken, reads in (("request", 0), ("transfer", 0), ("transfer", 4)):
                with self.subTest(error=name, broken=broken, reads=reads):
                    self.unplug()
                    self.digiface()

                    def fail(question, count, number=number, broken=broken, reads=reads):
                        if (question, count) == (broken, reads):
                            raise OSError(number, "x")

                    self.fault = fail
                    text, _ = self.run_probe()
                    self.assertEqual(text.count(f"FAILED: {name}"), 1)
                    self.assertIn("The end.", text)
                    sent = self.names_of_sent()
                    if broken == "transfer":
                        self.assertIn("30 reads", text)
                        self.assertIn(f"\n{reads} reads. Their kinds", text)
                        self.assertEqual(sent.count("transfer"), reads + 1)  # nothing is tried again
                    else:
                        self.assertEqual(sent.count("request"), 1)
                        self.assertIn("100 reads", text)
                    self.assertEqual(sent[-1], "release an interface")

    def test_digiface_usb_unplugged(self):
        for gone_in, there in (("request", "\n0.0: 1011"), ("transfer", "\n-- read 1 at")):
            with self.subTest(gone_in=gone_in):
                self.unplug()
                self.digiface()
                self.gone = False

                def fail(question, count, gone_in=gone_in):
                    self.gone = self.gone or (question == gone_in and count == 1)
                    if self.gone:
                        shutil.rmtree(f"{self.d}/sys/bus/usb/devices/3-2", ignore_errors=True)
                        raise OSError(errno.ENODEV, "x")

                self.fault = fail
                text, _ = self.run_probe()
                self.assertEqual(text.count("FAILED: ENODEV"), 1)
                self.assertIn(there, text)
                self.assertIn("The end.", text)

    def test_digiface_usb_short_answers(self):
        self.digiface()
        short = {("request", 0): b"\x01\x02\x03\x04\x05", ("request", 1): b"", ("transfer", 0): b"\x07" * 12}
        self.fault = lambda question, count: short.get((question, count))
        text, _ = self.run_probe()
        self.assertIn("\n0.0: 01020304 05\n0.1: nothing\n0.2: 1011", text)
        self.assertIn("kind 0, 12 bytes\n000: 07070707 07070707 07070707\n", text)
        self.assertNotIn("FAILED:", text)

    def test_digiface_usb_ctrl_c(self):
        self.digiface()

        def stop(question, count):
            if (question, count) == ("transfer", 4):
                raise KeyboardInterrupt

        self.fault = stop
        text, _ = self.run_probe()
        self.assertIn("STOPPED by Ctrl+C", text)
        self.assertIn("\n4 reads. Their kinds, numbered as they first came: 0 1 2 0", text)
        self.assertEqual(self.names_of_sent()[-1], "release an interface")

    def test_nothing_there(self):
        text, out = self.run_probe()
        self.assertIn("0 found", text)
        self.assertIn("No RME unit", out)

    def test_failures_and_no_access(self):
        self.pci("0x10ee", "0x3fc6", "0xd4", "snd_hdspm")
        self.broken = {self.p.QUESTIONS["list of controls"], self.p.CARD_QUESTIONS["snd_hdspm"]["mixer"][0]}
        text, _ = self.run_probe()
        self.assertEqual(text.count("FAILED: EIO"), 2)
        self.assertIn("playback_peaks 4", text)
        self.denied = {os.path.join(self.p.DEV_SND, f) for f in ("controlC2", "hwC2D0")}
        text, out = self.run_probe()
        self.assertEqual(out.count("only the group audio"), 2)
        self.assertEqual(out.count("Left out: the device could not be opened"), 1)
        self.assertIn("EACCES", text)
        self.assertIn("The end.", text)
        self.assertIn("could not be opened", text)

    def test_ctrl_c(self):
        self.pci("0x10ee", "0x3fc6", "0xd4", "snd_hdspm")

        def stop(_):
            raise KeyboardInterrupt

        self.p.time.sleep = staticmethod(stop)
        text, _ = self.run_probe()
        self.assertIn("STOPPED by Ctrl+C", text)
        self.assertIn("output 63", text)


class Endings(unittest.TestCase):
    def setUp(self):
        self.p = load()
        self.old = os.getcwd()
        self.d = tempfile.mkdtemp()
        os.chdir(self.d)
        self.addCleanup(shutil.rmtree, self.d)
        self.addCleanup(os.chdir, self.old)
        self.addCleanup(signal.signal, signal.SIGINT, signal.default_int_handler)

    def run_it(self):
        out = io.StringIO()
        message = None
        with contextlib.redirect_stdout(out):
            try:
                self.p.main()
            except SystemExit as end:
                message = end.code
            except KeyboardInterrupt:
                self.fail("a traceback after Ctrl+C")
            except OSError as error:
                self.fail(f"a traceback: {error}")
        return message, out.getvalue()

    def test_full_disk(self):
        with open("/dev/full", "wb", buffering=0) as full:
            self.p.open_report = lambda: full
            message, _ = self.run_it()
        self.assertIn("ENOSPC", message)

    def test_ctrl_c_before_the_first_part(self):
        real = self.p.open_report

        def opened():
            f = real()
            os.kill(os.getpid(), signal.SIGINT)
            return f

        def note(line="", real=self.p.note):
            if not self.p.lines:
                real("first")
                os.kill(os.getpid(), signal.SIGINT)
            real(line)

        self.p.note = note
        self.run_it()
        self.assertIn("STOPPED", Path("rme-report.txt").read_text())

    def test_second_ctrl_c(self):
        def again(*_):
            os.kill(os.getpid(), signal.SIGINT)

        self.p.probe = again
        self.p.say = again
        self.run_it()
        self.assertIn("STOPPED", Path("rme-report.txt").read_text())

    def test_root(self):
        real = os

        class Os:
            def __getattr__(s, n):
                return getattr(real, n)

            def geteuid(s):
                return 0

        self.p.os = Os()
        message, _ = self.run_it()
        self.assertIn("normal user", message or "")
        self.assertEqual(os.listdir("."), [])


if __name__ == "__main__":
    unittest.main()
