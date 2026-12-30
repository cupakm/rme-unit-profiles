#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""Reads what Linux knows about the RME units in this computer and writes it to
rme-report.txt (then rme-report-2.txt and so on: no file is ever overwritten).

Run it as your normal user, not with sudo:   python3 rme_probe.py

It asks nothing, takes a few seconds per unit (a Digiface USB: about ten) and needs only
Python 3.9 or newer.

To find RME's units it looks at the vendor ids of all PCI and USB devices. Of the devices only
RME's go into the report, with:
  - ids and USB descriptors, from /sys (the kernel's copy, the unit is not asked)
  - chosen texts of the sound drivers in /proc/asound
  - every ALSA control with its range and value, as "amixer contents" does (the driver of a
    USB unit may ask the unit for some of these values)
  - for PCI and PCIe cards on the drivers snd_hdsp, snd_hdspm and snd_hdspe also the versions,
    the status, the mixer and the meters
  - for a Digiface USB in its normal mode also its own answers, as raw bytes: the status, asked
    for three seconds, and the level meters, read for five
The report also names the kernel, the distribution and the versions of Python, ALSA and the
units' drivers.

It writes no setting, opens no audio or MIDI stream, sends no MIDI, starts no other program and
uses no network. Every question it can put to a driver stands in QUESTIONS and CARD_QUESTIONS,
and all that it can ask of a Digiface USB in UNIT_QUESTIONS, STATUS and METERS: one kind of
request and one kind of transfer, both only from the unit to the computer.

A Digiface on a PCI card is read in full only while something plays or records through it. Do
not switch its box off or on during the run: its driver would load the box's firmware again and
reset its settings, and a question of this script could be what starts that (see need_firmware).

To read the meters of a Digiface USB, the script holds the part of the unit they belong to (a USB
interface of its own, not the one of the sound driver). Only one program can: if a mixer program
runs, the meters are left out, and one that is started during these five seconds may have to wait.

Side effects:
  - A PCI or PCIe card may reset its peak meters when they are read, so the meters of a
    mixer that is open may flicker for five seconds.
  - A driver may write a few lines to the system log.

Serial numbers, process ids, user name, computer name and home folder are left out or hidden;
please look through the report before you send it. It is written after every part, so Ctrl+C
leaves what was read until then.
"""

import contextlib
import ctypes
import errno
import fcntl
import glob
import itertools
import os
import platform
import re
import signal
import sys
import time

METER_SECONDS = 5
METER_PAUSE = 0.05              # seconds between two reads of the meters
CONTROL_SECONDS = 10            # after this no further control is asked for
STATUS_SECONDS = 3
STATUS_PAUSE = 0.1              # seconds between two questions for the status of a Digiface USB
UNIT_TIMEOUT = 500              # milliseconds a Digiface USB has for an answer
CLOCK_CHECK_SECONDS = 0.5       # in this time a running stream must have moved on
MOST_ITEMS = 256                # choices listed of one control
MOST_PLAIN = 16                 # a longer row of values is noted without its zeros
MOST_FRAMES = 20                # frames of a Digiface USB's meters noted in full
MOST_TEXT = 200_000             # characters read of one file

SYS = "/sys"
PROC_ASOUND = "/proc/asound"
DEV_SND = "/dev/snd"
DEV_USB = "/dev/bus/usb"

XILINX, RME_PCI = 0x10EE, 0x1D18        # vendors of the older and the newer cards
MICROCHIP, RME_USB = 0x0424, 0x2A39     # the same for the USB units
XILINX_RME_DEVICES = 0x3FC              # their device ids without the last digit
MICROCHIP_RME_PRODUCTS = 0x3F           # their product ids without the last two digits
HDSP_CARD, HDSPE_CARD = 0x3FC5, 0x3FC6  # PCI device ids
PCI_DRIVERS = ("snd_hdsp", "snd_hdspm", "snd_hdspe")
HDSP_WITHOUT_BOX = 0x64                 # from this PCI revision on: HDSP 9652 and 9632
HDSP_9632 = 0x96                        # from this one on: HDSP 9632
HDSP_64_SOURCES = 0x0A                  # the revision whose mixer has 64 sources, the others 52
USB_DRIVERS = ("snd-usb-audio",)
# The units that are asked themselves, the Digiface USB in its normal mode. Not in class compliant
# mode: no public source says whether it knows these questions there.
ANSWERING_UNITS = ((RME_USB, 0x3F8C), (RME_USB, 0x3FA0))


# ---- The blocks of data the kernel fills in. Names and order are those of the kernel's
# ---- headers sound/asound.h, sound/hdsp.h, sound/hdspm.h and linux/usbdevice_fs.h and of
# ---- snd-hdspe's hdspe.h.

u8, u16, u32, u64 = ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint32, ctypes.c_uint64
i32, long = ctypes.c_int32, ctypes.c_long
text, address = ctypes.c_char, ctypes.c_void_p


class CardInfo(ctypes.Structure):
    _fields_ = [("card", i32), ("pad", i32), ("id", text * 16), ("driver", text * 16),
                ("name", text * 32), ("longname", text * 80), ("reserved_", u8 * 16),
                ("mixername", text * 80), ("components", text * 128)]


class ControlId(ctypes.Structure):
    _fields_ = [("numid", u32), ("iface", i32), ("device", u32), ("subdevice", u32),
                ("name", text * 44), ("index", u32)]


class ControlList(ctypes.Structure):
    _fields_ = [("offset", u32), ("space", u32), ("used", u32), ("count", u32),
                ("pids", address), ("reserved", u8 * 50)]


class IntegerRange(ctypes.Structure):       # also INTEGER64: both have 64 bits here
    _fields_ = [("min", long), ("max", long), ("step", long)]


class EnumItem(ctypes.Structure):
    _fields_ = [("items", u32), ("item", u32), ("name", text * 64)]


class Range(ctypes.Union):
    _fields_ = [("integer", IntegerRange), ("enumerated", EnumItem), ("reserved", u8 * 128)]


class ControlInfo(ctypes.Structure):
    _fields_ = [("id", ControlId), ("type", i32), ("access", u32), ("count", u32),
                ("owner", i32), ("value", Range), ("reserved", u8 * 64)]


class Values(ctypes.Union):
    _fields_ = [("integer", long * 128), ("enumerated", u32 * 128), ("bytes", u8 * 512)]


class ControlValue(ctypes.Structure):
    _fields_ = [("id", ControlId), ("indirect", u32), ("value", Values), ("reserved", u8 * 128)]


class HdspMeters(ctypes.Structure):
    _fields_ = [("input_peaks", u32 * 26), ("playback_peaks", u32 * 26), ("output_peaks", u32 * 28),
                ("input_rms", u64 * 26), ("playback_rms", u64 * 26), ("output_rms", u64 * 26)]


class HdspConfig(ctypes.Structure):
    _fields_ = [("pref_sync_ref", u8), ("wordclock_sync_check", u8), ("spdif_sync_check", u8),
                ("adatsync_sync_check", u8), ("adat_sync_check", u8 * 3), ("spdif_in", u8),
                ("spdif_out", u8), ("spdif_professional", u8), ("spdif_emphasis", u8),
                ("spdif_nonaudio", u8), ("spdif_sample_rate", u32), ("system_sample_rate", u32),
                ("autosync_sample_rate", u32), ("system_clock_mode", u8), ("clock_source", u8),
                ("autosync_ref", u8), ("line_out", u8), ("passthru", u8), ("da_gain", u8),
                ("ad_gain", u8), ("phone_gain", u8), ("xlr_breakout_cable", u8),
                ("analog_extension_board", u8)]


class HdspVersion(ctypes.Structure):
    _fields_ = [("io_type", u32), ("firmware_rev", u16)]


class HdspMixer(ctypes.Structure):
    _fields_ = [("matrix", u16 * 2048)]


class Meters(ctypes.Structure):             # from here on snd_hdspm and snd_hdspe, if not named
    _fields_ = [("input_peaks", u32 * 64), ("playback_peaks", u32 * 64), ("output_peaks", u32 * 64),
                ("input_rms", u64 * 64), ("playback_rms", u64 * 64), ("output_rms", u64 * 64),
                ("speed", u8), ("status2", i32)]


class HdspmConfig(ctypes.Structure):
    _fields_ = [("pref_sync_ref", u8), ("wordclock_sync_check", u8), ("madi_sync_check", u8),
                ("system_sample_rate", u32), ("autosync_sample_rate", u32),
                ("system_clock_mode", u8), ("clock_source", u8), ("autosync_ref", u8),
                ("line_out", u8), ("passthru", u32), ("analog_out", u32)]


class Version(ctypes.Structure):
    _fields_ = [("card_type", u8), ("cardname", text * 20), ("serial", u32),
                ("firmware_rev", u16), ("addons", i32)]


class Mixer(ctypes.Structure):              # for each of 64 outputs: 64 inputs, 64 playbacks
    _fields_ = [("ch", (u32 * 128) * 64)]


class MixerPointer(ctypes.Structure):
    _fields_ = [("mixer", address)]


class HdspmStatus(ctypes.Structure):        # the last seven are of MADI cards only
    _fields_ = [("card_type", u8), ("autosync_source", u32), ("card_clock", u64),
                ("master_period", u32), ("sync_wc", u8), ("sync_madi", u8), ("sync_tco", u8),
                ("sync_in", u8), ("madi_input", u8), ("channel_format", u8), ("frame_format", u8)]


class HdspeStatus(ctypes.Structure):
    _fields_ = [("version", u32), ("sample_rate_denominator", u32), ("sample_rate_numerator", u64),
                ("internal_sample_rate_denominator", u32), ("buffer_size", u32), ("running", u32),
                ("capture_pid", i32), ("playback_pid", i32), ("clock_mode", u32),
                ("internal_freq", u32), ("preferred_ref", u32), ("autosync_ref", u32),
                ("sync", u32 * 16), ("freq", u32 * 16), ("external_freq", u32), ("wck48", u32),
                ("speed_mode", u32), ("clr_tms", u32),
                # From here on each type of card fills only its own part, see HDSPE_OWN_FIELDS:
                ("madi", u32 * 6), ("aes", u32 * 7),
                ("aebo", u32), ("aebi", u32), ("aeb1", u32), ("aeb2", u32), ("spdif_in", u32),
                ("spdif_opt", u32), ("spdif_pro", u32), ("input_level", u32),
                ("output_level", u32), ("phones_level", u32), ("xlr", u32)]


class UnitRequest(ctypes.Structure):        # a request to a USB unit, on its control endpoint
    _fields_ = [("bRequestType", u8), ("bRequest", u8), ("wValue", u16), ("wIndex", u16),
                ("wLength", u16), ("timeout", u32), ("data", address)]


class UnitTransfer(ctypes.Structure):       # a transfer on another endpoint of a USB unit
    _fields_ = [("ep", u32), ("len", u32), ("timeout", u32), ("data", address)]


HDSPE_STATUS_VERSION = 3                    # the layout above
HDSPE_RAIO_FIELDS = ("aebo", "aebi", "aeb1", "aeb2", "spdif_in", "spdif_opt", "spdif_pro")
HDSPE_LEVELS = ("input_level", "output_level", "phones_level")
HDSPE_OWN_FIELDS = {                        # by card type: MADI, MADIface, AIO, AES, RayDAT, AIO Pro
    0: ("madi",), 1: ("madi",), 2: (*HDSPE_RAIO_FIELDS, *HDSPE_LEVELS, "xlr"), 3: ("aes",),
    4: HDSPE_RAIO_FIELDS, 5: HDSPE_RAIO_FIELDS + HDSPE_LEVELS,
}
HDSPM_MADI_TYPES = (0, 1)                   # MADI and MADIface: only they fill the last seven


# ---- Every question this script can ask. All of them read, none sets anything. ----

def number(direction, letter, index, block):
    """The kernel's way to number a request: direction, size of the block, letter, index."""
    return direction << 30 | ctypes.sizeof(block) << 16 | ord(letter) << 8 | index


# Left out on purpose: snd_hdsp 0x42, which loads firmware into the unit.
# What else is not listed the report does not need. A new question is first followed through the
# driver's source, then added to the list in the tests.
ANSWER, ASK_AND_ANSWER = 2, 3
QUESTIONS = {           # to /dev/snd/controlC*, for any sound card
    "card": number(ANSWER, "U", 0x01, CardInfo),
    "list of controls": number(ASK_AND_ANSWER, "U", 0x10, ControlList),
    "description of a control": number(ASK_AND_ANSWER, "U", 0x11, ControlInfo),
    "value of a control": number(ASK_AND_ANSWER, "U", 0x12, ControlValue),
}
CARD_QUESTIONS = {      # to /dev/snd/hwC*D0, for PCI and PCIe cards
    "snd_hdsp": {
        "version": (number(ANSWER, "H", 0x43, HdspVersion), HdspVersion),
        "settings": (number(ANSWER, "H", 0x41, HdspConfig), HdspConfig),
        "mixer": (number(ANSWER, "H", 0x44, HdspMixer), HdspMixer),
        "meters": (number(ANSWER, "H", 0x40, HdspMeters), HdspMeters),
    },
    "snd_hdspm": {
        "version": (number(ANSWER, "H", 0x48, Version), Version),
        "settings": (number(ANSWER, "H", 0x41, HdspmConfig), HdspmConfig),
        "status": (number(ANSWER, "H", 0x47, HdspmStatus), HdspmStatus),
        "mixer": (number(ANSWER, "H", 0x44, MixerPointer), MixerPointer),
        "meters": (number(ANSWER, "H", 0x42, Meters), Meters),
    },
    "snd_hdspe": {
        "version": (number(ANSWER, "H", 0x48, Version), Version),
        "status": (number(ANSWER, "H", 0x49, HdspeStatus), HdspeStatus),
        "mixer": (number(ANSWER, "H", 0x44, MixerPointer), MixerPointer),
        "meters": (number(ANSWER, "H", 0x42, Meters), Meters),
    },
}

# To a Digiface USB itself, through its file in /dev/bus/usb. The kernel takes a question there only
# if the file is open for writing too, but nothing is written: the only request and the only
# transfer are STATUS and METERS below, and TO_COMPUTER in them is their direction. Holding and
# releasing an interface stays inside the kernel, see hold_meters.
UNIT_QUESTIONS = {
    "request": number(ASK_AND_ANSWER, "U", 0, UnitRequest),
    "transfer": number(ASK_AND_ANSWER, "U", 2, UnitTransfer),
    "hold an interface": number(ANSWER, "U", 15, u32),
    "release an interface": number(ANSWER, "U", 16, u32),
}
TO_COMPUTER, VENDOR = 0x80, 0x40
# The status: four little-endian words of 32 bits. The kernel's own driver asks the same for each
# of its controls (sound/usb/mixer_quirks.c, RME Digiface USB, where the bits are named).
STATUS = {"bRequestType": TO_COMPUTER | VENDOR, "bRequest": 0x11, "wLength": 16}
# The meters: a frame per transfer, inputs, playbacks and outputs in turn. Known from Openface
# Mixer (docs/HARDWARE.md, Level meters), which reads them the same way.
METERS = {"ep": TO_COMPUTER | 4, "len": 1024}


class Skipped(Exception):
    """A part that is left out, with the reason."""


class Card:
    """One sound card of an RME unit, with its two devices once they are open."""

    def __init__(self, folder, driver, revision=0, may_sleep=False):
        # The folder is the card's in /sys, .../sound/card2.
        self.index = int(re.sub(r"\D", "", os.path.basename(folder)))
        self.driver = driver
        self.revision = revision                # of a PCI card
        self.may_sleep = may_sleep              # a USB unit that the kernel may put to sleep
        self.proc = os.path.join(PROC_ASOUND, f"card{self.index}")
        self.control = self.hwdep = None


class UsbUnit:
    """A unit that is asked itself."""

    def __init__(self, folder, may_sleep):
        self.folder = folder                    # in /sys
        self.may_sleep = may_sleep
        # A unit that is plugged in anew gets a new number, so this file is never another unit's.
        self.file = os.path.join(DEV_USB, *(f"{int(read_or('0', folder, name)):03}"
                                            for name in ("busnum", "devnum")))


# ---- The report ----

lines = []
serials = set()         # serial numbers in every form they may show up in
serial_bytes = set()    # the same for the raw answers of a unit
names = set()           # user name, computer name, home folder
report_file = None


def note(line=""):
    lines.append(line)


SHORTEST_SERIAL = 4         # a shorter one would blank ordinary numbers
LONG_SERIAL = 5             # from this length on a number is hidden also inside other text
HIDDEN_BYTE = b"\xee"       # stands for each byte of a serial number in a raw answer


def hide_serial(serial):
    """Remembers a serial number, in the decimal and the hexadecimal form drivers print, and as
    the bytes of its text and of its number."""
    serial = str(serial).strip()
    if len(serial.lstrip("0")) >= SHORTEST_SERIAL:
        serials.add(serial.lstrip("0"))
        serial_bytes.add(serial.lstrip("0").encode())
        if serial.isdigit():
            serials.add(f"{int(serial):x}")
        if re.fullmatch("[0-9A-Fa-f]+", serial):
            value = int(serial, 10 if serial.isdigit() else 16)
            size = max(ctypes.sizeof(u32), (value.bit_length() + 7) // 8)
            serial_bytes.update(value.to_bytes(size, order) for order in ("little", "big"))


def without_serials(data):
    for one in sorted(serial_bytes, key=len, reverse=True):
        data = data.replace(one, HIDDEN_BYTE * len(one))
    return data


def report_text():
    result = "\n".join(lines) + "\n"
    result = re.sub(r"\(\d{5,}\)?", "(hidden serial)", result)              # Babyface (12345678)
    for serial in sorted(serials, key=len, reverse=True):
        # Long decimal ones are hidden wherever they stand, as in Pro12345678.
        before, after = ("", "") if serial.isdigit() and len(serial) >= LONG_SERIAL else (
            "(?<![0-9A-Fa-f])", "(?![0-9A-Fa-f])")
        result = re.sub(f"{before}0*{re.escape(serial)}{after}", "(hidden serial)", result)
    for name in sorted(names, key=len, reverse=True):
        result = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "(hidden name)", result)
    result = re.sub(r"\bHDSP(e\d|Mx[0-9a-f])\w+", "(hidden serial)", result)    # names of cards
    result = re.sub(r"\b(VM:|capture|playback) (0x)?[0-9a-f]{8,}", r"\1 (hidden address)", result)
    return re.sub(r"(?i)\b(serial:?|S/N) +(0x)?[0-9a-f]*\d[0-9a-f]*\b", r"\1 (hidden serial)", result)


def save():
    data = report_text().encode(errors="replace")
    report_file.seek(0)
    while data:
        data = data[report_file.write(data):]
    report_file.truncate()


def reason(error):
    if isinstance(error, OSError) and error.errno:
        return f"{errno.errorcode.get(error.errno, error.errno)} ({os.strerror(error.errno)})"
    return f"{type(error).__name__} {error}"


told = set()         # reasons already on the terminal


def part(title, work, *arguments):
    """Runs one part of the report. If it fails, that is written and the next part follows."""
    note()
    note(f"== {title}")
    result = None
    try:
        result = work(*arguments)
    except Skipped as why:
        note(f"left out: {why}")
        if str(why) not in told:
            told.add(str(why))
            say(f"  Left out: {why}")
    except Exception as error:      # noqa: BLE001 - whatever fails, the other parts follow
        note(f"FAILED: {reason(error)}")
    save()
    return result


# ---- Reading files ----

def read_text(*path):
    with open(os.path.join(*path), encoding="utf-8", errors="replace") as file:
        return file.read(MOST_TEXT).strip()


def read_or(default, *path):
    try:
        return read_text(*path)
    except OSError:
        return default


def hexadecimal(*path):
    return int(read_or("0", *path) or "0", 16)


def driver_of(device):
    link = os.path.join(device, "driver")
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else "none"


def file_text(path):
    """Notes a file with its content, without lines that hold a process id."""
    note(f"-- {path}")
    try:
        note(re.sub(r"(?m)^.*\bPID\b.*\n?", "", read_text(path)))
    except OSError as error:
        note(f"cannot be read: {reason(error)}")


# ---- Finding the units, from /sys. No device is opened here. ----

def system():
    note(f"kernel {platform.release()} {platform.version()} {platform.machine()}")
    name = re.search(r'^PRETTY_NAME="?([^"\n]*)', read_or("", "/etc/os-release"),
                     re.MULTILINE)
    note(f"system {name.group(1) if name else 'unknown'}, Python {platform.python_version()}")
    note(f"ALSA: {read_or('/proc/asound/version cannot be read', PROC_ASOUND, 'version')}")


def pci_name(vendor, device, revision):
    if device == HDSP_CARD:
        if revision < HDSP_WITHOUT_BOX:
            return "Hammerfall DSP card (PCI or CardBus) for a Digiface, Multiface or RPM"
        return "HDSP 9652" if revision < HDSP_9632 else "HDSP 9632"
    if device == HDSPE_CARD:
        return {211: "HDSPe RayDAT", 212: "HDSPe AIO or AIO Pro",
                213: "HDSPe MADIface (ExpressCard)"}.get(revision, "HDSP or HDSPe card, MADI or AES")
    return "RME card" if vendor == RME_PCI else "card with a Xilinx id, perhaps an older RME"


def pci_units():
    """Lists RME's PCI and PCIe cards and returns their sound cards."""
    cards, found = [], 0
    for path in sorted(glob.glob(os.path.join(SYS, "bus/pci/devices/*"))):
        vendor, device, revision = (hexadecimal(path, name)
                                    for name in ("vendor", "device", "revision"))
        is_audio = read_or("", path, "class").startswith("0x04")
        if vendor != RME_PCI and not (vendor == XILINX and (
                is_audio or device >> 4 == XILINX_RME_DEVICES)):
            continue
        found += 1
        driver = driver_of(path)
        note(f"{os.path.basename(path)}: {vendor:04x}:{device:04x} revision {revision}, "
             f"{pci_name(vendor, device, revision)}, driver {driver}")
        note("  " + ", ".join(f"{name} {read_or('?', path, name)}" for name in
                              ("class", "subsystem_vendor", "subsystem_device",
                               "current_link_speed", "current_link_width")))
        if driver == "snd_hdsp" and revision >= HDSP_WITHOUT_BOX:
            note("  this script does not know the layout of this card: not looked at further")
        else:
            cards += sound_cards(path, driver, PCI_DRIVERS, revision=revision)
    note(f"{found} found")
    return cards


def usb_units():
    """Lists RME's USB units with their descriptors. Returns their sound cards and those units
    that are asked themselves."""
    cards, units, found = [], [], 0
    for path in sorted(glob.glob(os.path.join(SYS, "bus/usb/devices/*"))):
        vendor, product = hexadecimal(path, "idVendor"), hexadecimal(path, "idProduct")
        if vendor != RME_USB and not (
                vendor == MICROCHIP and product >> 8 == MICROCHIP_RME_PRODUCTS):
            continue
        found += 1
        # The serial number, and another one in the name, are read to keep them out of the report.
        for serial in [read_or("", path, "serial"), *re.findall(r"\d{4,}", read_or("", path, "product"))]:
            hide_serial(serial)
        note(f"{os.path.basename(path)}: {vendor:04x}:{product:04x} '{read_or('?', path, 'product')}'")
        note("  " + ", ".join(f"{name} {read_or('?', path, name)}" for name in
                              ("manufacturer", "bcdDevice", "version", "speed", "bNumConfigurations",
                               "bConfigurationValue", "bMaxPower", "power/control",
                               "power/runtime_status")))
        may_sleep = read_or("auto", path, "power/control") != "on"
        drivers = set()
        for interface in sorted(glob.glob(os.path.join(path, "*:*"))):
            driver = driver_of(interface)
            drivers.add(driver)
            note(f"  interface {os.path.basename(interface)}: driver {driver}, alternate setting "
                 f"{read_or('?', interface, 'bAlternateSetting')}, '{read_or('', interface, 'interface')}'")
            cards += sound_cards(interface, driver, USB_DRIVERS, may_sleep=may_sleep)
        if (vendor, product) in ANSWERING_UNITS:
            units.append(UsbUnit(path, may_sleep))
        elif drivers <= {"none"}:
            note("  no driver runs this unit in this mode: nothing but ids and descriptors can be read")
        descriptors(path)
    note(f"{found} found")
    return cards, units


def sound_cards(device, driver, known, **details):
    folders = glob.glob(os.path.join(device, "sound", "card*"))
    if driver in known:
        return [Card(folder, driver, **details) for folder in folders]
    if folders:
        note(f"  a sound card by the driver {driver}, which is not known here: not looked at")
    return []


DEVICE, CONFIGURATION, INTERFACE, ENDPOINT = 1, 2, 4, 5             # kinds of descriptors
SMALLEST = {DEVICE: 18, CONFIGURATION: 9, INTERFACE: 9, ENDPOINT: 7}
DESCRIPTOR_HEAD = 2                         # bytes: size and kind


def descriptors(path):
    """Notes the USB descriptors the kernel read when the unit was connected: meaning, raw bytes."""
    try:
        with open(os.path.join(path, "descriptors"), "rb") as file:
            data = file.read(MOST_TEXT)
    except OSError as error:
        note(f"  descriptors cannot be read: {reason(error)}")
        return
    note(f"  descriptors, {len(data)} bytes")
    position = 0
    while position < len(data):
        size = data[position]
        one = data[position:position + size]
        if size < DESCRIPTOR_HEAD or len(one) < size:
            note(f"    rest, not understood: {data[position:].hex(' ')}")
            return
        note(f"    {descriptor_name(one)}: {one.hex(' ')}")
        position += size


def descriptor_name(one):
    kind = one[1]
    whole = len(one) >= SMALLEST.get(kind, DESCRIPTOR_HEAD)
    if kind == DEVICE and whole:
        return "device"
    if kind == CONFIGURATION and whole:
        return f"configuration {one[5]}, {one[4]} interfaces"
    if kind == INTERFACE and whole:
        return (f"interface {one[2]} alternate {one[3]}, {one[4]} endpoints, "
                f"class {one[5]:02x} {one[6]:02x} {one[7]:02x}")
    if kind == ENDPOINT and whole:
        transfer = ("control", "isochronous", "bulk", "interrupt")[one[3] & 3]
        packet = one[4] | one[5] << 8
        return (f"  endpoint {one[2]:02x} {'in' if one[2] & 0x80 else 'out'}, {transfer}, "
                f"{packet & 0x7FF} bytes x{(packet >> 11 & 3) + 1}, interval {one[6]}")
    return {0x0B: "interfaces that belong together", 0x24: "  class, interface",
            0x25: "  class, endpoint", 0x30: "  USB 3 endpoint"}.get(kind, f"  type {kind:02x}")


# ---- Reading one sound card ----

def open_devices(card):
    """Opens the control device and, of a PCI card, the driver's own device. Only for reading."""
    note(f"driver {card.driver}, " + ", ".join(
        f"{name} {read_or('not given', SYS, 'module', card.driver.replace('-', '_'), name) or 'none'}"
        for name in ("version", "srcversion", "taint")))
    if card.may_sleep:
        raise Skipped("the kernel may put this USB unit to sleep, and reading a control would wake it. "
                      "On waking, the driver can write its own copy of the settings to the unit. So the "
                      "names and the controls are not read")
    wanted = [("control", f"controlC{card.index}")]
    if card.driver in CARD_QUESTIONS:
        wanted.append(("hwdep", f"hwC{card.index}D0"))
    for kind, name in wanted:
        path = os.path.join(DEV_SND, name)
        try:
            setattr(card, kind, os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC))
            note(f"{path}: opened for reading")
        except OSError as error:
            note(f"{path}: cannot be opened: {reason(error)}")
            if error.errno == errno.EACCES:
                hint = "a user logged in at the computer itself may; over ssh, only the group audio"
                note(f"  ({hint})")
                say(f"  {path} cannot be opened: {hint}")


