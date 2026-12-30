# Layout, carriers and codecs

## How a file is laid out

- A space is a set of addresses that hold values: registers, parameters, the bits of a request, the bytes of a reply. A block says which space its settings lie in and where, not how a value travels.
- A transport is one connection in one mode. Its `spaces` give each space its carrier; a setting is reached where its space is carried. `moved` replaces, for one transport, the keys of a setting that differ there.
- A block's first channel lies at `base`, each further one a `stride` on, its field `per_instance` bits up. A param with a `space` of its own lies at its `offset` there, without the block's `base`.
- A pair is `[first, count]`, never first and last: `[[0, 6], [10, 2]]` is channels 1-6, 11 and 12.
- `by_speed` counts only the channels that the transport's audio has at the present speed (single up to 48 kHz, double up to 96, quad above), in the order of their list: with the runs `[[4, 4], [12, 4], [0, 4]]` channel 12 of the list is number 8. The addresses move with the speed, and a channel that is not in the runs has none.
- `when` makes a block or param hold only while other bits of the same message have a given value; a write sets them so.
- A setting is called by channel list and param (`inputs/gain`) or by block and param (`clock/clock-source`), alike in every profile.

A carrier (`by`) turns an address and a value into a message, a codec (`encoding` of a param, `words` of the levels) a value's bits into a number.

## Carriers

- **`register-words`**: a word of 32 bits, the register in bits 16-30, the value in bits 0-15, bit 31 set so that the word has odd parity. On bulk endpoints a transfer is a row of such words, little-endian. In SysEx a message is the transport's `header`, the `sub_id`, the words, `F7`; a word goes as five bytes of 7 bits, the lowest first, the fifth holding the top four. A program writes registers, the unit reports them. A write sets the whole register: params at one address that no `when` tells apart go in one word, each with its value. No write is confirmed. The unit reports a register only when something else has changed its value: at the unit, or a linked write to the partner (a stereo flag is reported when written; the unit's page has the exceptions). It says nothing to a value the register has already, or to one out of range, which it drops; a new read of the state shows what holds.
- **`loopback-sysex`**: one word in five bytes as above, without the parity bit: bits 0-6 the output from 0, bit 7 on.
- **`parameter-sysex`**: a parameter is an index of 7 bits and a value of 14, which goes as two bytes, the lower seven bits first. A message is the transport's `header`, the device id, a command, its data, `F7`. The unit reports with the command `answer`, three bytes per parameter: index, low, high. A program writes with `set`, four bytes per parameter: the same and the set flags, which say what of the value the unit takes. The flags and values of two params at one address may go in one write. A flag stands for its param wherever it is sent: a param whose `set_flags` hold another's flag too sets that one as well, so its known value goes along, or the write changes it to 0. A param without `set_flags` goes with `7F` and with everything else at its address. In a command, a field to be left alone takes the code its label calls nothing; a field without such a label has no such code, not even 0, and needs a value in every write. The commands without data are the session's `reads`.
- **`request`**: a vendor request to the device, `bmRequestType` `0x40`, no data; the address is `wIndex`, the value `wValue`. With `value_bits` above 16 the value's upper 16 bits are `wValue` and the rest stand in `wIndex` from bit `low_bits_shift` on, above the address.
- **`masked-request`**: the same request, `wValue` bits, `wIndex` the mask of those the unit takes. It has no address: the whole space is one word. A program writes a setting with the smallest of the `masks` that holds its field; every other setting in that mask is written with it, so its value has to be known. Bits of the mask that no param names are written 0.
- **`read-request`**: a vendor request from the device, `bmRequestType` `0xC0`, `wValue` and `wIndex` 0, with a reply of `bytes` bytes. An address is a byte of the reply, a longer value is little-endian.
- **`reports`**: packets of `bytes` bytes that the unit sends by itself on the bulk endpoint `in`, one per event. An address is a byte of the packet, a longer value is little-endian. The endpoint can carry something else too: a param holds only for the packets its `when` describes.
- **`eq-packets-v1`**: a channel's EQ and low cut as filters the host computes, one bulk transfer of 16 little-endian words of 32 bits per channel, sent anew when a setting or the running sample rate changes. See below.
- **`arc-words-v1`**: the ARC USB's MIDI messages of three bytes; the space is one value of 24 bits. The unit sends one every 20 ms, changed or not: the first byte's upper half is `B` while bit 15 (the footswitch) is 0 and `A` while it is 1, its bit 3 is bit 14, its bits 0-2 are the wheel's steps since the last message, signed (`B1` is 1, `B7` is -1), which are bits 16-23 of the value; the second byte is bits 7-13, the third bits 0-6. To the unit, the lights: `A7`, or `AF` with bit 14 set, then the same two bytes; all out is `A7 00 00`. One message sets every light and none has to be repeated.
- **`arc-notes-v1`**: the same value by notes, a message for each change; the unit sends on MIDI channel 1 and takes any. Bit n is note `first_note` + n: from the unit a Note On with velocity `7F` as the bit turns 1 and `00` as it turns 0. The wheel's steps come as Control Change 16, bits 0-5 the number of steps, bit 6 set for negative ones (`01` is 1, `41` is -1). To the unit a set bit is a Note On with the carrier's `velocity`, a cleared one with `00`; other velocities show nothing. Spaces that differ in the velocity alone (lit, blinking) are the same lights.
- **`alsa-control`**: a control of the card's Linux driver, known by its ALSA interface and its name, index 0. An address is the place of a value in it; a write sets all its `values`. A bool is 0 or 1, a choice the number of its item. ALSA sends an event when a write has changed a control, not when the card has.
- **`alsa-crosspoints`**: a mixer behind one such control of three values, the source, the output and the gain, 16 bits without a sign. The address is the output x 128 + the source, which is an input's number, or a playback's + 64 (snd-hdspe, snd-hdspm). A write gives all three; a read puts source and output into the first two before it asks.

