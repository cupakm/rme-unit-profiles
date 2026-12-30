# Babyface (first generation)

Beside the [profile](../profiles/babyface.json); the bits of gains, level words and EQ packets are in [codecs.md](codecs.md).

## The program holds the state

- Only USB mode can be controlled.
- There is no session: each setting is a vendor request on endpoint 0, without a claimed interface; the meters, the EQ and the knob need interfaces 1 and 4.
- Only the dim state and the clock in use can be read back: keep every setting, and write all of them each time the unit is opened.
- After power-on no playback reaches an output until the mix is written; the inputs go to AN 1/2 and PH 3/4, AN 1/2 to AS 1/2 too. The whole mix, 336 gains and 14 volumes, takes about 0.1 s.
- A sleep of the computer can cut the unit's power and the mix with it, while no new device appears: write everything again after a sleep.

## What the program computes

- Pan, balance, width, mono, phase, M/S, mute, solo and dim all end in the gains, the volumes and the analog levels. M/S puts half of both inputs into the left output, and half of the left input less half of the right one into the right output.
- `outputs/volume` and `outputs/analog-level` set the same level, the one written last counts; the volume alone is enough.
- The EQ and low cut are filters computed for the running sample rate: compute and send them again when it changes, also by the source of an external clock.
- The unit has 22 filter slots for 10 inputs and 12 outputs. Clear all of them at the start, as an earlier program may have left filters in them.
- Reverb and echo run on the computer, over the channels FX Send and FX Return.

## The front panel

- Poll the keys (`front-panel`) about every 20 ms. They change nothing by themselves: the program lowers the level for dim and sets the recall volume.
- The unit switches the dim state at a push of the knob while Select stands on Out or Phones; on In a push chooses the input, and only the report of the next turn tells which (`knob/right-input`). When the program dims by its own button, write `panel-state/dim-state`.
- A turn of the knob has already changed the level when its report comes: take it over. It is the left output's level with the balance in it: with a balance to the right, add back what the balance takes off.
- The report of a gain turn holds the output's level unchanged and both gains: compare with the last one.
- After a stream has stopped, the reports' endpoint answers every read with stream words, one every 0.25 ms: read about every 10 ms and drop what does not match the profile's `when`.

## Meters

- One transfer holds every input, playback and output, and every read is answered at once.
- A read clears the peaks, so the first after a change still shows the time before.
- There is one reading per channel: `hardware/meters-post-fx` chooses before or after EQ and low cut.

## Streaming

- Order: alternate setting, rate, `prepare` requests, transfers, start. Playback starts with the start request, recording runs without it.
- Keep transfers running both ways, with silence out or input dropped.
- With the value `0x8000` in the first `prepare` request the unit reports its position on endpoint `0x8B` every 256 frames at single speed; with 0 it does not.
- After a stop leave the profile's pause before queuing again, or the next stream plays silence.
- On the optical clock the unit runs at that signal's rate, whatever was set; request `0x11` shows it.
- The microphone inputs begin a stream at double and quad speed with a decaying offset of about -47 dBFS, gone after half a second.
