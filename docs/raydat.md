# HDSPe RayDAT

Beside the [profile](../profiles/raydat.json); its carriers, `alsa-control` and `alsa-crosspoints`, are in [codecs.md](codecs.md). A program reaches the card through its Linux driver: named ALSA controls, the sound card's hwdep device and its stream.

The names are those of the driver [snd-hdspe](https://github.com/Schroedingers-Cat/snd-hdspe), not the card's. The kernel's own snd-hdspm has a control `Mixer` too, but other names for most settings (`Pref Sync Ref`, `ADAT1 SyncCheck`), and lacks some; the profile does not hold for it. Builds of snd-hdspe differ too, in what a stream does to the gains and in which streams they refuse; the card was tried with one of them.

## Finding it

- The PCI id is shared by several RME cards; the revision tells the RayDAT.
- The sound card's name is `RME RayDAT` or `RME RayDAT_` and the serial number.

## Channel numbers

The mixer and the meters count the channels the card has at its present speed, so a number means another socket after a change of speed. `by_speed` in the profile says so; the numbers that follow:

| Channels | 32 to 48 kHz | 64 to 96 kHz | 128 to 192 kHz |
| --- | --- | --- | --- |
| AES L, R | 0, 1 | 0, 1 | 0, 1 |
| SPDIF L, R | 2, 3 | 2, 3 | 2, 3 |
| ADAT1 | 4-11 | 4-7 | 4, 5 |
| ADAT2 | 12-19 | 8-11 | 6, 7 |
| ADAT3 | 20-27 | 12-15 | 8, 9 |
| ADAT4 | 28-35 | 16-19 | 10, 11 |

- In a stream at 44.1, 88.2 and 176.4 kHz every playback had these numbers. Of the sockets only ADAT1 and ADAT2 were seen, as inputs: ADAT2 at 12-19 and 8-11, both together at 4-7 at quad speed. The other names in the second and third column are from the driver's source.
- The speed is that of `clock/sample-rate`, on an external clock too.
- A gain stays with its number, not with its socket. `sample-rate` leaves the gains as they are; the set-up of a stream puts those of the inputs whose number the speed lacks to 0 (seen in one output), and by the driver's source those of such outputs. Keep the gains by channel from before the change, and after it write every gain of the new speed, 0 where a channel has none.
- A stream has another order: ADAT1 to ADAT4, then AES and SPDIF.

## Gains

- There is one gain from each input and each playback to each output, and nothing else: no volume of an output, pan, mute, phase or name. A program keeps those itself and writes their product.
- A read comes from the driver's copy; what the card holds cannot be read.
- One request to the hwdep device, `0x80084844` in a 64-bit program, reads all gains: its argument is the address of a pointer, which points to room for 64 outputs of 64 inputs and 64 playbacks each, 32 bits a gain.
- A written gain that differs from the old one brings an event for `Mixer`, which does not say which gain it was. One equal to the driver's copy brings none and is not passed on to the card.
- Each set-up of a stream (`hw_params`), for playback or capture, at the same rate or another, can set every playback in its own output to 0 dB, or to 0, and no event tells of it: read all gains after a stream was set up, by any program, and write again what should stand. What is written after it stays, until the next one: a second stream's too.
- While one thread holds the playback and another the capture (`Playback PID` and `Capture PID` name them, -1 is none), a write is refused with `EBUSY` and changes nothing: keep it and try again. One stream, or both held by one thread, refuse none.
- The controls `Chn` 1 to 36 are the gains of the playbacks into their own outputs once more, in 64 steps.
- After the computer has slept the card may not hold the gains the driver tells: write each twice, first the value one below it (1 for 0), then its own. Not tried.

## Clock

- `current-reference` names the source AutoSync takes, also while `clock-mode` is master. If the preferred one has no signal, it is the next one that has.
- `tco-present` tells whether the time code module is there; TCO and word clock are one reference, which reads as word clock without the module and as TCO with it (not tried). The word clock socket is an option too.
- A stream sets `sample-rate`. One at another speed than the card runs at can be refused with `EBUSY`: set `sample-rate` first. Another rate of the same speed is taken.
- The control `Raw Sample Rate` (interface hwdep) holds two numbers; the first divided by the second is the rate the card runs at, in Hz. The first doubles with each speed; on the card's own clock the second is the control `DDS`, the same at 44.1, 88.2 and 176.4 kHz. Writing `DDS` sets the pitch; not tried.
- The state and rate of the inputs change without an event: ask for them.

## S/PDIF

- The coaxial output always carries the S/PDIF signal; `optical-out` puts it on the socket ADAT4 too, in place of ADAT.
- `adat1-internal` and `adat2-internal` take the input from the connector on the board instead of the socket.

## Meters

- One request to the hwdep device reads all of them, for 64 channels each of inputs, playbacks and outputs; those past the card's channels mean nothing.
- A read clears the peaks, for every program at the card.
- The meter of a silent playback can stay at an RMS of `1FFF`, -147.5 dB.

## Stream

- S32_LE, a buffer of its own for each channel (non-interleaved), 16384 frames long, with periods of 32 to 4096 frames.
- A stream has all channels of its speed, no fewer. There is none at 128 kHz, though the card's clock can be set to it.
