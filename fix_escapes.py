"""Remove duplicated JS blocks from page.evaluate raw strings.

The previous repair script accidentally duplicated the JS body inside each
evaluate block (pattern: `}() => {` appears in the middle). This script cuts
each raw-string block at the first `}() => {` occurrence, keeping only the
first complete copy of the arrow function.
"""
import re

FILES = [
    "scrapers/noon.py",
    "scrapers/lulu.py",
    "scrapers/choithrams.py",
    "scrapers/spinneys.py",
    "scrapers/elgrocer.py",
    "scrapers/talabat.py",
]


def process(src: str) -> str:
    out = []
    i = 0
    marker = 'page.evaluate(r"""'
    while True:
        start = src.find(marker, i)
        if start == -1:
            out.append(src[i:])
            break
        out.append(src[i : start + len(marker)])
        body_start = start + len(marker)
        end = src.find('"""', body_start)
        if end == -1:
            out.append(src[body_start:])
            break
        block = src[body_start:end]
        # Duplication looks like:  ... }() => { <second copy> ...
        dup = block.find("}() => {")
        if dup != -1:
            block = block[: dup + 1]  # keep up to and including the closing brace
            print(f"  removed duplicate at char {dup}")
        out.append(block)
        out.append('"""')
        i = end + 3
    return "".join(out)


for path in FILES:
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    new_src = process(src)
    if new_src != src:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new_src)
        print(f"fixed {path}")
    else:
        print(f"no changes in {path}")
