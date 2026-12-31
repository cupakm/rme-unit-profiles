# rme-unit-profiles

One JSON file per RME audio unit with what a program needs to control it: how to find the unit, the address, range and encoding of every setting, the meters and the audio stream. For writers of mixers, remotes and drivers. The format is a sketch: keys can still change.

## Units

<!-- written by tools/rme_unit_profile.py tested -->
| Unit | Connections | Verified | Partly | Not tried |
| --- | --- | --- | --- | --- |
| [ARC USB](docs/arc-usb.md) | class compliant, directly on an interface | 8 | 1 | 0 |
| [Babyface (first generation)](docs/babyface.md) | class compliant, USB mode | 26 | 26 | 0 |
| [Fireface UCX II](docs/fireface-ucx-ii.md) | class compliant, USB mode | 176 | 29 | 0 |
| [OctaMic XTC](docs/octamic-xtc.md) | class compliant | 22 | 42 | 10 |
| [HDSPe RayDAT](docs/raydat.md) | PCIe | 4 | 20 | 0 |
<!-- end -->

The numbers count a profile's entries: settings, connections, lists of channels.

- **Verified**: confirmed on a real, physical unit.
- **Partly**: the entry's note says how far.
- **Not tried**: from a document alone.

The connections differ in how a program controls the unit: class compliant by MIDI messages (the first-generation Babyface not at all, by its manual), in USB mode by RME's own protocol over USB, PCIe through the controls of the card's driver. The unit pages linked in the table say what a program must know beside the data: order, timing, traps. [docs/tested.md](docs/tested.md) has the states by setting.

## What is where

- `profiles/`: the units, one JSON file each
- `docs/`: what to know about each unit beside its file, how a file is laid out (`codecs.md`), and what was tested (`tested.md`)
- `schema/`: every key and what it means
- `tools/rme_probe.py`: for owners of a unit, writes a report of what Linux knows about it
- `tools/rme_unit_profile.py`: for writers of profiles, checks and formats the files
- `tests/`: tests of the files and the tools

## Example

Set the volume of output ADAT 7 of a Fireface UCX II to -10 dB. The lines that matter in [its profile](profiles/fireface-ucx-ii.json), without their evidence:

```json
{
  "name": "outputs",
  "base": "0x0500",
  "stride": "0x0040",
  "instances": "outputs",
  "params": [
    {
      "name": "volume",
      "field": {"shift": 0, "width": 16, "signed": true},
      "encoding": "number",
      "scale": 10,
      "min": -650,
      "max": 60,
      "minus_infinity": -650,
      "unit": "dB",
      "link": "stereo-pair",
      "hazard": "level"
    }
  ]
}
```

1. **Address.** ADAT 7 is number 18 in the list `outputs`, counted from 0. Its register is `0x0500` + 18 x `0x0040` = `0x0980`; `volume` has no `offset`, so it lies there.
2. **Value.** `scale` 10 means tenths of a dB: -100. The `field` is signed and takes all 16 bits: `0xFF9C`.
3. **Space and carrier.** The block names no space, so it lies in `registers`. Both connections carry that space by `register-words`, described in [docs/codecs.md](docs/codecs.md): register and value in one word of 32 bits, with a parity bit. The word is `0x0980FF9C`.
4. **Message.** In USB mode the word goes out on bulk endpoint `0x0C`, little-endian: `9C FF 80 09`. In class-compliant mode it goes as SysEx to the card's second MIDI port: `F0 00 20 0D 10 00 1C 7F 03 4C 00 F7`.

`link` says that ADAT 8 follows while the two are a stereo pair, `hazard` that a wrong value can be loud.

What the keys mean stands in the [schema](schema/rme-unit-profile-2.schema.json), how a file is laid out in [docs/codecs.md](docs/codecs.md).

## Checking a file

Python 3.9 or newer is enough:

```sh
python3 tools/rme_unit_profile.py check profiles/*.json
python3 -m unittest discover -s tests
```

`format FILE` writes the layout that `check` asks for, `tested` the tables after a change of a state, and `check FILE --dump DUMP` compares a read of a unit's whole state (lines of address and value, hex) with its file.

## Contributing

To report a mistake, open an issue with:

- the unit, its firmware and mode
- what you sent and what came back

To add a unit:

1. Connect it and run `python3 tools/rme_probe.py`. It only reads.
2. Look through the report it writes, then attach it to a new issue.
3. We agree there what to measure next.

Two rules:

- Never send your unit messages you only guess at. A wrong one could damage its firmware.
- Send nothing taken from RME's software or firmware, only what you see your unit send and receive, or what RME's manuals say.

## Thanks

To [oscmix](https://github.com/michaelforney/oscmix) by Michael Forney and its contributors, whose description of the Fireface UCX II many entries of that profile build on.

To [snd-hdspe](https://github.com/Schroedingers-Cat/snd-hdspe) by Philippe Bekaert and its contributors, the Linux driver whose controls the RayDAT's profile names.

To [Openface Mixer](https://github.com/thomas-nelson23/Openface-Mixer), whose way of reading the Digiface USB's level meters the probe builds on.

## Licence

[MIT](LICENSE). A contribution is under the same licence.

rme-unit-profiles is not a product of RME and is neither checked nor endorsed by RME. RME, Fireface, Babyface, Digiface, MADIface, HDSP, HDSPe, OctaMic, Micstasy, 12Mic, ADI-2, TotalMix, DigiCheck, DURec, SteadyClock and other RME product names are trademarks or registered trademarks of RME Intelligent Audio Solutions.
