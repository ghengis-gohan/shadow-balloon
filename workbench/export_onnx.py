#!/usr/bin/env python3
"""Export DINOv2-small to dinov2_small.onnx for the Shadow Lantern node.

Pulls the model from Hugging Face (or uses a local copy), exports the pooled
embedding to ONNX, then proves the ONNX file agrees with PyTorch before you
ship it. The reference bank is a separate step (build_bank_from_aot.py).

    pip install torch transformers huggingface_hub onnx onnxruntime opencv-python-headless
    python3 export_onnx.py                       # download, export, verify
    python3 export_onnx.py --photos photos/known # verify on real photos too
    python3 export_onnx.py --model-dir models/dinov2-small --offline

Needs lantern_ood.py beside it.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
import torch

from lantern_ood import OnnxEmbedder, TorchEmbedder, embed_paths, list_images

REPO = "facebook/dinov2-small"          # public, Apache-2.0, about 88 MB
FILES = ["config.json", "model.safetensors"]   # all this pipeline reads; it does
                                               # its own image preprocessing


class Pooled(torch.nn.Module):
    """Return only the pooled embedding, so the ONNX file has one output."""

    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, pixel_values):
        return self.m(pixel_values=pixel_values).pooler_output


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-dir", default="models/dinov2-small")
    ap.add_argument("--offline", action="store_true",
                    help="do not contact Hugging Face; --model-dir must already hold the files")
    ap.add_argument("--out", default="dinov2_small.onnx")
    ap.add_argument("--photos", help="optional folder of photos for an extra agreement check")
    ap.add_argument("--min-agreement", type=float, default=0.999)
    args = ap.parse_args()

    model_dir = Path(args.model_dir)
    if args.offline:
        missing = [f for f in FILES if not (model_dir / f).exists()]
        if missing:
            sys.exit(f"--offline, but {model_dir} is missing: {', '.join(missing)}")
    else:
        from huggingface_hub import snapshot_download
        snapshot_download(REPO, local_dir=str(model_dir), allow_patterns=FILES)
    print(f"model: {model_dir}")

    embed = TorchEmbedder(str(model_dir))
    torch.onnx.export(
        Pooled(embed.model), torch.zeros(1, 3, 224, 224), args.out,
        input_names=["pixel_values"], output_names=["embedding"],
        dynamic_axes={"pixel_values": {0: "batch"}, "embedding": {0: "batch"}},
        opset_version=17,
        dynamo=False,       # older exporter: no extra packages needed
    )
    size_mb = Path(args.out).stat().st_size / 1e6
    print(f"wrote {args.out} ({size_mb:.0f} MB)")

    # Check 1: random inputs, batch of 4 (also proves the batch axis is dynamic).
    onnx_embed = OnnxEmbedder(args.out)
    x = np.random.default_rng(0).normal(size=(4, 3, 224, 224)).astype(np.float32)
    worst = float((embed(x) * onnx_embed(x)).sum(axis=1).min())
    print(f"agreement on random input: {worst:.6f}")

    # Check 2 (optional): real photos through the full preprocessing path.
    if args.photos:
        paths, _ = list_images(args.photos)
        paths = paths[:16]
        real = float((embed_paths(embed, paths) *
                      embed_paths(onnx_embed, paths)).sum(axis=1).min())
        print(f"agreement on {len(paths)} photos:  {real:.6f}")
        worst = min(worst, real)

    if worst < args.min_agreement:
        Path(args.out).unlink()
        sys.exit(f"FAILED: agreement {worst:.6f} is below {args.min_agreement}. "
                 f"{args.out} deleted so it cannot be shipped.")
    print("OK: ONNX matches PyTorch.")


if __name__ == "__main__":
    main()
