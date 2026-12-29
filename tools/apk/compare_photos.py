#!/usr/bin/env python3
"""Compare this camera's photos with the stock camera's, of the same scenes.

    python3 tools/apk/compare_photos.py ours.jpg stock.jpg [ours2.jpg stock2.jpg ...]

Needs `pip install numpy opencv-python-headless`. The phone should lie still between the two photos. The stock
photo is laid over ours, so small shifts don't matter; with fewer than about 300 matching points the scenes
differ too much and the numbers mean little.

    detail   contrast of small things, stock divided by ours, from the finest (1 pixel) to coarser ones (2, 4, 8,
             16): 1 is equal, 1.2 means that ours is too soft there. Below "same" 0.8 it is mostly noise.
    tones    our brightness -> the stock camera's, 0 to 255
    noise    in the evenest places, for dark, middle and bright ones: ours / stock
    chroma   mean difference of the colours (Cr, Cb), stock minus ours
"""

import sys

import cv2
import numpy as np

BANDS = 5
SMALL = 16


def load(path):
    picture = cv2.imread(path, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    if picture is None:
        sys.exit(f"can't read {path}")
    return cv2.cvtColor(picture, cv2.COLOR_BGR2YCrCb)


def register(ours, stock):
    """(the stock photo in the place of ours, where both have something, number of matching points)"""
    def points(y):
        half = cv2.resize(y, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        return cv2.SIFT_create(6000).detectAndCompute(cv2.createCLAHE(3).apply(half), None)

    (ka, da), (kb, db) = points(ours[..., 0]), points(stock[..., 0])
    pairs = [m for m, other in cv2.BFMatcher().knnMatch(db, da, k=2) if m.distance < 0.75 * other.distance]
    if len(pairs) < 20:
        return None
    where = [np.float32([k[i].pt for i in at]) * 2 + 0.5
             for k, at in ((kb, [m.queryIdx for m in pairs]), (ka, [m.trainIdx for m in pairs]))]
    change, good = cv2.findHomography(*where, cv2.RANSAC, 4)
    size = ours.shape[1::-1]
    both = cv2.warpPerspective(np.full(stock.shape[:2], 255, np.uint8), change, size)
    return cv2.warpPerspective(stock, change, size, flags=cv2.INTER_CUBIC), cv2.erode(both, np.ones((65, 65))) > 0, int(good.sum())


def bands(y):
    y = y.astype(np.float32)
    for _ in range(BANDS):
        low = cv2.GaussianBlur(y, (0, 0), 1)
        yield y - low
        y = cv2.resize(low, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


def shrunk(mask, shape):
    return cv2.resize(mask.astype(np.uint8), shape[::-1], interpolation=cv2.INTER_NEAREST) > 0


def noise(y, size=32):
    y = y.astype(np.float32)
    h, w = (n // size * size for n in y.shape)
    blocks = [v[:h, :w].reshape(h // size, size, w // size, size).mean((1, 3)) for v in (y, (y - cv2.GaussianBlur(y, (0, 0), 3)) ** 2)]
    for low, high in ((10, 60), (60, 140), (140, 235)):
        here = np.sqrt(blocks[1][(blocks[0] >= low) & (blocks[0] < high)])
        yield float(np.percentile(here, 10)) if here.size > 200 else float('nan')


def compare(name_ours, name_stock):
    ours, stock = load(name_ours), load(name_stock)
    found = register(ours, stock)
    print(f'{name_ours} | {name_stock}')
    if not found:
        print('  different scenes')
        return
    placed, both, count = found
    print(f'  matching points {count}')
    for i, (a, b) in enumerate(zip(bands(ours[..., 0]), bands(placed[..., 0]))):
        here = shrunk(both, a.shape)
        a, b = a[here], b[here]
        same = float((a * b).mean() / np.sqrt((a**2).mean() * (b**2).mean()))
        print(f'  detail {2**i:2d} px: {float(np.sqrt((b**2).mean() / (a**2).mean())):.2f} (same {same:.2f})')
    a, b = (cv2.resize(v.astype(np.float32), None, fx=1 / SMALL, fy=1 / SMALL, interpolation=cv2.INTER_AREA) for v in (ours, placed))
    here = shrunk(both, a.shape[:2])
    a, b = a[here], b[here]
    steps = [(k, (a[:, 0] >= k) & (a[:, 0] < k + 32)) for k in range(0, 256, 32)]
    print('  tones', ', '.join(f'{k + 16}: {np.median(b[s, 0] - a[s, 0]) + k + 16:.0f}' for k, s in steps if s.sum() > 40))
    print('  noise', ', '.join(f'{x:.2f} / {y:.2f}' for x, y in zip(noise(ours[..., 0]), noise(stock[..., 0]))))
    print(f'  chroma {(b - a)[:, 1].mean():+.1f} {(b - a)[:, 2].mean():+.1f}')


if __name__ == '__main__':
    if len(sys.argv) < 3 or not len(sys.argv) % 2:
        sys.exit(__doc__)
    for pair in zip(sys.argv[1::2], sys.argv[2::2]):
        compare(*pair)
