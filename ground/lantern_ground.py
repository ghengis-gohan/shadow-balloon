#!/usr/bin/env python3
"""Shadow Lantern ground station: display only, no model.

Shows the threat level the node sent and how it arrived (Kafka, HTTP or XBee).
In demo mode it also picks the picture: a random frame from the Airborne
Object Tracking (AOT) S3 bucket, or a local folder, which the node fetches
and scores.

  pip install boto3 pyserial          (+ kafka-python if you use --kafka)
  python3 lantern_ground.py --host 0.0.0.0 --port 8080
"""
import argparse
import json
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from lantern_proto import LEVELS, LINES, MAGIC, PACKET_LEN, unpack

BUCKET = "airborne-obj-detection-challenge-training"
IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
TOPIC = "lantern.determinations"


class S3Frames:
    """Random frames from the public AOT bucket, anonymous access."""

    def __init__(self, part, prefix):
        import boto3
        from botocore import UNSIGNED
        from botocore.config import Config

        self.s3 = boto3.client("s3", region_name="us-east-1",
                               config=Config(signature_version=UNSIGNED))
        self.root, self.flights = f"{prefix}{part}/Images/", []

    def random(self):
        if not self.flights:
            pages = self.s3.get_paginator("list_objects_v2").paginate(
                Bucket=BUCKET, Prefix=self.root, Delimiter="/")
            self.flights = [p["Prefix"] for pg in pages
                            for p in pg.get("CommonPrefixes", [])]
            if not self.flights:
                raise RuntimeError(f"No flights under s3://{BUCKET}/{self.root} "
                                   "- check --part / --prefix")
        keys = [o["Key"] for o in self.s3.list_objects_v2(
            Bucket=BUCKET, Prefix=random.choice(self.flights)).get("Contents", [])
            if o["Key"].lower().endswith(".png")]
        key = random.choice(keys)
        return key, self.s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()


class FolderFrames:
    """Random frames from any local folder (disconnected demo)."""

    def __init__(self, root):
        self.paths = [p for p in Path(root).rglob("*") if p.suffix.lower() in IMG_EXT]
        if not self.paths:
            raise SystemExit(f"No images under {root}")

    def random(self):
        p = random.choice(self.paths)
        return str(p), p.read_bytes()


class State:
    def __init__(self, classes):
        self.lock = threading.Lock()
        self.frame = {"id": None, "source": None, "raw": b"", "view": b""}
        self.det, self.det_at, self.classes = None, 0.0, classes

    def new_frame(self, source, raw):
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        w = min(1100, img.shape[1])
        view = cv2.resize(img, (w, int(img.shape[0] * w / img.shape[1])))
        ok, jpg = cv2.imencode(".jpg", view, [cv2.IMWRITE_JPEG_QUALITY, 82])
        with self.lock:
            fid = ((self.frame["id"] or 0) % 0xFFFF) + 1     # fits the packet's 16 bits
            self.frame = {"id": fid, "source": source, "raw": raw, "view": jpg.tobytes()}
        return fid

    def ingest(self, msg, link):
        with self.lock:
            if msg.get("classes"):
                self.classes = msg["classes"]
            msg["link"] = link
            self.det, self.det_at = msg, time.time()

    def snapshot(self):
        with self.lock:
            return {"frame": {"id": self.frame["id"], "source": self.frame["source"]},
                    "det": self.det, "age": round(time.time() - self.det_at, 1),
                    "levels": LEVELS, "lines": LINES}


def xbee_reader(state, port, baud):
    """Find 17-byte packets in the serial stream; drop anything with a bad CRC."""
    import serial  # pyserial

    ser, buf = serial.Serial(port, baud, timeout=1), b""
    while True:
        buf += ser.read(64)
        while len(buf) >= PACKET_LEN:
            i = buf.find(bytes([MAGIC]))
            if i < 0:
                buf = b""
                break
            buf = buf[i:]
            if len(buf) < PACKET_LEN:
                break
            msg = unpack(buf[:PACKET_LEN], state.classes)
            if msg:
                state.ingest(msg, "xbee")
                buf = buf[PACKET_LEN:]
            else:
                buf = buf[1:]               # false start byte, resync


def kafka_reader(state, broker):
    from kafka import KafkaConsumer

    while True:
        try:
            for rec in KafkaConsumer(TOPIC, bootstrap_servers=broker,
                                     auto_offset_reset="latest"):
                state.ingest(json.loads(rec.value), "kafka")
        except Exception as e:
            print(f"kafka: {type(e).__name__}: {e}; retrying in 5 s")
            time.sleep(5)


def make_handler(state, frames):
    page = Path(__file__).with_name("lantern_ground.html").read_bytes()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, "application/json", json.dumps(obj).encode())

        def do_GET(self):
            path = urlparse(self.path).path
            try:
                if path.endswith("/api/next"):
                    self._json({"id": state.new_frame(*frames.random())})
                elif path.endswith("/api/frame"):
                    self._json({"id": state.frame["id"]})
                elif path.endswith("/api/frame.img"):
                    self._send(200, "application/octet-stream", state.frame["raw"])
                elif path.endswith("/api/view.jpg"):
                    self._send(200, "image/jpeg", state.frame["view"])
                elif path.endswith("/api/state"):
                    self._json(state.snapshot())
                else:
                    self._send(200, "text/html; charset=utf-8", page)
            except Exception as e:
                self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        def do_POST(self):
            if urlparse(self.path).path.endswith("/api/ingest"):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                msg = json.loads(body)
                state.ingest(msg, msg.get("link", "http"))
                self._json({"ok": True})
            else:
                self._json({"error": "not found"}, 404)

    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1",
                    help="use 0.0.0.0 so the Jetson can reach this machine")
    ap.add_argument("--part", default="part1")
    ap.add_argument("--prefix", default="", help="extra S3 key prefix, e.g. data/")
    ap.add_argument("--image-dir", help="use a local folder instead of S3")
    ap.add_argument("--xbee-port", help="XBee serial device, e.g. /dev/ttyUSB0")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--kafka", help="broker host:port to consume determinations from")
    ap.add_argument("--reference", default="lantern_reference.npz",
                    help="only read for class names, so XBee packets can be labelled")
    args = ap.parse_args()

    classes = []
    if Path(args.reference).exists():
        classes = [str(c) for c in np.load(args.reference)["classes"]]
    state = State(classes)
    frames = FolderFrames(args.image_dir) if args.image_dir else S3Frames(args.part, args.prefix)
    if args.xbee_port:
        threading.Thread(target=xbee_reader, args=(state, args.xbee_port, args.baud),
                         daemon=True).start()
    if args.kafka:
        threading.Thread(target=kafka_reader, args=(state, args.kafka), daemon=True).start()

    srv = ThreadingHTTPServer((args.host, args.port), make_handler(state, frames))
    print(f"Ground station on http://{args.host}:{args.port}/  "
          f"xbee={args.xbee_port or 'off'} kafka={args.kafka or 'off'}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
