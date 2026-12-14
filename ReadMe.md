# Shadow Lantern: demo mode and comms interfaces

As built 2026-12-10. Tested end to end with a stand-in model, mock frames and a simulated serial link. Not yet run on the Jetson, a real XBee pair, a real Kafka broker or the real spectrometer.

## Programs

| Program | Runs on | Job |
| --- | --- | --- |
| `lantern_fusion.py` | Node | Scores frames (camera or demo frame) in a 4x5 tile grid, pairs with spectro, emits a threat level |
| `lantern_comms.py` | Node | Delivers each determination: Kafka or HTTP if the ground station answers, otherwise XBee |
| spectro reader (existing, not yet interfaced) | Node | Sends one JSON datagram per detection |
| `lantern_ground.py` + `lantern_ground.html` | Workstation | Display only, no model. In demo mode it also picks the frame the node scores |
| `lantern_mode.sh` | Node | Switches live/demo and forces the XBee path |
| `lantern_proto.py`, `lantern_ood.py` | Both | Shared settings, packet format, preprocessing and scoring |

## Threat levels

| Level | Name | Rule |
| --- | --- | --- |
| 0 | NON-THREAT | Nothing in view, or only classes in `LANTERN_BENIGN` (default `bird`) |
| 1 | POSSIBLE THREAT | Any other object, including `unknown` (stands in for missile-shaped and drones, which have no training data yet) |
| 2 | PROBABLE THREAT | Level 1 plus a spectral line in `LANTERN_WATCH` within 3 s |

A spectral indicator with no threat object stays level 0. Every determination is sent, on change and at least once a second.

## Local ports on the node

| Port | Direction | Payload |
| --- | --- | --- |
| UDP 127.0.0.1:5005 | spectro reader -> fusion | `{"line": "Na", "nm": 589}` |
| UDP 127.0.0.1:5006 | fusion -> comms | Determination JSON |

## Settings file

`/etc/lantern/lantern.env` (override path with `LANTERN_ENV_FILE`). Re-read every loop, so changes apply without a restart. In a container, mount this file in.

| Key | Default | Meaning |
| --- | --- | --- |
| `LANTERN_MODE` | `live` | `live` = camera, `demo` = fetch the ground station's frame |
| `LANTERN_GROUND_URL` | `http://127.0.0.1:8080` | Ground station address |
| `LANTERN_FORCE_XBEE` | `0` | `1` = skip the IP link for determinations |
| `LANTERN_KAFKA` | blank | Broker `host:port`; blank means HTTP POST to the ground station |
| `LANTERN_BENIGN` | `bird` | Classes that are never a threat |
| `LANTERN_WATCH` | `UV,Cu,Na,Sr,Li,K` | Spectral threat indicators |

## IP message

Kafka topic `lantern.determinations`, or HTTP POST to `/api/ingest`. JSON keys: `ts`, `level`, `mode`, `tag`, `score`, `threshold`, `frame_id`, `grid`, `flagged` (list of `[row, col, tag]`), `spectro` (`line`, `nm`, `indicator`), `classes`, `link`.

## XBee packet, 17 bytes, little-endian

| Bytes | Field |
| --- | --- |
| 1 | Magic `0xA6` |
| 4 | Unix time |
| 1 | Level 0/1/2 |
| 1 | Flags: bit 0 demo mode, bit 1 spectral indicator |
| 1 | Tag: class index, 254 none, 255 unknown |
| 2 | Anomaly score x 1000 |
| 1 | Line id: 1 Na, 2 Li, 3 Sr, 4 Cu, 5 K, 6 UV, 0 none |
| 2 | Wavelength nm |
| 2 | Frame id |
| 2 | CRC-16/CCITT-FALSE |

Tile boxes are not sent over XBee.

## Ground station endpoints

`/api/next` new frame, `/api/frame` current frame id, `/api/frame.img` full-resolution bytes for the node, `/api/view.jpg` page image, `/api/state` page data, `POST /api/ingest` determinations.
