# ARC USB

Beside the [profile](../profiles/arc-usb.json); the bits of its messages are in [codecs.md](codecs.md) under `arc-words-v1` and `arc-notes-v1`. No key does anything by itself while a program runs the ARC: the program decides what a key means and lights it.

## Words or notes

On its own USB cable the ARC is a MIDI device with two languages.

- After it is plugged in it speaks notes, one message per change.
- The message `12` starts words, the whole state every 20 ms, changed or not. `11` ends them. `13` alone does neither.
- The ARC stays in words after the program has ended and the port was closed: a program that wants notes sends `11` first, one that uses words sends `11` before it ends.

| | Words | Notes |
|---|---|---|
| Held keys at the start | in the first word | not known until one changes |
| Blinking | the program switches the light | the ARC does it |
| Fast turns of the wheel | at most 4 steps back and 3 on in a message | up to 10 in a message |
| Dim glows faintly | yes | no |

Words are the better choice: they carry the whole state, so a lost message does no harm.

- A message alone does not tell the two apart (a word with Ext Inp held begins like the wheel's message in notes, `B0 10`): read for the language asked for.
- While words are on, a Note On lights nothing.
- The lights stay as last set, also without the program: put out those `clear` names first, then end the words.

## Keys, wheel, footswitch

- Held keys come as they are, several at once.
- If the cable is pulled while a key is held, no release comes: end what the key was doing.
- The wheel counts the steps since the last message, and counts a fast turn up.
- The footswitch reports its contact: a normally closed pedal reads closed at rest, an empty socket open. Let the user choose the kind of pedal.

## Directly on a Fireface UCX II

On the interface's DURec/Remote port the ARC is no USB device of the computer: its keys, wheel and lights are registers of the interface (`through` in the profile).

- Online the keys only report; the program acts and lights them.
- The unit turns its main volume by the wheel itself, 0.5 dB a step, and sends the notice of the new volume: do not turn it a second time.
- While the interface is alone, the ARC works it by a fixed layout: setups, main volume, mono, dim.
- After a program puts all lights out, the interface lights the key of its active setup again.
- By RME's manual the Fireface UFX+, UFX II, UFX III and 802 FS and the MADIface XT II have such a socket too; only the UCX II was tried.
