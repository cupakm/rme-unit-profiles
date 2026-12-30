# Fireface UCX II

Beside the [profile](../profiles/fireface-ucx-ii.json); the bits of the messages are in [codecs.md](codecs.md).

## Two modes

- The unit runs class compliant or in USB mode. The front panel switches, only with the USB cable out, and the unit starts again with another USB id. Both product strings hold the serial number, which tells that they are one unit.
- Registers, the read of the whole state and the keepalive are the same in both. Class compliant: the words travel in SysEx on the card's second MIDI port, which only one program can open. USB mode: on two bulk endpoints of interface 1, which a program claims while the audio driver holds interface 5.
- In USB mode the clock block, the optical output and the SPDIF format are vendor requests (`moved` in the profile). Their registers still answer, with the values of class-compliant mode, and a write to them changes nothing. Nothing reports what a request set, so the program holds it.
- The word of request `0x10` is shared with the audio driver (rate, position reports, MIDI input). The unit takes only the bits under the mask: use the profile's narrow masks.
- With the value `0x8000` in the first `prepare` request the unit reports its position while streaming; with 0 it does not.

## Starting a session

1. Drop what comes before the first `F0` (class compliant): the unit can still hold the end of an older message.
2. Send the keepalive, with a new counter value each time.
3. Ask for the whole state (`reads`, `all`). It comes only as fast as the keepalive counts: each new value releases about 100 words. It takes 0.9 s with a keepalive every 34 ms, 0.5 s with one every 10 ms, no less with a faster one. The same value again releases nothing. Without the keepalive the state stops after about 120 registers.
4. If nothing new has come for some seconds before the end marker, ask again: a lost end marker is not sent twice.
5. Write what the state does not hold. The mixer's gains, the playbacks' FX sends, the output loopback and the channel names are `write-only`: write the whole mix, and every output's loopback. Class compliant, the unit sends playbacks to outputs by itself (`cc_mix`) until the gains of that output are written; in USB mode none reaches an output before its gains are written.

## Online and offline

While the keepalive comes, the unit is online: its front panel no longer changes the mix, the program owns it. When the keepalive stops, class compliant it stays so for at least 11 s, then mixes by itself; in USB mode a volume written 100 s later still became no gain.

- The outputs' volume, balance and mute act in both states.
- Online only the gains count for the mix (`mixer-gains`, `playback-fx-sends`). The volumes and pans per input and output (`mixer-volume-pan`), M/S and the phase switches are stored and change nothing that is heard. A program computes one gain per input or playback and output from fader, pan, width, M/S and phase; a negative gain inverts the phase. For M/S the right input goes into the right output inverted. An input's mute stops only its FX send.
- Offline the unit computes the gains from volumes, pans, M/S, phase and mutes, for an output pair as soon as something of it is changed at the front panel, or about 3 s after a write, and replaces the program's.
- So write both: the gains for what is heard now, volume and pan so that the unit plays the same mix alone.
- A volume written for the left input of a pair sets the right one's to -88.0 dB: write the left one first.
- A stereo output pair has one submix: a volume or pan written for one output is copied to the other.

## Writes

- No write is acknowledged. A write to a register linked to its partner brings a notice for the partner, not for the register written; a write to a stereo flag brings one for the flag. Every other write, one of the value the register has, and one out of range bring nothing. Exceptions: in USB mode a register that has moved to a request answers a write with its old value, and offline an output's phase is reported for both channels of its pair.
- A value out of range is dropped. Only a new read of the state shows it.
- A linked setting is written to both channels only while the stereo flag is on. Switch M/S off before the stereo flag, or it stays on at the partner.
- In both modes the unit loses a word now and then at any pace, about one in 5000 frames, nearly always the first of its frame: the profile has the pace and the remedy. To be sure, compare a new read with what was written.
- Class compliant the unit queues 256 words, empties them at 13 a millisecond and loses what comes past them without a notice.
- In USB mode the endpoint takes 128 words at once and empties at 12 a millisecond. A write past that does not end, and nothing more is taken until it is cancelled; 60 ms after that writes work again. The words taken before still act, and those of the cancelled write can. Transfers of 32 bytes, one a millisecond, stay clear of it.

## What comes by itself

- Changes at the front panel, only while the keepalive runs: a notice per step of a knob, for both registers of a linked pair. A setup loaded at the front panel brings a notice for each register that differs.
- What was turned during a pause of the keepalive comes as one value after it.
- Status words never stop (DSP status, ARC keys and wheel, detector levels, recorder): sort by address before taking one for a change of a setting.
- The recorder's status walks through the files on the medium: the registers after `durec/entry` describe the file it names, until the next `entry`.

## Meters

- Class compliant the program asks and the unit answers with five frames, about 30 requests a second at most. No keepalive is needed.
- In USB mode every read on the level endpoint is answered at once with the next of five blocks, so the program sets the pace: a read every 5 ms brings about 38 of each block a second.
- A read clears the peaks and full-scale counts of its block: keep the highest until it is shown.
- The first reading after a change still covers the time before it.
- `outputs-pre-fx` is read before the output's volume and mute: add the volume, and show silence while muted.
- `dynamics-levels` is the level the detector sees, not the gain reduction; compute that from it, the thresholds and the ratios.

## Clock in USB mode

- The reply to request `0x11` has the rate the unit runs at: on an external clock the source's, whatever rate the stream was set to.
- A lost word clock is held at its last rate.
- On word clock the unit follows the source's rate family, not its speed.

## Not available

Setups can be stored (`setups/store`), but no message is known that loads one. After a load at the unit, it reports each register that differs. What the four front panel keys are set to cannot be read; a key set to TotalMix reports its press (`unit-keys`).
