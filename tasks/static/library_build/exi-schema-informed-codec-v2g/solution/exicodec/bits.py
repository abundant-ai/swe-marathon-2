"""Bit and byte level readers and writers for EXI streams (EXI 1.0 sections 6.2 and 7.1)."""


class EXIError(Exception):
    """A stream that cannot be read, or an input that cannot be written."""


class Writer:
    """Writes EXI primitives either bit-packed or byte-aligned.

    In bit-packed mode an n-bit unsigned integer takes n bits, most significant bit first. In the
    byte-aligned modes (byte-alignment, pre-compression, compression) it takes the fewest whole
    bytes that hold n bits, least significant byte first.
    """

    def __init__(self, aligned):
        self.aligned = aligned
        self.buf = bytearray()
        self.acc = 0
        self.nacc = 0

    def bitpos(self):
        return len(self.buf) * 8 + self.nacc

    def _bits(self, value, n):
        for i in range(n - 1, -1, -1):
            self.acc = (self.acc << 1) | ((value >> i) & 1)
            self.nacc += 1
            if self.nacc == 8:
                self.buf.append(self.acc)
                self.acc = 0
                self.nacc = 0

    def raw_bits(self, value, n):
        self._bits(value, n)

    def byte(self, b):
        if self.aligned or self.nacc == 0:
            self.buf.append(b)
        else:
            self._bits(b, 8)

    def nbit(self, value, n):
        if n == 0:
            return
        if value < 0 or value >= (1 << n):
            raise EXIError("n-bit value out of range")
        if self.aligned:
            for _ in range((n + 7) // 8):
                self.buf.append(value & 0xFF)
                value >>= 8
        else:
            self._bits(value, n)

    def boolean(self, v):
        self.nbit(1 if v else 0, 1)

    def uint(self, v):
        if v < 0:
            raise EXIError("negative unsigned integer")
        while True:
            b = v & 0x7F
            v >>= 7
            if v:
                self.byte(b | 0x80)
            else:
                self.byte(b)
                return

    def integer(self, v):
        if v < 0:
            self.boolean(True)
            self.uint(-v - 1)
        else:
            self.boolean(False)
            self.uint(v)

    def octets(self, data):
        for b in data:
            self.byte(b)

    def align(self):
        if self.nacc:
            self._bits(0, 8 - self.nacc)

    def getvalue(self):
        out = bytearray(self.buf)
        if self.nacc:
            out.append((self.acc << (8 - self.nacc)) & 0xFF)
        return bytes(out)


class Reader:
    def __init__(self, data, aligned, pos=0):
        self.data = data
        self.aligned = aligned
        self.pos = pos  # bit position

    def _bit(self):
        byte_index = self.pos >> 3
        if byte_index >= len(self.data):
            raise EXIError("unexpected end of stream")
        bit = (self.data[byte_index] >> (7 - (self.pos & 7))) & 1
        self.pos += 1
        return bit

    def raw_bits(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self._bit()
        return v

    def byte(self):
        if self.aligned or (self.pos & 7) == 0:
            if self.pos & 7:
                raise EXIError("misaligned read")
            i = self.pos >> 3
            if i >= len(self.data):
                raise EXIError("unexpected end of stream")
            self.pos += 8
            return self.data[i]
        return self.raw_bits(8)

    def nbit(self, n):
        if n == 0:
            return 0
        if self.aligned:
            v = 0
            for i in range((n + 7) // 8):
                v |= self.byte() << (8 * i)
            if v >= (1 << n):
                raise EXIError("n-bit value out of range")
            return v
        return self.raw_bits(n)

    def boolean(self):
        return self.nbit(1) == 1

    def uint(self):
        v = 0
        shift = 0
        while True:
            b = self.byte()
            v |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                return v
            if shift > 7 * 4096:
                raise EXIError("unsigned integer too long")

    def integer(self):
        neg = self.boolean()
        m = self.uint()
        return -(m + 1) if neg else m

    def octets(self, n):
        return bytes(self.byte() for _ in range(n))

    def align(self):
        if self.pos & 7:
            self.pos += 8 - (self.pos & 7)

    def at_end(self):
        return (self.pos >> 3) >= len(self.data)


def width(m):
    """Bits needed for m distinct values: ceil(log2 m), 0 for m <= 1."""
    if m <= 1:
        return 0
    return (m - 1).bit_length()