def close_devices(card):
    for device in (card.control, card.hwdep):
        if device is not None:
            os.close(device)


def ask(device, request, block):
    if device is None:
        raise Skipped("the device could not be opened")
    fcntl.ioctl(device, request, block, True)
    return block


def ask_card(card, question):
    request, block = CARD_QUESTIONS[card.driver][question]
    return ask(card.hwdep, request, block())


def decoded(raw):
    return raw.decode(errors="replace")


def card_names(card):
    info = ask(card.control, QUESTIONS["card"], CardInfo())
    serial = re.search(r"S/N (0x)?([0-9a-f]+)", decoded(info.longname))
    if serial:
        hide_serial(int(serial.group(2), 16 if serial.group(1) else 10))
    for run in re.findall(r"\d{5,}", decoded(info.id)):         # Pro12345678, perhaps cut short
        hide_serial(run)
    for name in ("id", "driver", "name", "longname", "mixername", "components"):
        note(f"{name}: {decoded(getattr(info, name))}")


def driver_texts(card):
    """Notes the files of /proc/asound/card* that are named here, no others."""
    patterns = ["ports.in", "ports.out", "usbid", "usbmixer", "stream[0-9]*", "midi[0-9]*",
                "pcm*/info", "pcm*/sub0/hw_params"]
    for pattern in patterns:
        for path in sorted(glob.glob(os.path.join(card.proc, pattern))):
            file_text(path)


