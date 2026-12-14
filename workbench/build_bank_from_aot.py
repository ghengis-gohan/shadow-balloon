#!/usr/bin/env python3
"""Build the Shadow Lantern reference bank from the Airborne Object Tracking
(AOT) dataset instead of a local photo folder.

Streams straight from the public S3 bucket (no AWS account), or from a local
copy made with `aws s3 sync --no-sign-request`. Only the sampled frames are
downloaded, never the whole 5.9M-image set.

Bank classes written to the .npz:
    background  - whole frames with no airborne object  ("normal state")
    <class>     - crops around labelled objects, e.g. airplane, bird, balloon

Needs lantern_ood.py beside it, plus: pip install boto3
"""
import argparse
import json
import random
import re
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from lantern_ood import TorchEmbedder, preprocess

BUCKET = "airborne-obj-detection-challenge-training"


class S3Fetcher:
    """Anonymous reads from the public bucket."""

    def __init__(self, prefix):
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config

        self.s3 = boto3.client("s3", region_name="us-east-1",
                               config=Config(signature_version=UNSIGNED))
        self.prefix = prefix

    def get(self, key):
        return self.s3.get_object(Bucket=BUCKET, Key=self.prefix + key)["Body"].read()


class LocalFetcher:
    """Same layout, read from a synced local copy."""

    def __init__(self, root):
        self.root = Path(root)

    def get(self, key):
        return (self.root / key).read_bytes()


def index_frames(groundtruth):
    """Split frames into empty ones and ones holding labelled objects.

    Returns (empty_keys, objects) where objects[class] = [(frame_key, bb), ...].
    Class comes from the entity id with its trailing number removed
    ("Airplane1" -> "airplane").
    """
    boxes = defaultdict(list)
    for sample in groundtruth["samples"].values():
        for e in sample["entities"]:
            key = (e["flight_id"], e["img_name"])
            if "bb" in e and "id" in e:
                boxes[key].append((re.sub(r"\d+$", "", e["id"]).lower(), e["bb"]))
            else:
                boxes.setdefault(key, [])
    empty = [k for k, v in boxes.items() if not v]
    objects = defaultdict(list)
    for k, v in boxes.items():
        for cls, bb in v:
            objects[cls].append((k, bb))
    return empty, objects


def crop_object(img, bb, order, context):
    """Square crop centred on the box, `context` times its longest side."""
    a, b, w, h = bb
    left, top = (a, b) if order == "ltwh" else (b, a)
    cx, cy = left + w / 2, top + h / 2
    half = max(32, context * max(w, h) / 2)
    H, W = img.shape[:2]
    x0, x1 = int(max(0, cx - half)), int(min(W, cx + half))
    y0, y1 = int(max(0, cy - half)), int(min(H, cy + half))
    return img[y0:y1, x0:x1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", default="part1", help="part1, part2 or part3")
    ap.add_argument("--prefix", default="", help="extra key prefix, e.g. data/")
    ap.add_argument("--local-root", help="read a synced local copy instead of S3")
    ap.add_argument("--model-dir", default="facebook/dinov2-small")
    ap.add_argument("--n-background", type=int, default=300)
    ap.add_argument("--n-per-class", type=int, default=150)
    ap.add_argument("--min-px", type=float, default=20,
                    help="skip objects smaller than this; tiny dots embed as sky")
    ap.add_argument("--context", type=float, default=2.5)
    ap.add_argument("--bb-order", choices=["ltwh", "tlwh"], default="ltwh")
    ap.add_argument("--out", default="lantern_reference.npz")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    fetch = LocalFetcher(args.local_root) if args.local_root else S3Fetcher(args.prefix)
    base = f"{args.part}/"
    print("reading groundtruth.json (large, be patient)...")
    gt = json.loads(fetch.get(base + "ImageSets/groundtruth.json"))
    empty, objects = index_frames(gt)
    print(f"{len(empty)} empty frames; objects: "
          f"{ {c: len(v) for c, v in objects.items()} }")

    def load(key):
        flight, name = key
        if not name.endswith(".png"):
            name += ".png"
        buf = np.frombuffer(fetch.get(f"{base}Images/{flight}/{name}"), np.uint8)
        return cv2.imdecode(buf, cv2.IMREAD_COLOR)   # grayscale PNG -> 3 channels

    tensors, names = [], []
    for key in rng.sample(empty, min(args.n_background, len(empty))):
        tensors.append(preprocess(load(key)))
        names.append("background")
    for cls, items in sorted(objects.items()):
        big = [(k, bb) for k, bb in items if max(bb[2], bb[3]) >= args.min_px]
        for key, bb in rng.sample(big, min(args.n_per_class, len(big))):
            tensors.append(preprocess(crop_object(load(key), bb,
                                                  args.bb_order, args.context)))
            names.append(cls)
        print(f"{cls}: kept {min(args.n_per_class, len(big))} of {len(big)} "
              f"objects >= {args.min_px}px")

    embed = TorchEmbedder(args.model_dir)
    bank = np.concatenate([embed(np.stack(tensors[i:i + 16]))
                           for i in range(0, len(tensors), 16)]).astype(np.float32)

    classes = ["background"] + sorted(set(names) - {"background"})
    labels = np.array([classes.index(n) for n in names])

    sims = bank @ bank.T                      # leave-one-out threshold, as before
    np.fill_diagonal(sims, -1.0)
    k = min(5, len(bank) - 1)
    loo = 1.0 - np.sort(sims, axis=1)[:, -k:].mean(axis=1)
    threshold = float(np.percentile(loo, 99))

    np.savez(args.out, bank=bank, labels=labels,
             classes=np.array(classes), threshold=threshold)
    print(f"saved {args.out}: {bank.shape[0]} embeddings, classes={classes}, "
          f"threshold={threshold:.3f}")


if __name__ == "__main__":
    main()

