# Notice: the specification notes in this folder

The notes in `aat/`, `opentype/`, `scripts/` and `unicode/` are our own restatements of
published specifications, written for the engineers who build and maintain this product.
Each note covers one source page and names it on its `Source:` line. The notes condense,
reorder and explain what the sources define; they are not copies, translations or official
versions of the sources, and the publishers have not reviewed or endorsed them.

- **The sources govern.** Where a note differs from its source, leaves something out, or
  predates a later revision of the source, the source is authoritative.
- **What is carried over.** No source text is reproduced beyond names and titles, tables of
  identifiers and values (tags, code points, character and property names, field layouts,
  flag values, constants) and formal rules (grammars, regular expressions, boundary rules).
  All other wording is ours.
- **Copyright** in each source stays with its publisher: Microsoft for the OpenType
  specification and the script development pages on Microsoft Learn (pages marked
  "(c) Microsoft 2026"), Apple Inc. for the TrueType Reference Manual (pages marked
  "Copyright (c) 2026 Apple Inc. All rights reserved."), and Unicode, Inc. for Unicode
  Standard Annex #29 (marked "(c) 2004-2026 Unicode, Inc."). OpenType is a registered
  trademark of Microsoft Corporation, TrueType is a trademark of Apple Inc., and Unicode is a
  registered trademark of Unicode, Inc.
- **Licence of the Microsoft pages.** Microsoft publishes the OpenType specification and
  the script development pages on Microsoft Learn from its documentation repository
  (github.com/MicrosoftDocs/typography) under the Creative Commons Attribution 4.0
  International licence (CC-BY-4.0). The notes in `opentype/` and `scripts/` are adapted
  from those pages: condensed, reordered and reworded, as described above, with each
  source named on its `Source:` line.

## Sources

Each entry gives the note, the source page's title as on the note's `Source:` line, and the
page's address.

### OpenType specification 1.9.1 (Microsoft, Microsoft Learn)

