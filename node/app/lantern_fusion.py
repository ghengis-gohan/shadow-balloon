#!/usr/bin/env python3
"""Shadow Lantern node: camera (or demo frame) + spectrometer -> threat level.

Runs on the Jetson. Every determination goes to lantern_comms.py on UDP
127.0.0.1:5006; this program never touches Kafka or the radio.

  live mode  frames come from the USB camera
  demo mode  frames are fetched from the ground station, so the node scores
             the same picture the audience is looking at

Spectro input: one JSON datagram per detection on UDP 127.0.0.1:5005,
e.g. {"line": "Na", "nm": 589}

Levels:  0 NON-THREAT       nothing in view, or only benign classes (bird)
         1 POSSIBLE THREAT  any other object, including "unknown"
         2 PROBABLE THREAT  level 1 + a watched spectral line inside --window
"""
import argparse
import json
import socket
import time
import urllib.request
from collections import Counter

import cv2
import numpy as np

from lantern_ood import OnnxEmbedder, knn_score, preprocess
from lantern_proto import settings


def tile_boxes(h, w, rows, cols):
    ys = np.linspace(0, h, rows + 1).astype(int)
    xs = np.linspace(0, w, cols + 1).astype(int)
    return [(r, c, xs[c], ys[r], xs[c + 1], ys[r + 1])
            for r in range(rows) for c in range(cols)]


class Scorer:
    def __init__(self, reference, onnx_path, rows, cols):
        ref = np.load(reference)
        self.bank, self.labels = ref["bank"], ref["labels"]
        self.classes = [str(c) for c in ref["classes"]]
        self.threshold = float(ref["threshold"])
        self.rows, self.cols = rows, cols
        self.embed = OnnxEmbedder(onnx_path)

    def score(self, img, benign):
        """Tag every tile; return the frame's headline tag and threat flag."""
        boxes = tile_boxes(*img.shape[:2], self.rows, self.cols)
        batch = np.stack([preprocess(img[y0:y1, x0:x1]) for _, _, x0, y0, x1, y1 in boxes])
        scores, nn = knn_score(self.embed(batch), self.bank)
        flagged = []
        for (r, c, *_), s, n in zip(boxes, scores, nn):
            cls = self.classes[int(self.labels[n])]
            if s > self.threshold:
                flagged.append([r, c, "unknown"])
            elif cls != "background":
                flagged.append([r, c, cls])
        threats = [t for _, _, t in flagged if t not in benign]
        if threats:
            tag = "unknown" if "unknown" in threats else Counter(threats).most_common(1)[0][0]
        elif flagged:
            tag = Counter(t for _, _, t in flagged).most_common(1)[0][0]
        else:
            tag = "none"
        return {"threat": bool(threats), "tag": tag, "flagged": flagged,
                "score": round(float(scores.max()), 3)}


def drain_spectro(sock):
    """Read every waiting datagram; return the newest (time, line, nm) or None."""
    hit = None
    while True:
        try:
            data, _ = sock.recvfrom(1024)
        except BlockingIOError:
            return hit
        try:
            msg = json.loads(data)
            hit = (time.time(), str(msg.get("line", "?")), msg.get("nm", 0))
        except ValueError:
            continue


def demo_frame(url, current_id):
    """Ask the ground station which frame is on screen; fetch it if it is new."""
    with urllib.request.urlopen(f"{url}/api/frame", timeout=2) as r:
        fid = json.load(r)["id"]
    if fid == current_id or fid is None:
        return fid, None
    with urllib.request.urlopen(f"{url}/api/frame.img?id={fid}", timeout=10) as r:
        img = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)
    return fid, img


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="dinov2_small.onnx")
    ap.add_argument("--reference", default="lantern_reference.npz")
    ap.add_argument("--camera", default="0", help="index or /dev/videoN")
    ap.add_argument("--grid", default="4x5", help="rows x cols of tiles scored")
    ap.add_argument("--spectro-port", type=int, default=5005)
    ap.add_argument("--out-port", type=int, default=5006)
    ap.add_argument("--window", type=float, default=3.0,
                    help="seconds a spectro hit stays paired with the view")
    ap.add_argument("--streak", type=int, default=3,
                    help="live mode: consecutive threat frames before it counts")
    ap.add_argument("--heartbeat", type=float, default=1.0,
                    help="seconds between repeats of an unchanged determination")
    args = ap.parse_args()

    rows, cols = (int(v) for v in args.grid.lower().split("x"))
    scorer = Scorer(args.reference, args.model, rows, cols)

    spec_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    spec_sock.bind(("127.0.0.1", args.spectro_port))
    spec_sock.setblocking(False)
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    cam, mode = None, None
    result, frame_id, streak = None, None, 0
    last_spec, last_key, last_emit = None, None, 0.0
    print(f"classes={scorer.classes} threshold={scorer.threshold:.3f} grid={rows}x{cols}")

    while True:
        cfg = settings()
        benign = {s for s in cfg["LANTERN_BENIGN"].split(",") if s}
        watch = {s for s in cfg["LANTERN_WATCH"].split(",") if s}

        if cfg["LANTERN_MODE"] != mode:                 # mode was switched
            mode = cfg["LANTERN_MODE"]
            result, frame_id, streak = None, None, 0
            if cam is not None:
                cam.release()
                cam = None
            print(f"mode -> {mode}")

        try:
            if mode == "demo":
                fid, img = demo_frame(cfg["LANTERN_GROUND_URL"].rstrip("/"), frame_id)
                if img is not None:
                    frame_id, result = fid, scorer.score(img, benign)
                else:
                    time.sleep(0.25)
            else:
                if cam is None:
                    cam_id = int(args.camera) if args.camera.isdigit() else args.camera
                    cam = cv2.VideoCapture(cam_id, cv2.CAP_V4L2)
                    cam.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # newest view, not a backlog
                ok, frame = cam.read()
                if not ok:
                    raise OSError(f"no frame from camera {args.camera}")
                r = scorer.score(frame, benign)
                streak = streak + 1 if r["threat"] else 0
                r["threat"] = streak >= args.streak     # ignore one-frame glitches
                result, frame_id = r, ((frame_id or 0) + 1) & 0xFFFF
        except Exception as e:
            print(f"frame source: {type(e).__name__}: {e}")
            time.sleep(1.0)
            continue

        hit = drain_spectro(spec_sock)
        if hit:
            last_spec = hit
        if result is None:
            continue

        now = time.time()
        spec = {"line": None, "nm": None, "indicator": False}
        if last_spec and now - last_spec[0] <= args.window:
            spec = {"line": last_spec[1], "nm": last_spec[2],
                    "indicator": last_spec[1] in watch}
        level = 0 if not result["threat"] else 2 if spec["indicator"] else 1

        key = (level, frame_id if mode == "demo" else None, spec["line"], result["tag"])
        if key != last_key or now - last_emit >= args.heartbeat:
            msg = {"ts": round(now, 2), "level": level, "mode": mode,
                   "tag": result["tag"], "score": result["score"],
                   "threshold": round(scorer.threshold, 3), "frame_id": frame_id,
                   "grid": [rows, cols], "flagged": result["flagged"],
                   "spectro": spec, "classes": scorer.classes}
            out.sendto(json.dumps(msg).encode(), ("127.0.0.1", args.out_port))
            if key != last_key:
                print(f"level={level} tag={result['tag']} spectro={spec['line']} "
                      f"frame={frame_id} mode={mode}")
            last_key, last_emit = key, now


if __name__ == "__main__":
    main()