def driver_state(card):
    """Notes the main text of snd_hdsp."""
    need_firmware(card)
    file_text(os.path.join(card.proc, "hdsp"))


def need_box(card):
    """Only for snd_hdsp. Until its box has firmware, a card has no streams, and even the
    question for the version would make the driver write to it."""
    if not glob.glob(os.path.join(card.proc, "pcm*")):
        raise Skipped("the unit has no firmware yet, or no box is connected to the card")


def need_firmware(card):
    """Only for snd_hdsp. If the Digiface was switched off since the computer started, this
    driver loads its firmware again as soon as anybody asks for the settings, the meters or the
    main text, and sets everything to its defaults. So these are read only while a stream runs
    and moves on: no stream does without the firmware."""
    if card.driver != "snd_hdsp":
        return
    before = stream_positions(card)
    if before:
        time.sleep(CLOCK_CHECK_SECONDS)
        if has_moved(before, stream_positions(card)):
            return
    raise Skipped("nothing plays or records through this unit now, and then this question could "
                  "make the driver load the unit's firmware anew. To get this part too, play "
                  "something through the unit and start the script again")


def has_moved(before, after):
    return any(after.get(stream, position) != position for stream, position in before.items())


def stream_positions(card):
    """Finds the running streams and how far each of them is."""
    positions = {}
    for path in glob.glob(os.path.join(card.proc, "pcm*", "sub0", "status")):
        found = re.search(r"^state: RUNNING.*^hw_ptr\s*: (\d+)", read_or("", path),
                          re.MULTILINE | re.DOTALL)
        if found:
            positions[path] = int(found.group(1))
    return positions


