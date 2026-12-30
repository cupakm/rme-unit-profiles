#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Marek Cupak
# SPDX-License-Identifier: MIT
"""Checks RME unit profiles, format version 2. Needs only Python 3.9 or newer, nothing to install.

  check FILE... [--dump DUMP]   each file against the schema and against what a schema cannot say (names,
                                spaces, addresses, runs, field widths, evidence, the file's layout), and
                                the files against each other; with --dump one unit's dump (lines of
                                address and value, hex): every address in it is a param in range or reserved
  format FILE...                rewrites files in the one layout, so a diff shows a change and nothing else
  tested                        writes what is and is not tested, from the evidence of every file in profiles/:
                                docs/tested.md and the table in README.md

Exit status: 0 clean, 1 findings (one per line), 2 a usage error.
"""

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict, namedtuple
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "schema" / "rme-unit-profile-2.schema.json"
# What `tested` writes: a page, and a table between two lines of the README.
README, TESTED_PAGE = ROOT / "README.md", ROOT / "docs" / "tested.md"
TABLE_BEGIN, TABLE_END = "<!-- written by tools/rme_unit_profile.py tested -->\n", "<!-- end -->\n"
# The layout: an object or list that fits into a line stays on one.
LINE_WIDTH = 120
INDENT = 1
KEY_PUNCTUATION = '"": '  # what stands around a key in its line

DEFAULT_SPACE = "registers"
MOST_DB, SILENCE_DB = 150, -30  # no level or gain of a unit reaches the first, what it takes for silence lies below the second
DEFAULT_ACCESS = "read-write"
REPORTED = ("read-write", "read-only")  # what a unit sends: in a dump, an answer or a notice
BYTE_BITS = 8
REQUEST_BITS = 16  # a vendor request's value, and its index
RMS_BYTES, PEAK_BYTES, TAG_BYTES = 8, 4, 4  # a level and a transfer's tag
START_MASK_BITS = 32  # value and index of the start request
REGISTER_BITS, SYSEX_BITS = 15, 7  # an address in a register word, and in a SysEx message
REGISTER_VALUE_BITS, PARAMETER_BITS, ARC_WORD_BITS = 16, 14, 24
CONTROL_BITS, GAIN_BITS = 32, 16  # a value of a driver's control, and a gain of its mixer
MIXER_SOURCES, MIXER_OUTPUTS = 128, 64  # what a mixer's control can name
WHOLE_SHIFT, TENTHS = 7, 10  # tenths-v1
RANGED = {"number", "tenths-v1", "sign-magnitude"}  # encodings that yield a number between min and max
DUMPED = {"register-words", "parameter-sysex"}  # carriers whose whole space a unit reports when asked
BULK_KEYS = {"interface", "out", "in"}
# What names the other end of a transport, by its mode; any other mode has a USB id.
IDENTITIES = {"pcie": "pci", "through": "through"}
USB_IDENTITY = "usb"
LEVEL_ORIGINS = {"send", "in", "ioctl"}  # what brings the levels

# What an address of a space names, by its carrier: a value of its own, a byte of one long value, or
# nothing, as the space is one value (or has none on the wire).
VALUES, BYTES, ONE_VALUE, NO_PLACE = "values", "bytes", "one value", "no place"
Carried = namedtuple("Carried", "addressing limit bits reads writes")
PLACE_KEYS = {"offset", "stride", "field", "when", "addresses"}  # a param's, which say where it lies

# Param names that say a side, not a setting: they mean nothing without their block.
SIDES = {"left", "right"}
# Encodings of one kind of value; a setting's name stands for one kind in every profile.
VALUE_KINDS = {"bool": "choice", "enum": "choice", "text": "text"}

# The schema keywords the validator knows; a schema with another one is refused, so nothing is skipped unseen.
ANNOTATIONS = {"$schema", "$id", "title", "description"}
KEYWORDS = {"type", "properties", "required", "additionalProperties", "items", "enum", "const", "pattern", "minimum",
            "maximum", "minItems", "maxItems", "uniqueItems", "oneOf", "$ref", "$defs"} | ANNOTATIONS
TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
}


class Findings(list):
    def add(self, where, what):
        line = f"{where}: {what}"
        if line not in self:
            self.append(line)


# The schema ------------------------------------------------------------------------------------


def resolved(schema, root):
    """A schema with its $ref taken in; only annotations may stand beside one."""
    if "$ref" not in schema:
        return schema
    if schema.keys() - ANNOTATIONS - {"$ref"}:
        raise ValueError(f"keywords beside a $ref: {sorted(schema)}")
    name = schema["$ref"].removeprefix("#/$defs/")
    if name not in root["$defs"]:
        raise ValueError(f"unknown $ref: {schema['$ref']}")
    return {**resolved(root["$defs"][name], root), **{k: v for k, v in schema.items() if k != "$ref"}}


def branch_of(value, branches, root):
    """The branch of a oneOf whose const properties the value has: each has one that no other has."""
    for branch in branches:
        branch = resolved(branch, root)
        consts = {k: p["const"] for k, p in branch["properties"].items() if "const" in p}
        if consts and all(value.get(k) == const for k, const in consts.items()):
            return branch
    return None


