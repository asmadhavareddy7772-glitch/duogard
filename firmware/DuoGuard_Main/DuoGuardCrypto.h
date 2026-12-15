#ifndef DUOGUARD_CRYPTO_H
#define DUOGUARD_CRYPTO_H

#include <Arduino.h>

namespace DuoGuardCrypto {

static inline uint32_t rotr32(uint32_t x, uint8_t n) {
  return (x >> n) | (x << (32 - n));
}

class Sha256 {
public:
  Sha256() { reset(); }

  void reset() {
    _state[0] = 0x6a09e667UL;
    _state[1] = 0xbb67ae85UL;
    _state[2] = 0x3c6ef372UL;
    _state[3] = 0xa54ff53aUL;
    _state[4] = 0x510e527fUL;
    _state[5] = 0x9b05688cUL;
    _state[6] = 0x1f83d9abUL;
    _state[7] = 0x5be0cd19UL;
    _bitlen = 0;
    _datalen = 0;
  }

  void update(const uint8_t *data, size_t len) {
    for (size_t i = 0; i < len; i++) {
      _data[_datalen++] = data[i];
      if (_datalen == 64) {
        transform();
        _bitlen += 512;
        _datalen = 0;
      }
    }
  }

  void final(uint8_t hash[32]) {
    size_t i = _datalen;
    if (_datalen < 56) {
      _data[i++] = 0x80;
      while (i < 56) _data[i++] = 0x00;
    } else {
      _data[i++] = 0x80;
      while (i < 64) _data[i++] = 0x00;
      transform();
      memset(_data, 0, 56);
    }

    _bitlen += (uint64_t)_datalen * 8ULL;
    _data[63] = (uint8_t)(_bitlen);
    _data[62] = (uint8_t)(_bitlen >> 8);
    _data[61] = (uint8_t)(_bitlen >> 16);
    _data[60] = (uint8_t)(_bitlen >> 24);
    _data[59] = (uint8_t)(_bitlen >> 32);
    _data[58] = (uint8_t)(_bitlen >> 40);
    _data[57] = (uint8_t)(_bitlen >> 48);
    _data[56] = (uint8_t)(_bitlen >> 56);
    transform();

    for (i = 0; i < 8; i++) {
      hash[i * 4 + 0] = (uint8_t)((_state[i] >> 24) & 0xFF);
      hash[i * 4 + 1] = (uint8_t)((_state[i] >> 16) & 0xFF);
      hash[i * 4 + 2] = (uint8_t)((_state[i] >> 8) & 0xFF);
      hash[i * 4 + 3] = (uint8_t)(_state[i] & 0xFF);
    }
  }

private:
  uint8_t _data[64];
  size_t _datalen;
  uint64_t _bitlen;
  uint32_t _state[8];

  void transform() {
    static const uint32_t k[64] = {
      0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
      0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
      0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
      0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
      0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
      0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
      0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
      0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
    };

    uint32_t m[64];
    for (int i = 0, j = 0; i < 16; i++, j += 4) {
      m[i] = ((uint32_t)_data[j] << 24) | ((uint32_t)_data[j + 1] << 16) |
             ((uint32_t)_data[j + 2] << 8) | ((uint32_t)_data[j + 3]);
    }
    for (int i = 16; i < 64; i++) {
      uint32_t s0 = rotr32(m[i - 15], 7) ^ rotr32(m[i - 15], 18) ^ (m[i - 15] >> 3);
      uint32_t s1 = rotr32(m[i - 2], 17) ^ rotr32(m[i - 2], 19) ^ (m[i - 2] >> 10);
      m[i] = m[i - 16] + s0 + m[i - 7] + s1;
    }

    uint32_t a = _state[0], b = _state[1], c = _state[2], d = _state[3];
    uint32_t e = _state[4], f = _state[5], g = _state[6], h = _state[7];

    for (int i = 0; i < 64; i++) {
      uint32_t S1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
      uint32_t ch = (e & f) ^ ((~e) & g);
      uint32_t temp1 = h + S1 + ch + k[i] + m[i];
      uint32_t S0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
      uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
      uint32_t temp2 = S0 + maj;

      h = g; g = f; f = e; e = d + temp1;
      d = c; c = b; b = a; a = temp1 + temp2;
    }

    _state[0] += a; _state[1] += b; _state[2] += c; _state[3] += d;
    _state[4] += e; _state[5] += f; _state[6] += g; _state[7] += h;
  }
};

inline String computeHmacSha256Hex(const String &secret, const String &message) {
  uint8_t keyBlock[64];
  memset(keyBlock, 0, sizeof(keyBlock));

  if (secret.length() > 64) {
    Sha256 sha;
    sha.update((const uint8_t *)secret.c_str(), secret.length());
    sha.final(keyBlock);
  } else {
    memcpy(keyBlock, secret.c_str(), secret.length());
  }

  uint8_t ipad[64], opad[64];
  for (int i = 0; i < 64; i++) {
    ipad[i] = keyBlock[i] ^ 0x36;
    opad[i] = keyBlock[i] ^ 0x5C;
  }

  uint8_t innerHash[32];
  Sha256 inner;
  inner.update(ipad, 64);
  inner.update((const uint8_t *)message.c_str(), message.length());
  inner.final(innerHash);

  uint8_t finalHash[32];
  Sha256 outer;
  outer.update(opad, 64);
  outer.update(innerHash, 32);
  outer.final(finalHash);

  static const char hexDigits[] = "0123456789abcdef";
  String out;
  out.reserve(64);
  for (int i = 0; i < 32; i++) {
    out += hexDigits[(finalHash[i] >> 4) & 0x0F];
    out += hexDigits[finalHash[i] & 0x0F];
  }
  return out;
}

inline String generateNonce() {
  uint32_t r1 = *(volatile uint32_t *)0x3FF20E44;
  uint32_t r2 = *(volatile uint32_t *)0x3FF20E44;
  char buf[36];
  snprintf(buf, sizeof(buf), "%08lx%08lx%08lx",
           (unsigned long)millis(), (unsigned long)r1, (unsigned long)r2);
  return String(buf);
}

} // namespace DuoGuardCrypto

#endif

