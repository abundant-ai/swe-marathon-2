# Known differences between AVM v1.0.0 and the AV2 v1.0.0 text

Where an item below applies, AVM v1.0.0's behaviour is the required one. No other difference between
AVM v1.0.0 and the v1.0.0 text is known. Each item names its report in the AVM issue tracker.

1. **Coded multistream video sequence boundaries** (section 7.3.2; AVM issue 5527, open). The text's
   definition of where a coded multistream video sequence begins and ends differs from AVM v1.0.0's.
   This concerns multistream decoding only.
2. **`allowedFrames` when several open-loop keys share a temporal unit** (AVM issue 5264). The text
   resets `OlkRefresh[]` at every open-loop key. AVM v1.0.0 keeps the open-loop key's refresh flags
   and, separately, accumulates the refresh flags of the regular pictures in the temporal unit until
   the next temporal unit starts, and uses that accumulation when `OlkEncountered` is cleared.
3. **`GlobalIntraBCFilteredPicture`** (AVM issue 5158). AVM v1.0.0 and the text decide in slightly
   different ways which in-loop filters make a frame that uses global IntraBC count as filtered (the
   treatment of CCSO). This affects level checks only, not decoded samples.

The OBU extension of the sequence header (AVM issue 5054) is not a difference: AVM's
`seq_extension_present_flag` is the `obu_extension_flag` of `open_bitstream_unit()`.
