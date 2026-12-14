"""Shared by the node programs and the ground station: settings file,
threat levels and the compact XBee packet."""
import os
import struct

LEVELS = ["NON-THREAT", "POSSIBLE THREAT", "PROBABLE THREAT"]
LINES = {"UV": 385, "Cu": 520, "Na": 590, "Sr": 605, "Li": 660, "K": 770}
LINE_IDS = {"Na": 1, "Li": 2, "Sr": 3, "Cu": 4, "K": 5, "UV": 6}
LINE_NAMES = {v: k for k, v in LINE_IDS.items()}
TAG_NONE, TAG_UNKNOWN = 254, 255

ENV_FILE = os.environ.get("LANTERN_ENV_FILE", "/etc/lantern/lantern.env")
DEFAULTS = {
    "LANTERN_MODE": "live",                          # live | demo
    "LANTERN_GROUND_URL": "http://127.0.0.1:8080",   # ground station
    "LANTERN_FORCE_XBEE": "0",                       # 1 = pretend the IP link is down
    "LANTERN_KAFKA": "",                             # broker host:port, blank = HTTP
    "LANTERN_BENIGN": "bird",                        # classes that are never a threat
    "LANTERN_WATCH": "UV,Cu,Na,Sr,Li,K",             # spectral threat indicators
}


def settings():
    """Defaults < process environment < settings file.

    Re-read on every loop, so lantern_mode.sh takes effect without a restart
    (a running process cannot see a changed environment variable).
    """
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in os.environ.items() if k in DEFAULTS})
    try:
        with open(ENV_FILE) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    cfg[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return cfg


def crc16_ccitt(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE, same check the train-demo XBee packets use."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


# magic, unix time, level, flags, tag, score x1000, line id, nm, frame id | CRC
_FMT = "<BIBBBHBHH"
MAGIC = 0xA6
PACKET_LEN = struct.calcsize(_FMT) + 2      # 17 bytes


def pack(msg, classes):
    """Determination dict -> 17-byte packet. Tile boxes do not fit, by design."""
    tag = msg.get("tag", "none")
    tag_id = (TAG_NONE if tag == "none" else
              classes.index(tag) if tag in classes else TAG_UNKNOWN)
    spec = msg.get("spectro") or {}
    flags = (msg.get("mode") == "demo") | (bool(spec.get("indicator")) << 1)
    body = struct.pack(
        _FMT, MAGIC, int(msg["ts"]), msg["level"], flags, tag_id,
        min(int(msg.get("score", 0) * 1000), 0xFFFF),
        LINE_IDS.get(spec.get("line"), 0), int(spec.get("nm") or 0) & 0xFFFF,
        msg.get("frame_id", 0) & 0xFFFF)
    return body + struct.pack("<H", crc16_ccitt(body))


def unpack(pkt, classes):
    """17-byte packet -> determination dict, or None if the CRC fails."""
    if len(pkt) != PACKET_LEN or pkt[0] != MAGIC:
        return None
    body, (crc,) = pkt[:-2], struct.unpack("<H", pkt[-2:])
    if crc16_ccitt(body) != crc:
        return None
    _, ts, level, flags, tag_id, score, line_id, nm, frame_id = struct.unpack(_FMT, body)
    tag = ("none" if tag_id == TAG_NONE else "unknown" if tag_id == TAG_UNKNOWN
           else classes[tag_id] if tag_id < len(classes) else f"class {tag_id}")
    line = LINE_NAMES.get(line_id)
    return {"ts": ts, "level": level, "mode": "demo" if flags & 1 else "live",
            "tag": tag, "score": score / 1000, "frame_id": frame_id,
            "spectro": {"line": line, "nm": nm or None, "indicator": bool(flags & 2)}}
