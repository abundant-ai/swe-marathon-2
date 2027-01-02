# The header report

`av2dec --headers IN` prints one line per OBU of `IN`, in bitstream order. Each line is one JSON
object with exactly these keys:

- `obu_header_extension_flag`, `obu_type`, `obu_tlayer_id`, `obu_mlayer_id`, `obu_xlayer_id`: the
  values `obu_header()` (section 5.2.2) gives them, including the values it assigns when
  `obu_header_extension_flag` is 0;
- `syntax`: a list of `[name, value]` pairs, in the order the elements are read:
  - for an OBU with `obu_type` equal to `OBU_SEQUENCE_HEADER`: every syntax element that
    `sequence_header_obu()` (section 5.4) reads, including those read by the functions it calls;
  - for a tile group OBU (`obu_type` 4, 5, 6, 7, 10 or 21): `is_first_tile_group`, then
    `frame_header_present_flag` if it is read, then, when a frame header is present and it is the
    first tile group, `cur_mfh_id` and, if read, `seq_header_id_in_frame_header`;
  - for an OBU that carries a frame header directly (`obu_type` 11, 12, 13, 14 or 19): `cur_mfh_id`
    if it is read, then `seq_header_id_in_frame_header` if it is read;
  - for every other OBU: an empty list.

A name is the syntax element's name exactly as the syntax tables write it. An element written with
indices carries them, as decimal numbers, in square brackets: `seq_enabled_motion_modes[1]`,
`lr_tools_disable[0][1]`. An element read several times without an index appears once per read.
Values are integers.

Example line (values invented):

    {"obu_header_extension_flag":0,"obu_type":7,"obu_tlayer_id":0,"obu_mlayer_id":0,"obu_xlayer_id":0,"syntax":[["is_first_tile_group",1],["cur_mfh_id",0],["seq_header_id_in_frame_header",0]]}

Whitespace and key order within a line do not matter; the lines and the order of the `syntax` pairs
do. The reports of the example streams are in `/app/examples/NAME.headers.jsonl`.