- `opentype/avar.md`: avar - Axis variations table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/avar
- `opentype/base.md`: BASE - Baseline table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/base
- `opentype/cbdt.md`: CBDT - Color Bitmap Data Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/cbdt
- `opentype/cblc.md`: CBLC - Color Bitmap Location Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/cblc
- `opentype/chapter2.md`: OpenType layout common table formats (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/chapter2
- `opentype/cmap.md`: cmap - Character To Glyph Index Mapping Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/cmap
- `opentype/colr.md`: COLR - Color Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/colr
- `opentype/cpal.md`: CPAL - Color Palette Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/cpal
- `opentype/features_ae.md`: Registered features, a-e (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/features_ae
- `opentype/features_fj.md`: Registered features, f-j (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/features_fj
- `opentype/features_ko.md`: Registered features, k-o (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/features_ko
- `opentype/features_pt.md`: Registered features, p-t (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/features_pt
- `opentype/features_uz.md`: Registered features, u-z (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/features_uz
- `opentype/featuretags.md`: Feature tags (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/featuretags
- `opentype/fvar.md`: fvar - Font Variations Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/fvar
- `opentype/gdef.md`: GDEF - Glyph Definition Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/gdef
- `opentype/glyf.md`: glyf - Glyf data table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/glyf
- `opentype/gpos.md`: GPOS - Glyph Positioning Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/gpos
- `opentype/gsub.md`: GSUB - Glyph Substitution Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/gsub
- `opentype/gvar.md`: gvar - Glyph Variations Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/gvar
- `opentype/head.md`: head - Font header table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/head
- `opentype/hhea.md`: hhea - Horizontal header table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/hhea
- `opentype/hmtx.md`: hmtx - Horizontal metrix table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/hmtx
- `opentype/hvar.md`: HVAR - Horizontal Metrics Variations Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/hvar
- `opentype/jstf.md`: JSTF - Justification Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/jstf
- `opentype/kern.md`: kern - Kerning (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/kern
- `opentype/mvar.md`: MVAR - Metrics Variations Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/mvar
- `opentype/os2.md`: OS/2 - OS/2 and Windows metrics table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/os2
- `opentype/otff.md`: OpenType font file (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/otff
- `opentype/otvarcommonformats.md`: OpenType Font Variations Common Table Formats (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/otvarcommonformats
- `opentype/scripttags.md`: Script tags (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/scripttags
- `opentype/stat.md`: STAT - Style Attributes Table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/stat
- `opentype/vhea.md`: vhea - Vertical header table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/vhea
- `opentype/vmtx.md`: vmtx - Vertical metrics table (OpenType 1.9.1)
  https://learn.microsoft.com/en-us/typography/opentype/spec/vmtx

### Script development specifications (Microsoft, Microsoft Learn)

- `scripts/arabic.md`: Developing OpenType Fonts for Arabic Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/arabic
- `scripts/bengali.md`: Developing OpenType Fonts for Bengali Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/bengali
- `scripts/devanagari.md`: Developing OpenType Fonts for Devanagari Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/devanagari
- `scripts/hangul.md`: Developing OpenType Fonts for Korean Hangul Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/hangul
- `scripts/hebrew.md`: Developing OpenType Fonts for Hebrew Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/hebrew
- `scripts/khmer.md`: Developing OpenType Fonts for Khmer Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/khmer
- `scripts/myanmar.md`: Creating and Supporting OpenType Fonts for Myanmar Script - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/myanmar
- `scripts/use.md`: Creating and supporting OpenType fonts for the Universal Shaping Engine - Typography | Microsoft Learn
  https://learn.microsoft.com/en-us/typography/script-development/use

### TrueType Reference Manual (Apple Inc., Apple Developer)

- `aat/AppendixF.md`: Font Feature Registry - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM09/AppendixF.html
- `aat/Chap6ankr.md`: Anchor Point Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6ankr.html
- `aat/Chap6feat.md`: Feature Name Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6feat.html
- `aat/Chap6kern.md`: Kern Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6kern.html
- `aat/Chap6kerx.md`: Kerx Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6kerx.html
- `aat/Chap6mort.md`: Glyph Metamorphosis Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6mort.html
- `aat/Chap6morx.md`: Extended Glyph Metamorphosis Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6morx.html
- `aat/Chap6trak.md`: Tracking Table - TrueType Reference Manual - Apple Developer
  https://developer.apple.com/fonts/TrueType-Reference-Manual/RM06/Chap6trak.html

### Unicode Standard Annex #29 (Unicode, Inc.)

- `unicode/tr29.md`: UAX #29: Unicode Text Segmentation
  https://www.unicode.org/reports/tr29/tr29-49.html

## Microsoft's Universal Shaping Engine override data

`/app/docs/unicode/ms-use/` holds `IndicSyllabicCategory-Additional.txt` and
`IndicPositionalCategory-Additional.txt`: Microsoft's override values for the Universal
Shaping Engine, for Unicode 18, as upstream HarfBuzz carries them in its `src/ms-use` folder
at commit cdbe72ca. They are data files, shipped unchanged. They are (c) Microsoft
Corporation under the MIT License, whose text is in the `COPYING` file beside them, taken from
the same folder of the 14.3.0 tree.

## Unicode material and the Unicode License

`unicode/tr29.md` restates Unicode Standard Annex #29, Unicode Text Segmentation, revision 49
(Unicode 18.0.0). The annex is (c) 2004-2026 Unicode, Inc., and the use of Unicode
publications is governed by the Unicode Terms of Use, https://www.unicode.org/copyright.html.
The note explains the annex in our own words. What it carries over unchanged is Unicode's own
vocabulary: property names and values, code points and character names, and the boundary
rules in the annex's formal notation, with ASCII symbols in place of the annex's operators.
Those property values and character names are data of the Unicode Character Database, whose
data files Unicode, Inc. licenses under the Unicode License V3
(https://www.unicode.org/license.txt). The same license comes with the Unicode data files in
`/app/docs/unicode/` as `license.txt`. Its grant reads:

> Permission is hereby granted, free of charge, to any person obtaining a copy of data files
> and any associated documentation (the "Data Files") or software and any associated
> documentation (the "Software") to deal in the Data Files or Software without restriction,
> including without limitation the rights to use, copy, modify, merge, publish, distribute,
> and/or sell copies of the Data Files or Software, and to permit persons to whom the Data
> Files or Software are furnished to do so, provided that either (a) this copyright and
> permission notice appear with all copies of the Data Files or Software, or (b) this
> copyright and permission notice appear in associated Documentation.

The full copyright and permission notice follows. It is reproduced as published, except that
the copyright sign is written as "(c)".

```
UNICODE LICENSE V3

COPYRIGHT AND PERMISSION NOTICE

Copyright (c) 1991-2026 Unicode, Inc.

NOTICE TO USER: Carefully read the following legal agreement. BY
DOWNLOADING, INSTALLING, COPYING OR OTHERWISE USING DATA FILES, AND/OR
SOFTWARE, YOU UNEQUIVOCALLY ACCEPT, AND AGREE TO BE BOUND BY, ALL OF THE
TERMS AND CONDITIONS OF THIS AGREEMENT. IF YOU DO NOT AGREE, DO NOT
DOWNLOAD, INSTALL, COPY, DISTRIBUTE OR USE THE DATA FILES OR SOFTWARE.

Permission is hereby granted, free of charge, to any person obtaining a
copy of data files and any associated documentation (the "Data Files") or
software and any associated documentation (the "Software") to deal in the
Data Files or Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, and/or sell
copies of the Data Files or Software, and to permit persons to whom the
Data Files or Software are furnished to do so, provided that either (a)
this copyright and permission notice appear with all copies of the Data
Files or Software, or (b) this copyright and permission notice appear in
associated Documentation.

THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY
KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF
THIRD PARTY RIGHTS.

IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE
BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES,
OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS,
WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION,
ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA
FILES OR SOFTWARE.

Except as contained in this notice, the name of a copyright holder shall
not be used in advertising or otherwise to promote the sale, use or other
dealings in these Data Files or Software without prior written
authorization of the copyright holder.
```
