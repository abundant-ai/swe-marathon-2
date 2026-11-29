#!/usr/bin/env bash
# show terminal log without frd reading noise and typing echo
grep -av "^record\|^For OPCODE\|^reading\|^ncomps\|^ *[0-9]* nodes reallocated\|elements reallocated" "$1" | sed -n "/gtol calc\|Try to read/,\$p" | cut -c1-160 | head -${2:-200}
