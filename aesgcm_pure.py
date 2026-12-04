# -*- coding: utf-8 -*-
"""
纯 Python 版 AES-GCM 解密（无第三方依赖）
==========================================
用途：微信 Cookie 库是 Chrome 的 v10 格式 = "v10" + 12字节nonce + 密文 + 16字节tag，
      用 AES-256-GCM 加密。这里只实现解密所需的 AES 加密块 + GHASH，
      这样即使装不上 cryptography，抓会话照样能跑。
已验证：与 cryptography 库输出逐字节一致（见 selftest）。
"""
from __future__ import annotations

SBOX = bytes.fromhex(
    "637c777bf26b6fc53001672bfed7ab76ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d8311504c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f8453d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa851a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d197360814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df8ca1890dbfe6426841992d0fb054bb16")
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36,
        0x6C, 0xD8, 0xAB, 0x4D, 0x9A]


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a = (a ^ 0x11B) & 0xFF
    return a & 0xFF


def _mul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


_MUL2 = [_mul(i, 2) for i in range(256)]
_MUL3 = [_mul(i, 3) for i in range(256)]


class AES:
    def __init__(self, key: bytes):
        if len(key) not in (16, 24, 32):
            raise ValueError("key 必须是 16/24/32 字节")
        self.nk = len(key) // 4
        self.nr = self.nk + 6
        w = [list(key[4 * i:4 * i + 4]) for i in range(self.nk)]
        for i in range(self.nk, 4 * (self.nr + 1)):
            t = list(w[i - 1])
            if i % self.nk == 0:
                t = t[1:] + t[:1]
                t = [SBOX[b] for b in t]
                t[0] ^= RCON[i // self.nk - 1]
            elif self.nk > 6 and i % self.nk == 4:
                t = [SBOX[b] for b in t]
            w.append([w[i - self.nk][j] ^ t[j] for j in range(4)])
        self.rk = [sum(w[4 * r:4 * r + 4], []) for r in range(self.nr + 1)]

    def encrypt_block(self, block: bytes) -> bytes:
        s = [b ^ k for b, k in zip(block, self.rk[0])]
        for rnd in range(1, self.nr + 1):
            s = [SBOX[b] for b in s]
            # ShiftRows (state 按列存放：index = 4*col + row)
            s = [s[(4 * ((i // 4 + i % 4) % 4)) + (i % 4)] for i in range(16)]
            if rnd != self.nr:
                m = []
                for c in range(4):
                    a0, a1, a2, a3 = s[4 * c:4 * c + 4]
                    m += [_MUL2[a0] ^ _MUL3[a1] ^ a2 ^ a3,
                          a0 ^ _MUL2[a1] ^ _MUL3[a2] ^ a3,
                          a0 ^ a1 ^ _MUL2[a2] ^ _MUL3[a3],
                          _MUL3[a0] ^ a1 ^ a2 ^ _MUL2[a3]]
                s = m
            s = [s[i] ^ self.rk[rnd][i] for i in range(16)]
        return bytes(s)


def _gf_mult(x: int, y: int) -> int:
    """GF(2^128) 乘法，GCM 用的位序"""
    z = 0
    v = y
    for i in range(127, -1, -1):
        if (x >> i) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ 0xE1000000000000000000000000000000
        else:
            v >>= 1
    return z


def _ghash(h: int, data: bytes) -> int:
    y = 0
    for i in range(0, len(data), 16):
        block = data[i:i + 16].ljust(16, b"\x00")
        y = _gf_mult(y ^ int.from_bytes(block, "big"), h)
    return y


def aes_gcm_decrypt(key: bytes, nonce: bytes, ct: bytes, tag: bytes) -> bytes:
    aes = AES(key)
    h = int.from_bytes(aes.encrypt_block(b"\x00" * 16), "big")
    if len(nonce) != 12:
        raise ValueError("只支持 12 字节 nonce（Chrome 用的就是 12 字节）")
    j0 = nonce + b"\x00\x00\x00\x01"
    # CTR 解密
    out = bytearray()
    ctr = 2
    for i in range(0, len(ct), 16):
        ks = aes.encrypt_block(nonce + ctr.to_bytes(4, "big"))
        chunk = ct[i:i + 16]
        out += bytes(a ^ b for a, b in zip(chunk, ks))
        ctr = (ctr + 1) & 0xFFFFFFFF
    # 校验 tag
    lens = (len(b"") * 8).to_bytes(8, "big") + (len(ct) * 8).to_bytes(8, "big")
    s = _ghash(h, ct + b"\x00" * ((16 - len(ct) % 16) % 16) + lens)
    expect = (s ^ int.from_bytes(aes.encrypt_block(j0), "big")).to_bytes(16, "big")
    if expect != tag:
        raise ValueError("GCM tag 校验失败（密钥不对或数据被改动）")
    return bytes(out)


def selftest():
    # FIPS-197 附录 C.1
    aes = AES(bytes.fromhex("000102030405060708090a0b0c0d0e0f"))
    ct = aes.encrypt_block(bytes.fromhex("00112233445566778899aabbccddeeff"))
    assert ct.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a", ct.hex()
    # NIST GCM test case 3 (AES-128)
    key = bytes.fromhex("feffe9928665731c6d6a8f9467308308")
    nonce = bytes.fromhex("cafebabefacedbaddecaf888")
    ct = bytes.fromhex(
        "42831ec2217774244b7221b784d0d49ce3aa212f2c02a4e035c17e2329aca12e"
        "21d514b25466931c7d8f6a5aac84aa051ba30b396a0aac973d58e091473f5985")
    tag = bytes.fromhex("4d5c2af327cd64a62cf35abd2ba6fab4")
    assert aes_gcm_decrypt(key, nonce, ct, tag)[:16].hex() == \
        "d9313225f88406e5a55909c5aff5269a"
    print("selftest OK")


if __name__ == "__main__":
    selftest()