INTERFACES = ("CARD", "HWDEP", "MIXER", "PCM", "RAWMIDI", "TIMER", "SEQUENCER")
TYPES = ("NONE", "BOOLEAN", "INTEGER", "ENUMERATED", "BYTES", "IEC958", "INTEGER64")
BOOLEAN, INTEGER, ENUMERATED, BYTES, INTEGER64 = 1, 2, 3, 4, 6
IEC958_BYTES = 24
ACCESS = (("r", 1), ("w", 2), ("v", 4), ("i", 0x100))       # read, write, volatile, inactive
READABLE = 1
PRIVATE = (b"Serial", b"Capture PID", b"Playback PID")


def controls(card):
    """Notes each control: number, interface, name, access, type, count, range = value."""
    found = ask(card.control, QUESTIONS["list of controls"], ControlList())
    ids = (ControlId * found.count)()
    found = ControlList(space=found.count, pids=ctypes.addressof(ids))
    ask(card.control, QUESTIONS["list of controls"], found)
    note(f"{found.used} controls")
    if card.driver in USB_DRIVERS:
        note("On a Babyface Pro the values are the driver's own copy, which can differ from the unit.")
    end = time.monotonic() + CONTROL_SECONDS
    for one in ids[:found.used]:
        if time.monotonic() > end:
            note(f"stopped after {CONTROL_SECONDS} seconds, the others are not read")
            return
        line = f"{one.numid} '{decoded(one.name)}'"
        if one.index or one.device or one.subdevice:
            line += f" index {one.index} device {one.device}.{one.subdevice}"
        try:
            note(f"{line} {control(card, one)}")
        except OSError as error:
            note(f"{line} FAILED: {reason(error)}")


