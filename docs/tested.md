# What is tested

Written by `tools/rme_unit_profile.py tested` from the evidence entries of the profiles; do not edit it by hand. Verified: confirmed on a real, physical unit. Partly: the entry's note in the profile says how far. Not tried: from a document alone. Tried on: the connections, where the profile states them; an entry that only one connection has is not counted, and a setting that a connection keeps elsewhere stands in that connection's own line.

## ARC USB

[Notes](arc-usb.md), [profile](../profiles/arc-usb.json). Firmware: bcdDevice 0.01.

| Part | Verified | Partly | Not tried | Tried on |
| --- | --- | --- | --- | --- |
| connection `words` | all |  |  |  |
| connection `notes` | all |  |  |  |
| connection `ucx2-direct` | all |  |  |  |
| channel lists | all |  |  | words, notes, ucx2-direct |
| `keys` | all |  |  | words, notes, ucx2-direct |
| `footswitch` | all |  |  | words, notes, ucx2-direct |
| `wheel` | none | steps |  | words, notes, ucx2-direct |
| `lights` | all |  |  | words, notes, ucx2-direct |
| `blinking` | all |  |  |  |

## Babyface (first generation)

[Notes](babyface.md), [profile](../profiles/babyface.json). Firmware: USB firmware 226.

| Part | Verified | Partly | Not tried |
| --- | --- | --- | --- |
| connection `cc` | none | connection, audio |  |
| connection `usb` | all |  |  |
| session `held` | all |  |  |
| channel lists | all |  |  |
| meters | all |  |  |
| set `eq-and-low-cut` | 2 of 15 | low-cut, low-cut-frequency, low-cut-slope, eq-band1-type, eq-band1-gain, eq-band1-frequency, eq-band1-q, eq-band2-frequency, eq-band2-q, eq-band3-type, eq-band3-gain, eq-band3-frequency, eq-band3-q |  |
| `mixer-gains` | all |  |  |
| `volumes` | all |  |  |
| `analog-levels` | all |  |  |
| `preamp-gains` | all |  |  |
| `preamp-switches` | all |  |  |
| `loopback` | all |  |  |
| `clock` | 1 of 7 | pitch, sample-rate, clock-in-use, optical-in-lock, optical-in-sync, optical-in-rate |  |
| `hardware` | all |  |  |
| `recording` | none | eq-and-low-cut |  |
| `panel-state` | all |  |  |
| `front-panel` | all |  |  |
| `knob-out` | none | knob-level |  |
| `knob-phones` | none | knob-level |  |
| `knob-gains` | none | knob-gain |  |
| `knob` | none | right-input |  |

## Fireface UCX II

[Notes](fireface-ucx-ii.md), [profile](../profiles/fireface-ucx-ii.json). Firmware: SW 34, USB 3.01; SW 36.

| Part | Verified | Partly | Not tried | Tried on |
| --- | --- | --- | --- | --- |
| connection `cc` | all |  |  |  |
| connection `usb` | 7 of 10 | clock/clock-source, clock/word-clock-single-speed, clock/word-clock-termination |  |  |
| session `main` | all |  |  | cc, usb |
| channel lists | all |  |  | cc, usb |
| meters | all |  |  | cc, usb |
| set `channel-processing` | all |  |  | cc, usb |
| `inputs` | 15 of 16 | gain (line) |  | cc, usb 12 of 16 |
| `outputs` | 7 of 12 | mute, stereo, record, play-channel, ref-level (phones) |  | cc 11 of 12, usb 11 of 12 |
| `loopback` | all |  |  | cc, usb |
| `mixer-volume-pan` | all |  |  | cc, usb |
| `fx` | all |  |  | cc, usb |
| `control-room` | all |  |  | cc, usb 4 of 6 |
| `recording` | all |  |  |  |
| `clock` | 1 of 6 | clock-source, sample-rate, word-clock-single-speed, word-clock-termination, pitch |  | cc 5 of 6 |
| `hardware` | 5 of 9 | spdif-format, standalone-midi, standalone-arc, dsp-load |  | cc, usb 6 of 9 |
| `durec` | 13 of 19 | state, jumping, flag-5, usb-errors, next-file, file-sample-rate |  | cc, usb |
| `durec-control` | 5 of 6 | seek |  | cc, usb |
| `arc-keys` | all |  |  | cc, usb |
| `arc-footswitch` | all |  |  | cc |
| `arc-wheel` | none | steps |  | cc, usb |
| `unit-keys` | all |  |  | cc |
| `cue` | all |  |  | cc, usb |
| `arc-leds` | all |  |  | cc, usb |
| `setups` | all |  |  | cc |
| `dynamics-levels` | none | left, right |  | cc, usb |
| `autolevel-gains` | all |  |  | cc, usb |
| `unit-clock` | all |  |  | cc, usb |
| `input-names` | all |  |  | cc |
| `output-names` | all |  |  | cc |
| `room-eq` | 31 of 32 | band8-type |  | cc, usb |
| `mixer-gains` | all |  |  | cc, usb |
| `playback-fx-sends` | all |  |  | cc, usb |
| mix without a program | all |  |  | cc |

## OctaMic XTC

[Notes](octamic-xtc.md), [profile](../profiles/octamic-xtc.json). Firmware: SW 26/47.

| Part | Verified | Partly | Not tried |
| --- | --- | --- | --- |
| connection `cc` | 1 of 3 | broadcast-id, audio |  |
| session `remote` | all |  |  |
| channel lists | all |  |  |
| `inputs` | 3 of 8 | gain, phase, pad, hi-z, gain-group |  |
| `outputs` | none | volume, balance, source, mute, phase, ref-level |  |
| `routing` | none | adat-out, adat2-out, aes-out, madi-1-8, madi-9-16, madi-17-24, madi-25-32, madi-33-40, madi-41-48, madi-49-56, madi-57-64, rec-9-16, rec-17-24 |  |
| `clock` | 1 of 4 | clock-source, word-clock-termination, sample-rate |  |
| `madi` | none | delay-compensation, format, frame, delay-id |  |
| `midi-sources` | none | usb1-out, usb2-out, din-out, madi-out |  |
| `gain-groups` | all |  |  |
| `input-state` | 3 of 14 | word-clock-sync | aes-1-lock, aes-2-lock, aes-3-lock, aes-4-lock, madi-lock, aes-1-sync, aes-2-sync, aes-3-sync, aes-4-sync, madi-sync |
| `setups` | all |  |  |
| `group-gain-adjust` | all |  |  |
| `mic-levels` | none | left, right |  |
| `phones-levels` | none | level-left, level-right |  |

## HDSPe RayDAT

[Notes](raydat.md), [profile](../profiles/raydat.json). Firmware: firmware build 18.

| Part | Verified | Partly | Not tried |
| --- | --- | --- | --- |
| connection `snd-hdspe` | 1 of 2 | audio |  |
| channel lists | none | inputs, outputs, playbacks, clock-sources |  |
| meters | none | levels |  |
| `mixer-gains` | none | input-gain, playback-gain |  |
| `clock` | 1 of 5 | clock-mode, preferred-reference, current-reference, word-clock-single-speed |  |
| `sync-states` | none | sync-state |  |
| `sync-rates` | none | sync-rate |  |
| `hardware` | 1 of 8 | tco-present, optical-out, spdif-in, spdif-format, adat1-internal, adat2-internal, clear-track-marker |  |