## EQ and low cut in `eq-packets-v1`

The settings are those of the block (`eq`, `eq-band1-type` and so on), the rate is the one the unit runs at. Word 0:

- Bit 31: the channel is processed, as its EQ or its low cut is on.
- Bits 16-23: the unit's number of the channel, `first_channel` of its list plus its place in the list.
- Bits 8-11: a bit for each section of the low cut from bit 8 up (`1`, `3`, `7`, `F` for 6, 12, 18 and 24 dB/oct); 0 while it is off.
- Bits 0-7: the slot. The unit has `slots` filters, each for one channel at a time, and the host hands them out.

Words 1-14 are signed fixed point, 27 bits of them the fraction: `08000000` is 1.

- Words 1-4, 5-8 and 9-12, bands 1 to 3: a1, a2, b1 / b0 and b2 / b0 of a biquad with a0 = 1. A band whose gain is 0 dB is four zeros, and so is each while the EQ is off.
- Word 13: the product of the three bands' b0 (a flat band's is 1). A product of 16 or more is sent as `7FFFFFFF`, the largest value.
- Word 14: the low cut, x / (1 + x) with x = 2 pi f s / rate, where s is 1, 0.655, 0.528 or 0.457 for one to four sections; 0.5 while it is off.
- Word 15: 0.

A band is the peak, low shelf or high shelf of Robert Bristow-Johnson's Audio EQ Cookbook, with one change: alpha is sin(w0 / (2 Q)), not sin(w0) / (2 Q). With w0 = 2 pi f / rate and A = 10^(gain in dB / 40) the peak is b = (1 + alpha A, -2 cos w0, 1 - alpha A), a = (1 + alpha / A, -2 cos w0, 1 - alpha / A), all divided by a's first; the shelves are the cookbook's with 2 sqrt(A) alpha.

A channel switched off gets the same word 0 without bit 31, no bands, word 13 at 1 and word 14 at 0.5. To free all slots at the start, send that to each with the slot alone in word 0.

## Codecs

- **`rme-gain-v1`**: a mixer's gain in 16 bits: bits 0-14 signed, bit 15 the scale. Set: gain = value / 0x1000, clear: value / 0x8000. `9000` is 1, `4000` is -0.5, `BFFF` the largest, just under 4 (+12 dB). A negative gain inverts the phase. A positive gain that would round to `4000` with bit 15 clear goes with it set, as `8800`.
- **`linear-gain`**: a mixer's gain as a number, signed where its field says so, of which `unity` is 1 (0 dB): gain = value / `unity`, 0 is silence, a negative value inverts the phase. In 18 bits with a `unity` of `0x8000` the largest is `1FFFF`, just under 4 (+12 dB); -3.01 dB is `5A82`, the same inverted `3A57E`. In 16 bits without a sign the largest is `FFFF`, just under 2 (+6 dB), and no gain inverts.
- **`rme-level-v1`**: a channel's level, two values. The RMS is 64 bits, low word first; dBFS = 10 log10(value / 2^54), which reads 0 dB for a full-scale sine. The peak is 32 bits, bits 4-27 the magnitude; dBFS = 20 log10(magnitude / 2^23). Its bits 0-3 count the longest run of samples at full scale since the block was last read, 15 at most. A read clears the peak and the count.
- **`rme-level-v2`**: the same two values, placed higher: RMS dBFS = 10 log10(value / 2^62), the peak's magnitude in bits 8-31; the count stays in bits 0-3.
- **`rme-pitch-v1`**: a change of the sample rate in percent, sent as four numbers of 24 bits, the lower 8 a fraction. Addresses 0, 1 and 2 take the sample's length for 32, 44.1 and 48 kHz in periods of a 1.6 GHz clock: the rate x (1 + pitch / 100) is rounded to whole hertz, and 1.6e9 divided by it rounded down to the fraction's last bit. At +0.1 % 44.1 kHz becomes 44144 Hz, `8D95.04`. Address 3 takes 32000.0 at every pitch. At 0 % that is `C350.00`, `8DB9.2D`, `8235.55`, `7D00.00`.
- **`tenths-v1`**: a level in tenths of a unit above the param's `min`, the whole units in bits 7-13, the tenths, 0 to 9, in bits 0-3. With a `min` of -650, -14.5 dB is 50 whole and 5 tenths: `1905`.
- **`sign-magnitude`**: the field's highest bit set for a negative number, the bits below it the magnitude. In 8 bits -30 is `9E`.
- **`text`**: two characters in each address, the first in the low byte. It ends at a zero or at the last of its `addresses`: a name that fills them has no zero.
