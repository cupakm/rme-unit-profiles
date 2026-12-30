# OctaMic XTC

Beside the [profile](../profiles/octamic-xtc.json); the bits of a message are in [codecs.md](codecs.md) under `parameter-sysex`. The unit is class compliant: the system's audio driver plays and records, everything else goes by SysEx over its MIDI ports.

## Finding it

- The unit's menu MIDI Sources chooses the port it takes commands from and the ports it answers on: try each port.
- The menu sets the device id, 0 to 7; a message with another id gets no answer. A read with the id `7F` is answered whatever the unit's id is, and the answer holds that id: use it for the writes.
- If nothing answers, name that menu page to the user: with its answers sent nowhere the unit cannot be found.
- The answers end without a notice when the id or the port is changed at the unit. Leave the entry of `midi-sources` that carries them alone.

## Asking

- The unit sends nothing by itself: ask for `changes` again and again. A change at the front panel, and every write, shows in the next answer.
- One message at a time. The answer comes at about 3 bytes a millisecond, and a new request cuts it off: wait for its `F7`, or the profile's time, before sending again, a write too.
- The unit answers about 55 requests a second when nothing has changed; requests for changes and levels share that.
- Take an answer only if it fits the request: the first after opening a port can belong to a program that has gone. All requests are answered by the same command: only the answer to `all` holds index 25, only it and the answer to `levels` hold 26 to 31.
- With MIDI Control Thru on, the program's own messages come back: drop them.
- Lock and sync of the inputs come with `all` alone.

## Writing

- Write only what has changed, with the flags of that setting alone: a field written with an old value undoes what was turned at the unit.
- The second of two routing sources in one parameter goes with both flags and the first one's known value; with its own flag alone the unit puts it into the first.
- A write is confirmed only by the next answer to `changes`.
- After loading a setup read everything again.
- Do not run TotalMix FX beside another program: when the unit appears it writes all eight preamps from its own memory, phantom power too.

## Gains and groups

- There is no gain between 0 and 10 dB; the instrument input lifts 0 dB to 10 dB.
- `group-gain-adjust` moves each member of an enabled group by dB, up to 65 dB; a result under 10 dB becomes 10 moving up and 0 moving down. Differences between members are lost at the ends: to keep them, limit the adjustment to what every member can follow.
- A channel's AutoSet counts only while its gain group is off or it is in none; in a group that is on, the group's switch counts and lowers all members together.

## Meters and clock

- A level is the peak at the moment of the request, not since the last one: give the program a fall-back time of its own.
- The scale ends at -64 dBFS and is read after the mute.
- The sample rate follows the USB stream, on an external clock too; no parameter gives the rate the unit runs at.
- On word clock the unit follows the source's rate family and divides a faster clock to its own speed.

## Still to try

The state of every setting is in [tested.md](tested.md). Open are above all:

- **AES and MADI inputs:** lock and sync, with a signal at them (the unit's own outputs will do), and as clock source.
- **AES and MADI outputs:** whether the chosen source is heard there. Of the MADI outputs 1-8 and 17-48, and the second ADAT output, not even the write was tried.
- **MADI format, frame and delay compensation:** what they change.
- **Word clock:** its sync bit was only seen off.
- **At the analog sockets:** the levels of gain, pad and reference level, and the phase, were not measured.