def control(card, one):
    info = ask(card.control, QUESTIONS["description of a control"], ControlInfo(id=one))
    access = "".join(letter if info.access & bit else "-" for letter, bit in ACCESS)
    line = f"{pick(INTERFACES, one.iface)} {access} {pick(TYPES, info.type)} x{info.count}"
    if info.type in (INTEGER, INTEGER64):
        span = info.value.integer
        line += f" {span.min}..{span.max} step {span.step}"
    elif info.type == ENUMERATED:
        line += " " + " ".join(choices(card, info))
    if one.name in PRIVATE:
        return f"{line} = (not asked)"
    if not info.access & READABLE:
        return line
    value = ask(card.control, QUESTIONS["value of a control"], ControlValue(id=one)).value
    if info.type == ENUMERATED:
        return f"{line} = {listed(value.enumerated[:info.count])}"
    if info.type in (BOOLEAN, INTEGER, INTEGER64):
        return f"{line} = {listed(value.integer[:info.count])}"
    size = info.count if info.type == BYTES else IEC958_BYTES
    return f"{line} = {bytes(value.bytes[:size]).hex(' ')}"


def choices(card, info):
    for item in range(min(info.value.enumerated.items, MOST_ITEMS)):
        one = ControlInfo(id=info.id)
        one.value.enumerated.item = item
        ask(card.control, QUESTIONS["description of a control"], one)
        yield f"{item}='{decoded(one.value.enumerated.name)}'"


