"""Shared pieces for the Shadow Lantern unknown-object detector.

Imported by the OpenShift AI notebook (to build the reference bank) and by
lantern_fusion.py on the Jetson (to score live frames). Keeping one copy
means preprocessing and scoring are identical in both places.
"""
from pathlib import Path

import cv2
import numpy as np

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

# ImageNet mean/std: the normalisation DINOv2 was trained with.
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def preprocess(bgr):
    """OpenCV BGR uint8 image -> (3, 224, 224) float32.

    Resize short side to 256, centre-crop 224, scale, normalise.
    """
    h, w = bgr.shape[:2]
    s = 256.0 / min(h, w)
    new_w, new_h = max(256, round(w * s)), max(256, round(h * s))
    img = cv2.resize(bgr, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
    y, x = (new_h - 224) // 2, (new_w - 224) // 2
    img = img[y:y + 224, x:x + 224]
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    img = (img - MEAN) / STD
    return np.ascontiguousarray(img.transpose(2, 0, 1))


def list_images(root):
    """Find every image under root, any depth.

    Label = the first subfolder under root (photos/known/cat/x.jpg -> "cat").
    A flat folder of images gets the folder's own name as its single label.
    """
    root = Path(root)
    paths, labels = [], []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in IMG_EXT:
            rel = p.relative_to(root)
            labels.append(rel.parts[0] if len(rel.parts) > 1 else root.name)
            paths.append(p)
    if not paths:
        raise ValueError(f"No images found under {root}")
    return paths, labels


def l2norm(x):
    """Scale each row to length 1 so a dot product is cosine similarity."""
    return x / np.linalg.norm(x, axis=-1, keepdims=True)


def knn_score(emb, bank, k=5):
    """Anomaly score for each row of emb against the reference bank.

    Score = 1 - mean cosine similarity to the k nearest reference images.
    Near 0 means "looks like something I know"; higher means stranger.
    Returns (scores, index of the single nearest reference image).
    """
    sims = emb @ bank.T
    k = min(k, bank.shape[0])
    topk = np.sort(sims, axis=1)[:, -k:]
    return 1.0 - topk.mean(axis=1), sims.argmax(axis=1)


class TorchEmbedder:
    """Workbench side: DINOv2 through PyTorch + transformers."""

    def __init__(self, model_dir):
        import torch
        from transformers import AutoModel

        self._torch = torch
        self.model = AutoModel.from_pretrained(model_dir).eval()

    def __call__(self, batch):
        with self._torch.no_grad():
            out = self.model(pixel_values=self._torch.from_numpy(batch))
        return l2norm(out.pooler_output.numpy())


class OnnxEmbedder:
    """Jetson side: the same model through ONNX Runtime, no torch needed."""

    def __init__(self, onnx_path):
        import onnxruntime as ort

        self.sess = ort.InferenceSession(
            str(onnx_path), providers=["CPUExecutionProvider"]
        )

    def __call__(self, batch):
        return l2norm(self.sess.run(None, {"pixel_values": batch})[0])


def embed_paths(embedder, paths, batch_size=16):
    """Embed a list of image files. Returns (N, 384) float32, L2-normalised."""
    out = []
    for i in range(0, len(paths), batch_size):
        frames = []
        for p in paths[i:i + batch_size]:
            img = cv2.imread(str(p))
            if img is None:
                raise ValueError(f"Could not read image: {p}")
            frames.append(preprocess(img))
        out.append(embedder(np.stack(frames)))
    return np.concatenate(out).astype(np.float32)

