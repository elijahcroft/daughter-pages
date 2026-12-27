# daughter-pages

OpenAI's daughter model, byte for byte, in 2,499 proven primes found by volunteers' browsers.

The book is OpenAI's own file for her, exactly as their sampler page loads it: the model description
(2,181 bytes) followed by 638,976 float32 weights. `book.bin` is that file (sha256 in `manifest.json`;
`make_book.py` rebuilds it from OpenAI's page and refuses a copy with a different hash). It is cut into pages
of 1,024 bytes, and page *k* becomes the number

    N = (D · 2^32 + c) · 2^M + 1

where `D` is the byte 01, *k* as two bytes, then the page; `M = bits(D · 2^32) // 2 + 8`; and `c` is an odd
counter. Because `2^M` is larger than the cube root of `N`, one modular power and one quick check prove it prime
(Brillhart–Lehmer–Selfridge, Theorem 5 with m = 1): a base `a` with `a^((N-1)/2) ≡ -1 (mod N)`, and `r² − 8s` not a
perfect square, where `(N-1)/2^M = s·2^(M+1) + r`.

## Claiming a page

Find one at the join page. Its "Claim it on GitHub" button opens an issue titled `Page K` with a body of

    page: K
    c: C

A workflow rebuilds that number from `book.bin`, proves it, adds it to `found.json` with your GitHub name,
replies and closes the issue. The earliest valid claim for a page wins. Nothing else in the issue is read.

## Checking and rebuilding

    pip install gmpy2                         # optional, about ten times faster
    python verify.py book.bin                 # re-proves every page in found.json
    python found_primes.py book.bin > primes.txt
    python rebuild.py primes.txt out/         # her exact file, from the primes alone, checked against OpenAI's hashes

`find.py` is the backstop: it finds pages on one PC, starting from the end of the book.

## Rights

The weights are OpenAI's. No license for them was found; they are reproduced here as published on OpenAI's
sampler page. The scripts and the workflow in this repository are MIT licensed (see LICENSE). The license does not cover
her weights, `book.bin` or the page data in `found.json`.