def pick(table, value):
    return table[value] if 0 <= value < len(table) else str(value)


def listed(values):
    """All values, or of a long row those that are not zero."""
    if len(values) <= MOST_PLAIN:
        return ",".join(map(str, values))
    return " ".join(f"{i}:{value}" for i, value in enumerate(values) if value) or "all zero"


def answer(card, question):
    """Notes every field of an answer under the name it has in the driver's header."""
    if card.driver == "snd_hdsp":
        need_box(card)
        if question == "settings":
            need_firmware(card)
    block = ask_card(card, question)
    shown = [name for name, _ in block._fields_
             if name not in ("serial", "capture_pid", "playback_pid")]
    if isinstance(block, HdspmStatus) and block.card_type not in HDSPM_MADI_TYPES:
        shown = shown[:shown.index("sync_wc")]
    if isinstance(block, HdspeStatus):
        if block.version != HDSPE_STATUS_VERSION:
            note(f"version {block.version} of this answer is not known here")
            return
        card_type = ask_card(card, "version").card_type
        shown = [*shown[:shown.index("madi")], *HDSPE_OWN_FIELDS.get(card_type, ())]
    for name in shown:
        value = getattr(block, name)
        if isinstance(value, ctypes.Array):
            value = ",".join(map(str, value))
        note(f"{name}: {decoded(value) if isinstance(value, bytes) else value}")