def validate(value, schema, root, where, findings):
    """The part of JSON Schema 2020-12 that the profile's schema uses."""
    schema = resolved(schema, root)
    unknown = set(schema) - KEYWORDS
    if unknown:
        raise ValueError(f"schema keywords not implemented: {sorted(unknown)}")
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(TYPES[t](value) for t in types):
            findings.add(where, f"is no {' or '.join(types)}")
            return
    if "oneOf" in schema:
        branch = branch_of(value, schema["oneOf"], root) if isinstance(value, dict) else None
        if branch is None:
            findings.add(where, "is none of the kinds the schema knows")
        else:
            validate(value, branch, root, where, findings)
    if "const" in schema and value != schema["const"]:
        findings.add(where, f"must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        findings.add(where, f"{value!r} is none of {schema['enum']}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        findings.add(where, f"{value!r} does not match {schema['pattern']}")
    if TYPES["integer"](value):
        if value < schema.get("minimum", value):
            findings.add(where, f"{value} is below {schema['minimum']}")
        if value > schema.get("maximum", value):
            findings.add(where, f"{value} is above {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                findings.add(where, f"lacks {key!r}")
        properties, others = schema.get("properties", {}), schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in properties:
                validate(item, properties[key], root, f"{where}.{key}", findings)
            elif others is False:
                findings.add(where, f"unknown key {key!r}")
            elif isinstance(others, dict):
                validate(item, others, root, f"{where}.{key}", findings)
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            findings.add(where, f"has {len(value)} entries")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            findings.add(where, "has repeated entries")
        if "items" in schema:
            for index, item in enumerate(value):
                validate(item, schema["items"], root, f"{where}[{index}]", findings)


# The profile as a program reads it --------------------------------------------------------------


def number(text):
    return int(text, 16)


def expand(runs):
    """[[0, 6], [10, 2]] as channel numbers from 0."""
    return [channel for first, count in runs for channel in range(first, first + count)]


def carried(carrier):
    """What a space is like on a connection."""
    by = carrier["by"]
    if by == "register-words":
        return Carried(VALUES, 1 << REGISTER_BITS, REGISTER_VALUE_BITS, True, True)
    if by == "parameter-sysex":
        return Carried(VALUES, 1 << SYSEX_BITS, PARAMETER_BITS, True, True)
    if by == "loopback-sysex":
        return Carried(VALUES, 1 << SYSEX_BITS, 1, False, True)
    if by == "request":
        index_bits = carrier.get("low_bits_shift", REQUEST_BITS)
        return Carried(VALUES, 1 << index_bits, carrier.get("value_bits", REQUEST_BITS), False, True)
    if by == "masked-request":
        return Carried(ONE_VALUE, 1, REQUEST_BITS, False, True)
    if by in ("read-request", "reports"):
        return Carried(BYTES, carrier["bytes"], carrier["bytes"] * BYTE_BITS, True, False)
    if by in ("arc-words-v1", "arc-notes-v1"):
        return Carried(ONE_VALUE, 1, ARC_WORD_BITS, True, True)
    if by == "alsa-control":
        return Carried(VALUES, carrier.get("values", 1), CONTROL_BITS, True, True)
    if by == "alsa-crosspoints":
        return Carried(VALUES, MIXER_OUTPUTS * MIXER_SOURCES, GAIN_BITS, True, True)
    return Carried(NO_PLACE, 0, 0, False, True)  # eq-packets-v1


def channels(profile, name):
    return profile.get("channel_lists", {}).get(name, {}).get("channels", [])


def runs_of(speed, direction):
    """The channels of a stream at one speed: the lanes run side by side, together their runs are the frame's."""
    return [run for lane in speed["lanes"] for run in lane[direction]] if "lanes" in speed else speed[direction]


def with_labels(profile, param):
    """A param, or a moved one's changes, with its label set taken in."""
    if not isinstance(param.get("labels"), str):
        return param
    return {**param, "labels": profile.get("label_sets", {}).get(param["labels"], [])}


def params_of(profile, block):
    """A block's params with its param and label sets taken in and the block's access filled in."""
    for entry in block["params"]:
        for param in profile.get("param_sets", {}).get(entry["include"], []) if "include" in entry else [entry]:
            yield {"access": block.get("access", DEFAULT_ACCESS), **with_labels(profile, param)}


def setting_name(block, param):
    return f"{block.get('instances', block['name'])}/{param['name']}"


def settings(profile):
    """Every (name, block, param) of a profile."""
    for block in profile.get("blocks", []):
        for param in params_of(profile, block):
            yield setting_name(block, param), block, param


def covered(profile, block):
    """The channels a block is repeated for, in the order of their addresses: (list, channel), or one None."""
    if "instances" in block:
        name = block["instances"]
        runs = block.get("runs", [[0, len(channels(profile, name))]])
        return [(name, channel) for channel in expand(runs)]
    if "pairs" in block:
        return [(name, first) for name in block["pairs"] for first in range(0, len(channels(profile, name)), 2)]
    return [None]


def has_param(profile, channel, param):
    """Whether a channel is of a kind that has the param."""
    if channel is None or "kinds" not in param:
        return True
    name, index = channel
    listed = channels(profile, name)
    return index < len(listed) and listed[index].get("kind") in param["kinds"]


def on_transport(profile, transport):
    """(name, block, param) as they are on a transport, its moved settings taken in."""
    moved = {entry["param"]: entry for entry in transport.get("moved", [])}
    for name, block, param in settings(profile):
        if name in moved:
            changes = {k: v for k, v in with_labels(profile, moved[name]).items() if k != "param"}
            place = {"offset": "0x00"} if "space" in changes else {}
            param = {**param, **place, **changes}
        yield name, block, param


# One place of a param: its space and value (address, or 0 where a space is one value), the bits it takes
# there, and the bits its `when` asks for: {(value, bit): 0 or 1}.
Place = namedtuple("Place", "space address value bits when channel element")


def field_of(param, geometry):
    whole = BYTE_BITS if geometry.addressing == BYTES else geometry.bits
    return {"shift": 0, "width": whole, "signed": False, "per_instance": 0, **param.get("field", {})}


def places(profile, block, param, spaces, writing=False):
    """Where a param lies: a Place per channel, element and address; of a block by_speed as at the speed that has
    every channel, whose places hold those of the others."""
    own_space = "space" in param
    target = block.get("write", {}) if writing and not own_space else {}
    space = param.get("space", target.get("space", block.get("space", DEFAULT_SPACE)))
    if space not in spaces:
        return
    geometry = spaces[space]
    if geometry.addressing == NO_PLACE:
        return
    field = field_of(param, geometry)
    base = 0 if own_space else number(target.get("base", block.get("base", "0x00")))
    stride = 0 if own_space else number(block.get("stride", "0x01"))
    elements = param.get("count", len(channels(profile, param["elements"])) if "elements" in param else 1)

    def bits_at(address, shift, width):
        start = shift + (address * BYTE_BITS if geometry.addressing == BYTES else 0)
        return address if geometry.addressing == VALUES else 0, range(start, start + width)

    for position, channel in enumerate(covered(profile, block)):
        if not has_param(profile, channel, param):
            continue
        first = base + position * stride
        for element in range(elements):
            for part in range(param.get("addresses", 1)):
                address = (first + number(param.get("offset", "0x00")) + element * number(param.get("stride", "0x01"))
                           + part)
                value, bits = bits_at(address, field["shift"] + position * field["per_instance"], field["width"])
                when = {}
                for condition in block.get("when", []) + param.get("when", []):
                    there = first + number(condition["offset"]) if "offset" in condition else address
                    other, wanted = bits_at(there, condition.get("shift", 0), condition["width"])
                    when.update({(other, bit): condition["value"] >> n & 1 for n, bit in enumerate(wanted)})
                yield Place(space, address, value, bits, when, channel, element)


def spaces_of(transport):
    return {space: carried(carrier) for space, carrier in transport.get("spaces", {}).items()}


# The rules --------------------------------------------------------------------------------------


def check_evidence(profile, findings):
    """Every evidence in the profile, wherever it stands."""
    connections = {transport["id"] for transport in profile["transports"]}

    def walk(value, where, known):
        if isinstance(value, dict):
            evidence = value.get("evidence", {})
            if evidence.get("state") == "partly" and "note" not in evidence:
                findings.add(where, "partly, without a note that says what")
            if evidence.get("state") == "unverified" and "tried_on" in evidence:
                findings.add(where, "unverified, but tried_on names a connection")
            for name in evidence.get("tried_on", []):
                if name not in connections:
                    findings.add(where, f"tried_on: unknown transport {name!r}")
                elif name not in known:
                    findings.add(where, f"tried_on: {name!r} is not the transport it stands in")
            for key, item in value.items():
                walk(item, f"{where}.{key}", known)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                name = item.get("name", item.get("id", index)) if isinstance(item, dict) else index
                walk(item, f"{where}.{name}", {name} if where == "transports" else known)

    for key, value in profile.items():
        walk(value, key, connections)


def check_tried_on(profile, findings):
    """A tried_on names transports that have the thing: the setting carried and not moved (a moved one has its own
    evidence), the session used, and for cc_mix a class-compliant one."""
    transports = {transport["id"]: transport for transport in profile["transports"]}

    def tried(evidence):
        return [(name, transports[name]) for name in evidence.get("tried_on", [])]

    for name, block, param in settings(profile):
        where = f"blocks.{block['name']}.{param['name']}"
        space = param.get("space", block.get("space", DEFAULT_SPACE))
        for connection, transport in tried(param["evidence"]):
            if name in {entry["param"] for entry in transport.get("moved", [])}:
                findings.add(where, f"tried_on: {connection!r} has it moved, with an evidence of its own")
            elif space not in transport.get("spaces", {}) and block["name"] not in transport.get("through", {}).get("blocks", {}):
                findings.add(where, f"tried_on: {connection!r} does not carry its space {space!r}")
    for name, session in profile.get("sessions", {}).items():
        for part, evidence in evidence_in(session, name):
            for connection, transport in tried(evidence):
                if transport.get("session") != name:
                    findings.add(f"sessions.{name}", f"{part}: tried_on: {connection!r} does not use this session")
    for connection, transport in tried(profile.get("cc_mix", {}).get("evidence", {})):
        if transport["mode"] != "class-compliant":
            findings.add("cc_mix", f"tried_on: {connection!r} is not class compliant")


def check_runs(runs, length, where, findings):
    """Runs stay inside their list, in order and apart."""
    end = 0
    for first, count in runs:
        if count == 0:
            findings.add(where, f"the run [{first}, 0] is empty")
        if first < end:
            findings.add(where, f"the run [{first}, {count}] begins before the one ahead of it has ended")
        end = first + count
        if end > length:
            findings.add(where, f"the run [{first}, {count}] goes past the list's {length} channels")


def check_lists(profile, findings):
    """Channel lists, param sets and what names them."""
    lists = profile.get("channel_lists", {})

    def known(name, where):
        if name not in lists:
            findings.add(where, f"unknown channel list {name!r}")
        return name in lists

    for name, entry in lists.items():
        seen = [channel["name"] for channel in entry["channels"]]
        if len(set(seen)) != len(seen):
            findings.add(f"channel_lists.{name}", "repeated channel name")

    blocks = profile.get("blocks", [])
    names = [block["name"] for block in blocks]
    for name in {n for n in names if names.count(n) > 1}:
        findings.add(f"blocks.{name}", "repeated block name")
    included = {entry.get("include") for block in blocks for entry in block["params"]}
    for block in blocks:
        where = f"blocks.{block['name']}"
        if "instances" in block and "pairs" in block:
            findings.add(where, "has both instances and pairs")
        for name in block.get("pairs", []):
            if known(name, where) and len(lists[name]["channels"]) % 2:
                findings.add(where, f"pairs of {name!r}, which has an odd number of channels")
        if "instances" in block and known(block["instances"], where):
            check_runs(block.get("runs", []), len(lists[block["instances"]]["channels"]), where, findings)
        elif "runs" in block:
            findings.add(where, "runs without instances")
        for entry in block["params"]:
            if "include" in entry:
                if len(entry) > 1:
                    findings.add(where, "an include stands beside other keys")
                if entry["include"] not in profile.get("param_sets", {}):
                    findings.add(where, f"unknown param set {entry['include']!r}")
            elif not {"name", "encoding", "evidence"} <= entry.keys():
                findings.add(where, f"the param {entry.get('name', entry)} lacks a name, an encoding or evidence")
    for name, entries in profile.get("param_sets", {}).items():
        for entry in entries:
            if not {"name", "encoding", "evidence"} <= entry.keys():
                findings.add(f"param_sets.{name}", f"the param {entry.get('name', entry)} lacks a name, an encoding or evidence")
    for entry in profile.get("reserved", []):
        if "instances" in entry:
            known(entry["instances"], f"reserved {entry['first']}")
    params = [entry for part in (*blocks, *({"params": entries} for entries in profile.get("param_sets", {}).values())) for entry in part["params"]]
    params += [entry for transport in profile["transports"] for entry in transport.get("moved", [])]
    named = {param["labels"] for param in params if isinstance(param.get("labels"), str)}
    for name in sorted(named - profile.get("label_sets", {}).keys()):
        findings.add("label_sets", f"a param names the unknown label set {name!r}")
    sessions = {transport.get("session") for transport in profile["transports"]}
    for section, used in (("param_sets", included), ("label_sets", named), ("sessions", sessions)):
        for name in sorted(profile.get(section, {}).keys() - used):
            findings.add(f"{section}.{name}", "nothing names it")


def field_range(width, signed):
    return (-(1 << (width - 1)), (1 << (width - 1)) - 1) if signed else (0, (1 << width) - 1)


def check_param(profile, name, block, param, widths, findings):
    """What a param says about its own value; widths: the bits its value has on the transports, None where it
    has none, as in a space whose settings the host turns into something else."""
    where = f"blocks.{block['name']}.{param['name']}"
    encoding = param["encoding"]
    signed = param.get("field", {}).get("signed", False)
    if widths is None:
        low, high = -math.inf, math.inf
        for key in sorted(PLACE_KEYS & param.keys()):
            findings.add(where, f"{key}, but its space has no places")
    else:
        low, high = field_range(param.get("field", {}).get("width", min(widths, default=REQUEST_BITS)), signed)
    for condition in block.get("when", []) + param.get("when", []):
        if condition["value"] >> condition["width"]:
            findings.add(where, f"its when asks for {condition['value']}, which does not fit its {condition['width']} bits")
    if encoding == "enum" and "labels" not in param:
        findings.add(where, "an enum without labels")
    if encoding in RANGED and not {"min", "max"} <= param.keys():
        findings.add(where, f"a {encoding} without min and max")
    if param.get("min", 0) > param.get("max", param.get("min", 0)):
        findings.add(where, "min above max")
    if param.get("minus_infinity", -math.inf) > param.get("min", math.inf):
        findings.add(where, "minus_infinity above min")
    if param.get("unit") == "dB" and param.get("minus_infinity", -math.inf) > SILENCE_DB * param.get("scale", 1):
        findings.add(where, f"its silence is above {SILENCE_DB} dB: is its scale right?")
    if param.get("unit") == "dB" and max(abs(param.get(key, 0)) for key in ("min", "max")) > MOST_DB * param.get("scale", 1):
        findings.add(where, f"reaches beyond {MOST_DB} dB: is its scale right?")
    for key, owners in (("inverted", ("bool",)), ("unity", ("linear-gain",)), ("scale", ("number", "rme-pitch-v1", "tenths-v1", "sign-magnitude"))):
        if key in param and encoding not in owners:
            findings.add(where, f"{key} on a value encoded as {encoding}")
    if encoding == "linear-gain" and "unity" not in param:
        findings.add(where, "a linear gain without unity")
    values = [label["value"] for label in param.get("labels", [])]
    if len(set(values)) != len(values):
        findings.add(where, "repeated label value")
    for value in values:
        if not low <= value <= high:
            findings.add(where, f"the label's value {value} does not fit the field")
    if encoding == "number" and {"min", "max"} <= param.keys():
        if "mapping" in param:
            check_mapping(param, high, where, findings)
        else:
            for key in ("min", "max", "minus_infinity"):
                if key in param and not low <= param[key] <= high:
                    findings.add(where, f"{key} {param[key]} does not fit the field")
    if encoding in RANGED - {"number"} and {"min", "max"} <= param.keys():
        reach = max(-param["min"], param["max"]) * 2 if encoding == "sign-magnitude" else (param["max"] - param["min"]) // TENTHS << WHOLE_SHIFT
        if reach > high:
            findings.add(where, f"{param['min']}..{param['max']} does not fit the field")
    if "count" in param and param["count"] > len(channels(profile, param.get("elements", ""))):
        findings.add(where, "counts more elements than their list has")
    if "elements" in param and param["elements"] not in profile.get("channel_lists", {}):
        findings.add(where, f"unknown channel list {param['elements']!r}")
    present = {channel.get("kind") for listed in (block.get("instances"), *block.get("pairs", [])) for channel in channels(profile, listed)}
    for kind in sorted(set(param.get("kinds", [])) - present):
        findings.add(where, f"no channel of its list is of the kind {kind!r}")
    if "per_instance" in param.get("field", {}) and "instances" not in block:
        findings.add(where, "per_instance in a block without instances")
    others = [p for other, b, p in settings(profile) if b.get("instances") == block.get("instances") and other != name]
    if "floor" in param:
        flags = {p["name"] for p in others if p["encoding"] == "bool"}
        if param["floor"]["while"] not in flags:
            findings.add(where, f"its floor waits for {param['floor']['while']!r}, no bool of the same channels")
        if not param.get("min", 0) <= param["floor"]["min"] <= param.get("max", 0):
            findings.add(where, "its floor lies outside min and max")
    if "link" in param and not any("pair_flag" in p for p in others):
        findings.add(where, "linked, but no param of its channel list is a pair_flag")


def check_mapping(param, high, where, findings):
    """The pieces are field values in order and apart, and yield min, max and nothing outside them."""
    reached, end = [], -1
    for piece in param["mapping"]["pieces"]:
        if not end < piece["from"] <= piece["to"] <= high:
            findings.add(where, f"the piece from {piece['from']} to {piece['to']} is out of order or does not fit the field")
        end = piece["to"]
        reached += [piece["value"], piece["value"] + (piece["to"] - piece["from"]) * piece.get("step", 1)]
    if (min(reached), max(reached)) != (param["min"], param["max"]):
        findings.add(where, f"its mapping yields {min(reached)}..{max(reached)}, not {param['min']}..{param['max']}")


def check_settings(profile, findings):
    """Each setting: what it says of itself, and that its name stands once per channel."""
    owners = {}
    transports = [spaces_of(t) for t in profile["transports"]]
    for name, block, param in settings(profile):
        space = param.get("space", block.get("space", DEFAULT_SPACE))
        homes = [spaces[space] for spaces in transports if space in spaces]
        widths = [field_of({}, home)["width"] for home in homes if home.addressing != NO_PLACE]
        check_param(profile, name, block, param, None if homes and not widths else widths, findings)
        for channel in covered(profile, block):
            if not has_param(profile, channel, param):
                continue
            if (name, channel) in owners:
                owner = owners[name, channel]
                findings.add(f"blocks.{block['name']}.{param['name']}",
                             f"{name} stands twice in its block" if owner == block["name"] else f"{name} stands in {owner} too")
            owners[name, channel] = block["name"]


def check_spaces(profile, findings):
    """Every space something lies in is carried by a transport."""
    everywhere = {space for t in profile["transports"] for space in t.get("spaces", {})}

    def used(space, where):
        if space not in everywhere:
            findings.add(where, f"no transport carries its space {space!r}")

    for block in profile.get("blocks", []):
        where = f"blocks.{block['name']}"
        params = list(params_of(profile, block))
        if any("space" not in param for param in params):
            used(block.get("space", DEFAULT_SPACE), where)
        for param in params:
            if "space" in param:
                used(param["space"], f"{where}.{param['name']}")
        if "space" in block.get("write", {}):
            used(block["write"]["space"], where)
    for entry in profile.get("reserved", []):
        used(entry.get("space", DEFAULT_SPACE), f"reserved {entry['first']}")


def check_transport(profile, transport, findings):
    """One connection: what it needs, and that what lies in its spaces fits them."""
    where = f"transports.{transport['id']}"
    if {USB_IDENTITY, *IDENTITIES.values()} & transport.keys() != {IDENTITIES.get(transport["mode"], USB_IDENTITY)}:
        findings.add(where, "a mode through names a unit, pcie a PCI id, any other an USB id")
    by_driver = [carrier["by"] for carrier in transport.get("spaces", {}).values() if carrier["by"].startswith("alsa-")]
    if (by_driver or "ioctl" in transport.get("levels", {}) or transport.get("audio", {}).get("path") == "alsa") and "alsa" not in transport:
        findings.add(where, "is reached through a driver, but alsa does not name it")
    for space, carrier in transport.get("spaces", {}).items():
        here = f"{where}.spaces.{space}"
        if carrier["by"] == "register-words":
            bulk = BULK_KEYS & carrier.keys()
            if ("sub_id" in carrier) == bool(bulk) or bulk and bulk != BULK_KEYS:
                findings.add(here, "travels either in SysEx (sub_id) or on bulk endpoints (interface, out, in)")
        if ("sub_id" in carrier or carrier["by"] == "parameter-sysex") and "header" not in transport.get("midi", {}):
            findings.add(here, "travels in SysEx, but the transport's midi has no header")
        if ("value_bits" in carrier) != ("low_bits_shift" in carrier):
            findings.add(here, "value_bits and low_bits_shift go together")
        elif "value_bits" in carrier and carrier["value_bits"] - REQUEST_BITS + carrier["low_bits_shift"] > REQUEST_BITS:
            findings.add(here, "the value's low bits do not fit the index")
        for name in carrier.get("first_channel", {}):
            if name not in profile.get("channel_lists", {}):
                findings.add(here, f"unknown channel list {name!r}")

    wires = [(carrier["by"], carrier.get("name", carrier.get("request"))) for carrier in transport.get("spaces", {}).values()]
    for by, wire in {wire for wire in wires if wire[1] and wires.count(wire) > 1}:
        findings.add(where, f"two spaces on one {by}, {wire}")

    midi = transport.get("midi", {})
    if "broadcast_id" in midi and ("device_ids" not in midi or number(midi["broadcast_id"]["id"]) in expand([midi["device_ids"]])):
        findings.add(f"{where}.midi", "a broadcast id goes beside device_ids and is none of them")

    spaces = spaces_of(transport)
    home = {name: param.get("space", block.get("space", DEFAULT_SPACE)) for name, block, param in settings(profile)}
    for entry in transport.get("moved", []):
        here = f"{where}.moved.{entry['param']}"
        if entry["param"] not in home:
            findings.add(here, "is no setting of this profile")
            continue
        space = entry.get("space", home[entry["param"]])
        if space not in spaces:
            findings.add(here, f"the transport does not carry the space {space!r}")
    check_places(profile, transport, spaces, findings)
    check_session(profile, transport, spaces, findings)
    if "levels" in transport:
        check_levels(profile, transport["levels"], f"{where}.levels", findings)
    input_on = transport.get("din_midi", {}).get("input_on")
    if input_on and number(input_on["value"]) & ~number(input_on["index"]):
        findings.add(f"{where}.din_midi", "the request for its input sets bits outside its mask")
    if "audio" in transport:
        check_audio(profile, transport["audio"], f"{where}.audio", findings)


def check_places(profile, transport, spaces, findings):
    """Every param fits its space's values and addresses, and no two take the same bits: apart for what the
    unit reports and what a program writes."""
    claims = {"read": {}, "written": {}}
    taken = {}  # the addresses described; not a block's own place for writes, which reads as something else
    moved = {entry["param"] for entry in transport.get("moved", [])}
    for name, block, param in on_transport(profile, transport):
        where = f"{transport['id']}: blocks.{block['name']}.{param['name']}"
        space = param.get("space", block.get("space", DEFAULT_SPACE))
        if name in moved and space in spaces:
            check_param(profile, name, block, param, [field_of({}, spaces[space])["width"]], findings)
        directions = [("read", False)] if param["access"] in REPORTED else []
        directions += [("written", True)] if param["access"] != "read-only" else []
        for direction, writing in directions:
            for place in places(profile, block, param, spaces, writing):
                geometry = spaces[place.space]
                if not (geometry.reads if direction == "read" else geometry.writes):
                    findings.add(where, f"is {param['access']}, but {place.space} is never {direction}")
                check_fit(param, place, geometry, where, findings)
                if writing:
                    check_write(param, place, transport["spaces"][place.space], where, findings)
                if not (writing and "write" in block):
                    taken.setdefault((place.space, place.address), name)
                key = (place.space, place.value)
                for other_name, other in claims[direction].get(key, []):
                    if overlap(place, other):
                        findings.add(where, f"{direction} in {place.space} on the bits of {other_name}")
                claims[direction].setdefault(key, []).append((f"{block['name']}.{param['name']}", place))
    for first, count, space, note in reserved_ranges(profile):
        for address in range(first, first + count):
            if (space, address) in taken:
                findings.add(f"reserved 0x{first:04X}", f"holds a param at 0x{address:04X}, {taken[space, address]} ({note})")


def check_fit(param, place, geometry, where, findings):
    if place.bits.stop > geometry.bits:
        findings.add(where, f"its field ends at bit {place.bits.stop - 1} of a value of {geometry.bits} bits in {place.space}")
    if geometry.addressing != ONE_VALUE and place.address >= geometry.limit:
        findings.add(where, f"its address 0x{place.address:04X} is beyond {place.space}")
    for value, bit in place.when:
        if value == place.value and bit in place.bits:
            findings.add(where, "its when lies on its own field")
        if bit >= geometry.bits:
            findings.add(where, f"its when lies beyond {place.space}")


def check_write(param, place, carrier, where, findings):
    """What the carrier of a write asks of the param."""
    if carrier["by"] == "masked-request":
        wanted = sum(1 << bit for bit in place.bits)
        if not any(number(mask) & wanted == wanted for mask in carrier["masks"]):
            findings.add(where, f"no mask of {place.space} holds its field")
    if "set_flags" in param and carrier["by"] != "parameter-sysex":
        findings.add(where, f"set_flags in {place.space}, whose writes have none")


def overlap(one, other):
    if one.bits.stop <= other.bits.start or other.bits.stop <= one.bits.start:
        return False
    return not any(other.when.get(bit, value) != value for bit, value in one.when.items())


def reserved_ranges(profile):
    """(first, count, space, note), one that repeats per channel once for each."""
    for entry in profile.get("reserved", []):
        times = len(channels(profile, entry["instances"])) if "instances" in entry else 1
        for position in range(times):
            first = number(entry["first"]) + position * number(entry.get("stride", "0x01"))
            yield first, entry["count"], entry.get("space", DEFAULT_SPACE), entry["note"]


def check_session(profile, transport, spaces, findings):
    where = f"transports.{transport['id']}.session"
    if "session" not in transport:
        return
    session = profile.get("sessions", {}).get(transport["session"])
    if session is None:
        findings.add(where, f"unknown session {transport['session']!r}")
        return
    asked = [read["send"] for read in session.get("reads", [])]
    messages = [text for text in asked + session.get("open", []) + session.get("close", []) if isinstance(text, str)]
    if messages and "header" not in transport.get("midi", {}):
        findings.add(where, "sends messages, but the transport's midi has no header")
    writable = {block["name"] for _name, block, param in on_transport(profile, transport)
                if param["access"] not in ("read-only", "command") and param.get("space", block.get("space", DEFAULT_SPACE)) in spaces}
    for name in session.get("clear", []):
        if name not in writable:
            findings.add(where, f"clears {name!r}, no block that is written on this transport")
    needed = [send["space"] for send in asked if isinstance(send, dict)]
    needed += [DEFAULT_SPACE] if "keepalive" in session else []
    for space in needed:
        if space not in spaces:
            findings.add(where, f"writes to the space {space!r}, which the transport does not carry")


def check_levels(profile, levels, where, findings):
    """The words of every transfer lie inside it, apart from each other."""
    blocks = {block["id"]: block for block in profile.get("levels", {}).get("blocks", [])}
    if len(LEVEL_ORIGINS & levels.keys()) != 1 or ("in" in levels) != ("interface" in levels):
        findings.add(where, "either a message asks for them (send), an endpoint brings them (interface, in) or a driver's ioctl")
    named = [name for transfer in levels["transfers"] for name in transfer["blocks"]]
    for name in named:
        if name not in blocks:
            findings.add(where, f"unknown level block {name!r}")
        if named.count(name) > 1:
            findings.add(where, f"{name} comes twice")
    for name in blocks.keys() - set(named):
        findings.add(where, f"{name} comes in no transfer")
    for transfer in levels["transfers"]:
        if ("tag" in transfer) != ("tag_at" in levels):
            findings.add(where, "a tag needs its place (tag_at), and the place a tag")
        places_taken, first = [], 0
        for name in transfer["blocks"]:
            count = len(level_channels(profile, blocks[name])) if name in blocks else 0
            if count > levels.get("block_channels", count):
                findings.add(where, f"{name} has more channels than a block has places")
            places_taken += range(first, first + count)
            first += levels.get("block_channels", count)
        taken = [(levels["tag_at"], TAG_BYTES)] if "tag_at" in levels else []
        for key, size in (("rms", RMS_BYTES), ("peak", PEAK_BYTES)):
            taken += [(levels[key]["at"] + n * levels[key]["step"], size) for n in places_taken]
        taken.sort()
        for (at, size), (following, _size) in zip(taken, taken[1:] + [(levels["bytes"], 0)]):
            if at + size > following:
                findings.add(where, f"{', '.join(transfer['blocks'])}: the word at byte {at} runs into byte {following}")
                break


def level_channels(profile, block):
    if "runs" in block:
        return expand(block["runs"])
    return [channel for name in block["channels"] for channel in channels(profile, name)]


def check_level_blocks(profile, findings):
    for block in profile.get("levels", {}).get("blocks", []):
        where = f"levels.{block['id']}"
        for name in block["channels"]:
            if name not in profile.get("channel_lists", {}):
                findings.add(where, f"unknown channel list {name!r}")
        if "runs" in block:
            if len(block["channels"]) > 1:
                findings.add(where, "runs over several lists")
            check_runs(block["runs"], len(channels(profile, block["channels"][0])), where, findings)


def check_audio(profile, audio, where, findings):
    lists = profile.get("channel_lists", {})
    for direction in ("capture", "playback"):
        if audio[direction] not in lists:
            findings.add(where, f"unknown channel list {audio[direction]!r}")
    rates = [rate for speed in audio["speeds"] for rate in speed["rates"]]
    if len(set(rates)) != len(rates):
        findings.add(where, "a rate stands in two speeds")
    for speed in audio["speeds"]:
        here = f"{where}.{speed['rates'][0]}"
        for direction in ("capture", "playback"):
            size = len(channels(profile, audio[direction]))
            runs = runs_of(speed, direction)
            # a driver's stream may have an order of its own
            check_runs(sorted(runs) if audio["path"] == "alsa" else runs, size, f"{here}.{direction}", findings)
            widths = speed.get(f"{direction}_widths", speed.get("widths"))
            if widths and len(expand(runs)) > max(widths):
                findings.add(here, f"more {direction} channels than the widest stream has")
        if "lanes" in speed:
            slots = sum(len(expand(lane["playback"])) for lane in speed["lanes"])
            if audio["first_slot_bit"] + slots > START_MASK_BITS:
                findings.add(here, "its playback slots do not fit the start request")
            ends = [lane[end] for lane in speed["lanes"] for end in ("out", "in")]
            if len(set(ends)) != len(ends):
                findings.add(here, "two lanes share an endpoint")
    if "rate" in audio:
        given = {int(rate): number(bits) for rate, bits in audio["rate"]["bits"].items()}
        if given.keys() - set(rates):
            findings.add(where, "the rate request knows a rate no speed has")
        for rate in sorted(set(rates) - given.keys()):
            findings.add(where, f"the rate request has no bits for {rate}")
        if any(bits & ~number(audio["rate"]["mask"]) for bits in given.values()):
            findings.add(where, "the rate request sets bits outside its mask")
        for rate, bits in given.items():
            if given.get(2 * rate, bits) != bits:
                findings.add(where, f"{rate} and {2 * rate} Hz are one family, but their bits differ")


def check_mix(profile, findings):
    """The class-compliant mix names a param, its values and channels of the lists."""
    if "cc_mix" not in profile:
        return
    mix = profile["cc_mix"]
    values = {label["value"] for name, _b, param in settings(profile) if name == mix["param"] for label in param.get("labels", [])}
    known = {name: {channel["name"] for channel in channels(profile, name)} for name in ("playbacks", "outputs")}
    if not values:
        findings.add("cc_mix", f"{mix['param']} is no setting with labels")
    for route in mix["routes"]:
        where = f"cc_mix.{route['setting']}.{route['playback']}"
        if route["setting"] not in values:
            findings.add(where, "no label of its param has this value")
        if route["playback"] not in known["playbacks"] or not set(route["outputs"]) <= known["outputs"]:
            findings.add(where, "names a channel the lists lack")


def check_layout(path, profile, findings):
    if path.read_text(encoding="utf-8") != canonical(profile):
        findings.add(path.name, "is not in the one layout (rme_unit_profile.py format)")


def check_profile(profile, findings):
    before = len(findings)
    check_lists(profile, findings)
    check_evidence(profile, findings)
    if len(findings) > before:
        return  # what follows looks up what these found missing
    check_settings(profile, findings)
    check_spaces(profile, findings)
    check_tried_on(profile, findings)
    check_level_blocks(profile, findings)
    check_mix(profile, findings)
    for transport in profile["transports"]:
        check_transport(profile, transport, findings)


# Several profiles, and a dump --------------------------------------------------------------------


def through_pairs(profiles):
    """(profile, its block, the other profile, the block that stands for it), the other None where unknown."""
    by_id = {profile["unit"]["id"]: profile for profile in profiles}
    for profile in profiles:
        for transport in profile["transports"]:
            for mine, theirs in transport.get("through", {}).get("blocks", {}).items():
                yield profile, mine, by_id.get(transport["through"]["unit"]), theirs


def check_through(profiles, findings):
    """A block that another unit's block stands for has the same params there, for the same channels."""
    for profile, mine, other, theirs in through_pairs(profiles):
        where = f"{profile['unit']['id']}: through.{mine}"

        def names(owner, block_name):
            return {p["name"]: VALUE_KINDS.get(p["encoding"], "quantity") for b in owner.get("blocks", []) if b["name"] == block_name
                    for p in params_of(owner, b)}

        def names_of_channels(owner, block_name):
            # a slice, as the runs of a neighbour's block are not checked here
            return [[entry["name"] for entry in channels(owner, place[0])[place[1]:place[1] + 1]]
                    for b in owner.get("blocks", []) if b["name"] == block_name for place in covered(owner, b) if place]

        if not names(profile, mine):
            findings.add(where, "is no block of this profile")
        elif other is None:
            findings.add(where, "the profile of the unit it goes through is not there")
        elif names(profile, mine) != names(other, theirs):
            findings.add(where, f"{theirs} of {other['unit']['id']} has not the same params")
        elif names_of_channels(profile, mine) != names_of_channels(other, theirs):
            findings.add(where, f"{theirs} of {other['unit']['id']} is not for the same channels, by name and order")


def check_names(profiles, findings):
    """A setting's name means the same in every profile: one kind of value in one unit, and a param that two
    profiles have is not filed under different names in them."""
    stand_ins = {(p["unit"]["id"], mine) for p, mine, _other, _theirs in through_pairs(profiles)}
    stand_ins |= {(o["unit"]["id"], theirs) for _p, _mine, o, theirs in through_pairs(profiles) if o}
    tables = []
    for profile in profiles:
        table, hazards = {}, defaultdict(set)
        for name, block, param in settings(profile):
            if param["name"] not in SIDES and (profile["unit"]["id"], block["name"]) not in stand_ins:
                if param["access"] != "read-only":
                    hazards[name].add(param.get("hazard", "none"))
                table[name] = (VALUE_KINDS.get(param["encoding"], "quantity"), param.get("unit"), " and ".join(sorted(hazards[name])))
        tables.append((profile["unit"]["id"], table))
    counts = Counter(name for profile in profiles for name in profile.get("channel_lists", {}))
    shared = {name for name, count in counts.items() if count > 1}
    for (one_id, one), (other_id, other) in combinations(tables, 2):
        where = f"{one_id}, {other_id}"
        for name in one.keys() & other.keys():
            (kind, unit, hazard), (other_kind, other_unit, other_hazard) = one[name], other[name]
            if kind != other_kind or None not in (unit, other_unit) and unit != other_unit:
                findings.add(where, f"{name} is a {kind} in {unit} here and a {other_kind} in {other_unit} there")
            if hazard and other_hazard and hazard != other_hazard:
                findings.add(where, f"{name} has the hazard {hazard} here and {other_hazard} there")
        for name in {n.split("/")[1] for n in one} & {n.split("/")[1] for n in other}:
            mine, theirs = ({n for n in table if n.split("/")[1] == name} for table in (one, other))
            if not mine & theirs and not {n.split("/")[0] for n in mine | theirs} <= shared:
                findings.add(where, f"{', '.join(sorted(mine))} here is {', '.join(sorted(theirs))} there: one name, or two that differ")


def field_value(param, geometry, place, raw):
    field = field_of(param, geometry)
    value = raw >> place.bits.start & (1 << field["width"]) - 1
    return value - (1 << field["width"]) if field["signed"] and value >> field["width"] - 1 else value


def in_range(param, value, width):
    """What is wrong with the value of a field so wide, or None."""
    if value in {label["value"] for label in param.get("labels", [])}:
        return None
    if param["encoding"] == "enum":
        return f"{value} has no label"
    if param["encoding"] == "bool":
        return None if value in (0, 1) else f"{value} is no bool"
    if param["encoding"] not in RANGED:
        return None
    if param["encoding"] == "tenths-v1":
        whole, tenths = value >> WHOLE_SHIFT, value & (1 << WHOLE_SHIFT) - 1
        if tenths >= TENTHS:
            return f"{tenths} is no tenth"
        value = param["min"] + whole * TENTHS + tenths
    if param["encoding"] == "sign-magnitude":
        sign = 1 << width - 1
        value = -(value & ~sign) if value & sign else value
    if "mapping" in param:
        pieces = param["mapping"]["pieces"]
        return None if any(p["from"] <= value <= p["to"] for p in pieces) else f"{value} is in no piece of its mapping"
    return None if param["min"] <= value <= param["max"] else f"{value} is outside {param['min']}..{param['max']}"


def check_dump(profile, dump, findings):
    """Every address of a dump is a param that the unit reports, in range, or reserved."""
    dumped = [(space, carrier) for t in profile["transports"] for space, carrier in t.get("spaces", {}).items() if carrier["by"] in DUMPED]
    if not dumped:
        findings.add(dump.name, "the unit has no space that can be read whole")
        return
    space, geometry = dumped[0][0], carried(dumped[0][1])
    reported = {}
    for name, block, param in settings(profile):
        if param["access"] in REPORTED:
            for place in places(profile, block, param, {space: geometry}):
                reported.setdefault(place.address, []).append((name, param, place))
    reserved = {first + n for first, count, where, _note in reserved_ranges(profile) if where == space for n in range(count)}
    read = 0
    for line in dump.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        register, raw = (int(word, 16) for word in line.split())
        read += 1
        where = f"{dump.name} {register:04X}={raw:04X}"
        held = [(name, param, place) for name, param, place in reported.get(register, [])
                if all(raw >> bit & 1 == value for (_address, bit), value in place.when.items())]
        if not held and register not in reserved:
            findings.add(where, "neither a param the unit reports nor reserved")
        for name, param, place in held:
            wrong = in_range(param, field_value(param, geometry, place, raw), len(place.bits))
            if wrong:
                findings.add(where, f"{name}: {wrong}")
    if not read:
        findings.add(dump.name, "holds no address")


# What is tested ---------------------------------------------------------------------------------


STATES = ("verified", "partly", "unverified")
# The sections of a profile that are one part each, by their names in the table; the others are a part per entry.
WHOLE_SECTIONS = {"channel_lists": "channel lists", "levels": "meters", "cc_mix": "mix without a program"}
MODE_WORDS = {"class-compliant": "class compliant", "usb-mode": "USB mode", "pcie": "PCIe", "through": "directly on an interface"}
SECTION_WORDS = {"transports": "connection ", "sessions": "session ", "param_sets": "set ", "blocks": ""}


def entry_name(entry, siblings):
    """A param by its name, with its kinds where another one beside it has the same."""
    name = entry.get("name", entry.get("param", entry.get("id")))
    twice = sum(name == other.get("name") for other in siblings) > 1
    return f"{name} ({', '.join(entry['kinds'])})" if twice and "kinds" in entry else name


def evidence_in(value, name):
    """(name, evidence) of every evidence in a part of a profile."""
    if "evidence" in value:
        yield name, value["evidence"]
    for key, item in value.items():
        if isinstance(item, dict) and key != "evidence":
            yield from evidence_in(item, key.replace("_", "-"))
        elif isinstance(item, list):
            entries = [entry for entry in item if isinstance(entry, dict)]
            for entry in entries:
                yield from evidence_in(entry, entry_name(entry, entries))


def tested_parts(profile):
    """(part, [(name, evidence)]) in the order of the file."""
    for section, value in profile.items():
        if section in WHOLE_SECTIONS:
            yield WHOLE_SECTIONS[section], list(evidence_in(value, section.replace("_", "-")))
        elif section in SECTION_WORDS:
            named = value.items() if isinstance(value, dict) else ((entry.get("name", entry.get("id")), entry) for entry in value)
            for name, entry in named:
                entry = {"params": entry} if isinstance(entry, list) else entry
                yield f"{SECTION_WORDS[section]}`{name}`", list(evidence_in(entry, "connection"))


def table(head, rows):
    lines = [head, ["---"] * len(head), *rows]
    return "".join(f"| {' | '.join(line)} |\n" for line in lines)


def share_of(count, whole):
    return "all" if count == whole else f"{count} of {whole}" if count else "none"


def tried_on(profile, entries):
    """The connections a part's entries name, each with its share where not every entry names it."""
    named = [name for _name, evidence in entries for name in evidence.get("tried_on", [])]
    return ", ".join(name if named.count(name) == len(entries) else f"{name} {share_of(named.count(name), len(entries))}"
                     for name in (transport["id"] for transport in profile["transports"]) if name in named)


def tested_page(profiles):
    """docs/tested.md."""
    text = ("# What is tested\n\nWritten by `tools/rme_unit_profile.py tested` from the evidence entries of the profiles; do not edit it by hand. "
            "Verified: confirmed on a real, physical unit. Partly: the entry's note in the profile says how far. Not tried: from a document alone. "
            "Tried on: the connections, where the profile states them; an entry that only one connection has is not counted, "
            "and a setting that a connection keeps elsewhere stands in that connection's own line.\n")
    for profile in profiles:
        unit = profile["unit"]
        head, rows = ["Part", "Verified", "Partly", "Not tried"], []
        parts = [(part, entries) for part, entries in tested_parts(profile) if entries]
        for part, entries in parts:
            verified, *others = ([name for name, evidence in entries if evidence["state"] == wanted] for wanted in STATES)
            rows.append([part, share_of(len(verified), len(entries)), *(", ".join(names) for names in others)])
        tried = [tried_on(profile, entries) for _part, entries in parts]
        if any(tried):
            head, rows = [*head, "Tried on"], [[*row, names] for row, names in zip(rows, tried)]
        text += (f"\n## {unit['name']}\n\n[Notes]({unit['id']}.md), [profile](../profiles/{unit['id']}.json). "
                 f"Firmware: {'; '.join(profile['firmware'])}.\n\n" + table(head, rows))
    return text


def tested_summary(profiles):
    """The README's table: a line per unit."""
    rows = []
    for profile in profiles:
        unit = profile["unit"]
        modes = dict.fromkeys(MODE_WORDS[transport["mode"]] for transport in profile["transports"])
        states = [evidence["state"] for _part, entries in tested_parts(profile) for _name, evidence in entries]
        rows.append([f"[{unit['name']}](docs/{unit['id']}.md)", ", ".join(modes), *(str(states.count(state)) for state in STATES)])
    return table(["Unit", "Connections", "Verified", "Partly", "Not tried"], rows)


def with_summary(readme, profiles):
    """The README's text with its table written anew."""
    before, rest = readme.split(TABLE_BEGIN)
    return before + TABLE_BEGIN + tested_summary(profiles) + TABLE_END + rest.split(TABLE_END)[1]


# Files ------------------------------------------------------------------------------------------


def canonical(value):
    """JSON in the one layout."""
    def write(item, indent, before=0):
        inline = json.dumps(item, ensure_ascii=False)
        if indent + before + len(inline) <= LINE_WIDTH or not isinstance(item, (dict, list)) or not item:
            return inline
        pad = " " * (indent + INDENT)
        if isinstance(item, dict):
            lines = [f"{pad}{json.dumps(k, ensure_ascii=False)}: {write(v, indent + INDENT, len(k) + len(KEY_PUNCTUATION))}" for k, v in item.items()]
            return "{\n" + ",\n".join(lines) + "\n" + " " * indent + "}"
        lines = [pad + write(v, indent + INDENT) for v in item]
        return "[\n" + ",\n".join(lines) + "\n" + " " * indent + "]"
    return write(value, 0) + "\n"


def without_repeats(pairs):
    """An object of a file; json.loads by itself keeps the last of two equal keys and says nothing."""
    keys = [key for key, _value in pairs]
    for key in keys:
        if keys.count(key) > 1:
            raise ValueError(f"the key {key!r} stands twice in one object")
    return dict(pairs)


def load(path, findings):
    """A file's profile, or None where the schema refuses it."""
    try:
        profile = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=without_repeats)
    except (OSError, ValueError) as error:
        findings.add(path.name, str(error))
        return None
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    before = len(findings)
    validate(profile, schema, schema, path.name, findings)
    if len(findings) == before and profile["unit"]["id"] != path.stem:
        findings.add(path.name, f"holds the unit {profile['unit']['id']!r}")
    return profile if len(findings) == before else None


def with_neighbours(profiles, paths):
    """The profiles and those beside them that they go through."""
    wanted = {t["through"]["unit"] for p in profiles for t in p["transports"] if "through" in t}
    wanted -= {p["unit"]["id"] for p in profiles}
    beside = [folder / f"{unit}.json" for unit in sorted(wanted) for folder in {path.parent for path in paths}]
    found = [load(path, Findings()) for path in beside if path.exists()]
    return profiles + [profile for profile in found if profile]


def write_tested():
    findings = Findings()
    profiles = [load(path, findings) for path in sorted((ROOT / "profiles").glob("*.json"))]
    print(*findings, sep="\n", end="\n" if findings else "")
    if findings:
        return 1
    TESTED_PAGE.write_text(tested_page(profiles), encoding="utf-8")
    README.write_text(with_summary(README.read_text(encoding="utf-8"), profiles), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    check.add_argument("files", nargs="+", type=Path)
    check.add_argument("--dump", type=Path, help="a dump of the one unit given: lines of address and value, hex")
    layout = commands.add_parser("format")
    layout.add_argument("files", nargs="+", type=Path)
    commands.add_parser("tested")
    args = parser.parse_args()
    if args.command == "tested":
        return write_tested()
    if args.command == "check" and args.dump and len(args.files) != 1:
        parser.error("--dump checks one profile")

    findings = Findings()
    profiles = []
    for path in args.files:
        profile = load(path, findings)
        if profile is None:
            continue
        profiles.append(profile)
        if args.command == "format":
            path.write_text(canonical(profile), encoding="utf-8")
            continue
        found = Findings()
        check_profile(profile, found)
        check_layout(path, profile, found)
        if args.dump and not found:
            check_dump(profile, args.dump, found)
        findings.extend(f"{path.name}: {finding}" for finding in found)
    if args.command == "check" and not findings:
        check_through(with_neighbours(profiles, args.files), findings)
        check_names(profiles, findings)
    print(*findings, sep="\n", end="\n" if findings else "")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
