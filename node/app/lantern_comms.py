#!/usr/bin/env python3
"""Shadow Lantern node comms: deliver each determination to the ground station.

Reads determinations from lantern_fusion.py on UDP 127.0.0.1:5006 and sends
each one over the IP link if the ground station answers, otherwise as a
17-byte packet over the XBee.

  IP link   Kafka topic `lantern.determinations` when LANTERN_KAFKA is set,
            otherwise an HTTP POST to the ground station
  fallback  XBee serial (--port); LANTERN_FORCE_XBEE=1 skips the IP link
"""
import argparse
import json
import socket
import time
import urllib.request

from lantern_proto import pack, settings

TOPIC = "lantern.determinations"


class Kafka:
    """Lazy producer: retried every few seconds while the broker is away."""

    def __init__(self):
        self.producer, self.broker, self.next_try = None, None, 0.0

    def send(self, broker, payload):
        if broker != self.broker:
            self.producer, self.broker, self.next_try = None, broker, 0.0
        if self.producer is None:
            if time.time() < self.next_try:
                return False
            self.next_try = time.time() + 5
            from kafka import KafkaProducer
            self.producer = KafkaProducer(bootstrap_servers=broker,
                                          request_timeout_ms=2000,
                                          max_block_ms=2000, retries=0)
        try:
            self.producer.send(TOPIC, payload).get(timeout=2)
            return True
        except Exception:
            self.producer = None
            raise


def http_send(url, payload):
    req = urllib.request.Request(f"{url}/api/ingest", data=payload,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=1.5):
        return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in-port", type=int, default=5006)
    ap.add_argument("--port", help="XBee serial device, e.g. /dev/xbee")
    ap.add_argument("--baud", type=int, default=9600)
    args = ap.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", args.in_port))

    radio = None
    if args.port:
        import serial  # pyserial
        radio = serial.Serial(args.port, args.baud, timeout=1)

    kafka, last_link = Kafka(), None
    while True:
        data, _ = sock.recvfrom(65535)
        msg, cfg = json.loads(data), settings()
        link = None

        if cfg["LANTERN_FORCE_XBEE"] != "1":
            try:
                if cfg["LANTERN_KAFKA"]:
                    if kafka.send(cfg["LANTERN_KAFKA"],
                                  json.dumps({**msg, "link": "kafka"}).encode()):
                        link = "kafka"
                else:
                    http_send(cfg["LANTERN_GROUND_URL"].rstrip("/"),
                              json.dumps({**msg, "link": "http"}).encode())
                    link = "http"
            except Exception:
                link = None                 # IP link down: fall through to radio

        if link is None:
            pkt = pack(msg, msg.get("classes", []))
            if radio:
                radio.write(pkt)
                link = "xbee"
            else:
                link = f"xbee (no --port, not sent) {pkt.hex()}"

        if link != last_link:
            print(f"link -> {link}")
            last_link = link


if __name__ == "__main__":
    main()