def mixer(card):
    """Notes every gain that is not zero, from the driver's copy: the raw values."""
    if card.driver == "snd_hdsp":
        need_box(card)
        gains = ask_card(card, "mixer").matrix[:]
        width = 64 if card.revision == HDSP_64_SOURCES else 52         # a row: inputs, then playbacks
    else:
        matrix = Mixer()
        request, _ = CARD_QUESTIONS[card.driver]["mixer"]
        ask(card.hwdep, request, MixerPointer(ctypes.addressof(matrix)))
        gains = [gain for row in matrix.ch for gain in row]
        width = 128
    note(f"per output source:gain, by the card's own numbers from 0; playbacks start at source "
         f"{width // 2}; 32768 is 0 dB")
    for output in range((len(gains) + width - 1) // width):
        row = gains[output * width:(output + 1) * width]
        if any(row):
            note(f"output {output}: " + " ".join(f"{i}:{gain}" for i, gain in enumerate(row) if gain))
    note(f"{sum(map(bool, gains))} gains are not zero. The others are off or, with some versions of "
         "snd_hdspe, not known to the driver")


def meters(card):
    """Reads the meters for five seconds and notes the raw range of each that was not zero."""
    need_firmware(card)
    ask_card(card, "meters")        # not used: holds the peaks since anybody last read them
    lowest, highest, last, reads = {}, {}, None, 0
    positions = stream_positions(card)
    now = checked = time.monotonic()
    end = now + METER_SECONDS
    while now < end:
        time.sleep(METER_PAUSE)
        now = time.monotonic()
        if card.driver == "snd_hdsp" and now - checked >= CLOCK_CHECK_SECONDS:      # see need_firmware
            before, positions, checked = positions, stream_positions(card), now
            if not has_moved(before, positions):
                note("stopped early: nothing plays or records through this unit any more")
                break
        last = ask_card(card, "meters")
        reads += 1
        for name, _ in last._fields_:
            if name.endswith(("_peaks", "_rms")):
                for channel, value in enumerate(getattr(last, name)):
                    key = name, channel
                    lowest[key] = min(value, lowest.get(key, value))
                    highest[key] = max(value, highest.get(key, value))
    note(f"{reads} reads. Raw hexadecimal values: lowest to highest, all others stayed 0")
    for (name, channel), value in highest.items():
        if value:
            note(f"{name} {channel}: {lowest[name, channel]:x} to {value:x}")
    if last is not None and hasattr(last, "speed"):
        note(f"speed {last.speed}, status2 {last.status2 & 0xFFFFFFFF:08x}")


def read_card(card):
    title = f"Sound card {card.index}"
    say(f"Reading sound card {card.index} ({card.driver}) ...")
    try:
        part(f"{title}: driver and devices", open_devices, card)
        part(f"{title}: names", card_names, card)
        part(f"{title}: texts in /proc/asound", driver_texts, card)
        part(f"{title}: controls", controls, card)
        if card.driver == "snd_hdsp":
            part(f"{title}: the driver's main text", driver_state, card)
        if card.driver in CARD_QUESTIONS:
            for question in CARD_QUESTIONS[card.driver]:
                if question not in ("mixer", "meters"):
                    part(f"{title}: {question}", answer, card, question)
            part(f"{title}: mixer", mixer, card)
            part(f"{title}: meters", meters, card)
    finally:
        close_devices(card)


# ---- Asking a Digiface USB itself ----

def open_unit(unit):
    """Opens the unit's file. The unit does not notice, unless it sleeps."""
    if unit.may_sleep:
        raise Skipped("the kernel may put this USB unit to sleep, and opening its file would wake it")
    try:
        device = os.open(unit.file, os.O_RDWR | os.O_CLOEXEC)
    except OSError as error:
        if error.errno == errno.EACCES:
            raise Skipped("no right to open the unit. The udev rule of Openface Mixer gives it. Without "
                          "it this does, until the unit is unplugged; then start the script again: "
                          f"sudo chmod o+rw {unit.file}") from None
        raise
    note(f"{unit.file}: opened")
    return device


def every(pause, seconds):
    """Yields the time since the start, again and again until the seconds are over."""
    start = time.monotonic()
    while (now := time.monotonic() - start) < seconds:
        yield now
        time.sleep(pause)


def answer_of(device, question, block, size):
    """Asks the unit and returns the bytes that came, which can be fewer than the size."""
    data = ctypes.create_string_buffer(size)
    block.timeout, block.data = UNIT_TIMEOUT, ctypes.addressof(data)
    count = fcntl.ioctl(device, UNIT_QUESTIONS[question], block, True)
    return without_serials(data.raw[:count])


RAW_FORM = f"bytes as they came (a serial number: {HIDDEN_BYTE.hex()})"


def raw(data):
    """The bytes in the order they came, in groups of four."""
    return data.hex(" ", -4) or "nothing"


def unit_status(device):
    """Asks for the status again and again and notes each answer that differs from the last."""
    note(f"request 0x{STATUS['bRequest']:02x} for {STATUS['wLength']} bytes. Seconds since the first, "
         f"{RAW_FORM}")
    last, reads = None, 0
    for now in every(STATUS_PAUSE, STATUS_SECONDS):
        status = answer_of(device, "request", UnitRequest(**STATUS), STATUS["wLength"])
        reads += 1
        if status != last:
            note(f"{now:.1f}: {raw(status)}")
        last = status
    note(f"{reads} reads, all others were like the one before")


USBFS = "usbfs"         # the driver that stands for a program


@contextlib.contextmanager
def hold_meters(device, folder):
    """Holds the interface of the meters while they are read. Never one that somebody has, and
    only one with its first alternate setting: any other the kernel would set back to the first
    on releasing it, and that is a request which changes something in the unit."""
    endpoints = glob.glob(os.path.join(folder, "*:*", f"ep_{METERS['ep']:02x}"))
    if not endpoints:
        raise Skipped(f"this unit has no endpoint {METERS['ep']:02x} now")
    folder = os.path.dirname(endpoints[0])
    interface = u32(int(read_text(folder, "bInterfaceNumber"), 16))
    if int(read_text(folder, "bAlternateSetting")):
        raise Skipped(f"interface {interface.value} does not have its first alternate setting")
    try:
        fcntl.ioctl(device, UNIT_QUESTIONS["hold an interface"], interface, True)
    except OSError as error:
        if error.errno != errno.EBUSY:
            raise
        holder = driver_of(folder)
        if holder == USBFS:
            holder = ("a mixer program. To get this part too, close it and start the script again. "
                      "Openface Mixer goes on in the background after it is closed; systemctl --user "
                      "stop openface-mixer-engine ends that, the same with start brings it back")
        raise Skipped(f"interface {interface.value} is held by {holder}") from None
    try:
        yield
    finally:
        with contextlib.suppress(OSError):          # the unit may be unplugged
            fcntl.ioctl(device, UNIT_QUESTIONS["release an interface"], interface, True)


KIND_BYTES = 8          # the last bytes of a frame are the same in all frames of a kind
ROW_BYTES = 32


def unit_meters(device, folder):
    """Reads the meters for five seconds and notes one frame of each kind per second."""
    kinds, noted, order = [], set(), []
    with hold_meters(device, folder):
        note(f"endpoint {METERS['ep']:02x}, {METERS['len']} bytes per read. Position in hex, {RAW_FORM}, "
             "rows of zeros left out")
        try:
            for now in every(METER_PAUSE, METER_SECONDS):
                frame = answer_of(device, "transfer", UnitTransfer(**METERS), METERS["len"])
                if frame[-KIND_BYTES:] not in kinds:
                    kinds.append(frame[-KIND_BYTES:])
                kind = kinds.index(frame[-KIND_BYTES:])
                order.append(kind)
                if (kind, int(now)) not in noted and len(noted) < MOST_FRAMES:
                    noted.add((kind, int(now)))
                    note(f"-- read {len(order)} at {now:.2f} seconds, kind {kind}, {len(frame)} bytes")
                    for start in range(0, len(frame), ROW_BYTES):
                        if any(frame[start:start + ROW_BYTES]):
                            note(f"{start:03x}: {raw(frame[start:start + ROW_BYTES])}")
        finally:
            note(f"{len(order)} reads. Their kinds, numbered as they first came: {' '.join(map(str, order))}")


def read_unit(unit):
    name = os.path.basename(unit.folder)
    title = f"USB unit {name}"
    say(f"Reading the USB unit {name} itself, {STATUS_SECONDS + METER_SECONDS} seconds ...")
    device = part(f"{title}: its file", open_unit, unit)
    if device is None:
        return
    try:
        part(f"{title}: status", unit_status, device)
        part(f"{title}: meters", unit_meters, device, unit.folder)
    finally:
        os.close(device)


# ---- The run ----

def say(message):
    with contextlib.suppress(OSError):          # the terminal may be closed
        print(message, flush=True)


def open_report():
    """Creates the report under the first name that is still free."""
    for count in itertools.count(1):
        try:
            return open(f"rme-report{f'-{count}' if count > 1 else ''}.txt", "xb", buffering=0)
        except FileExistsError:
            pass


def probe():
    home = os.path.expanduser("~")
    names.update(name for name in (platform.node(), os.environ.get("USER"), home,
                                   os.path.basename(home))
                 if name not in (None, "", "/", "/root", "root"))
    part("System", system)
    cards = part("RME cards on PCI and PCIe", pci_units) or []
    usb_cards, units = part("RME units on USB", usb_units) or ([], [])
    cards += usb_cards
    if not cards:
        message = "No RME unit was found that runs on a sound driver this script knows."
        note()
        note(message)
        say(message + " The report still says what is connected.")
    for card in cards:
        read_card(card)
    for unit in units:
        read_unit(unit)


def stop(_signal, _frame):
    """The first Ctrl+C ends the run; a second one must not spoil the report."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    global report_file
    if ctypes.sizeof(address) != ctypes.sizeof(u64) or not sys.platform.startswith("linux"):
        sys.exit("This script needs 64-bit Linux.")
    if os.geteuid() == 0:
        sys.exit("Please run this script as your normal user, not as root or with sudo.")
    signal.signal(signal.SIGINT, stop)
    try:
        try:
            report_file = open_report()
            note("RME probe 3, only reads")
            note("'FAILED' and 'left out' are notes for the developer, not faults of the unit.")
            probe()
            note()
            note("The end.")
            signal.signal(signal.SIGINT, signal.SIG_IGN)
        except KeyboardInterrupt:
            note()
            note("STOPPED by Ctrl+C: the report ends here.")
            say("\nStopped.")
        if report_file is None:
            sys.exit("No report was begun.")
        save()
        report_file.close()
    except OSError as error:
        sys.exit(f"The report cannot be written in this folder, or not to its end: {reason(error)}.\n"
                 "Please start the script from another folder, on a disk with free space.")
    say(f"\nThe report is {os.path.abspath(report_file.name)}\n"
        "It is plain text: please look through it before you send it.")


if __name__ == "__main__":
    if sys.argv[1:]:
        sys.exit(__doc__)
    main()
