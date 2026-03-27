# Peer-to-Peer VoIP Application

A proof-of-concept peer-to-peer Voice over IP application implemented in Python 3 that manually constructs and parses **SIP**, **SDP**, **RTP**, and **RTCP** packets over UDP — no external VoIP libraries.

## Implemented RFC Features

| Protocol | RFC | Implementation |
|----------|-----|----------------|
| **SIP** | [RFC 3261](https://tools.ietf.org/html/rfc3261) | INVITE / 200 OK / ACK / BYE signaling, dialog management, 4xx/5xx error responses |
| **SDP** | [RFC 4566](https://tools.ietf.org/html/rfc4566) | Session descriptions with `v=`, `o=`, `s=`, `c=`, `t=`, `m=`, `a=rtpmap` fields |
| **RTP** | [RFC 3550](https://tools.ietf.org/html/rfc3550) | 12-byte fixed header (`struct.pack`), sequence numbers, timestamps, SSRC, marker bit |
| **RTCP** | [RFC 3550 §6.4](https://tools.ietf.org/html/rfc3550#section-6.4) | Sender Reports (SR, PT=200) with NTP timestamps, packet/octet counts |
| **Codecs** | [RFC 3551](https://tools.ietf.org/html/rfc3551) | PCMU (G.711 µ-law, PT=0, 8kHz) and L16 (Linear 16-bit PCM, PT=11, 44.1kHz) |

## Architecture

```
src/
├── client.py          # Main orchestrator — CLI, threading, call lifecycle
├── sip_handler.py     # SIP message construction & parsing (RFC 3261)
├── sdp_handler.py     # SDP body builder & parser (RFC 4566)
├── rtp_handler.py     # RTP packet construction & parsing (RFC 3550)
├── rtcp_handler.py    # RTCP Sender Report builder & parser (RFC 3550)
└── audio_handler.py   # WAV reader, mic capture, speaker playback, G.711 codec
```

### Call Flow

```
  Caller                                  Callee
    |  ──── INVITE + SDP (offer) ────▶      |     Phase A: SIP Handshake
    |  ◀──── 200 OK + SDP (answer) ───      |
    |  ──── ACK ────────────────────▶       |
    |  ◀════ RTP Media (bidirectional) ════▶ |     Phase B: RTP Streaming
    |  ◀──── RTCP SR (every 5s) ────▶       |     Phase C: RTCP Statistics
    |  ──── BYE ────────────────────▶       |     Phase D: Call Teardown
    |  ◀──── 200 OK (BYE) ──────────       |
```

## Setup

### Prerequisites

- **Python 3.7+**
- **pyaudio** (requires PortAudio)

### Installation

```bash
# Clone the repository
git clone <repo-url>
cd realtime-audio-over-ip

# Install dependencies
pip install -r requirements.txt
```

> **Windows note:** If `pip install pyaudio` fails, try:
> ```bash
> pip install pipwin
> pipwin install pyaudio
> ```
> Or download a pre-built wheel from [Unofficial Windows Binaries](https://www.lfd.uci.edu/~gohlke/pythonlibs/#pyaudio).

## Usage

### Basic Call (WAV file → remote playback)

Open **two terminals**. Start the callee first, then the caller:

**Terminal 1 — Callee (listener):**
```bash
python src/client.py --mode callee \
    --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 \
    --peer-ip 127.0.0.1 --peer-port 5060 \
    --codec PCMU
```

**Terminal 2 — Caller (initiator):**
```bash
python src/client.py --mode caller \
    --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 \
    --peer-ip 127.0.0.1 --peer-port 5061 \
    --wav path/to/audio.wav --codec PCMU
```

### Microphone Input (Bonus Feature)

Replace the WAV file with live microphone capture:

```bash
python src/client.py --mode caller \
    --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 \
    --peer-ip 127.0.0.1 --peer-port 5061 \
    --mic --codec PCMU
```

### Full-Duplex (Bonus Feature)

Both clients simultaneously capture mic audio and play received audio:

**Terminal 1:**
```bash
python src/client.py --mode callee \
    --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 \
    --peer-ip 127.0.0.1 --peer-port 5060 \
    --mic --full-duplex --codec PCMU
```

**Terminal 2:**
```bash
python src/client.py --mode caller \
    --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 \
    --peer-ip 127.0.0.1 --peer-port 5061 \
    --mic --full-duplex --codec PCMU
```

### Using L16 Codec

Switch to L16 (16-bit PCM at 44.1kHz) for higher quality audio:

```bash
# Both sides must use the same codec
--codec L16
```

### CLI Reference

| Argument | Default | Description |
|----------|---------|-------------|
| `--mode` | *required* | `caller` or `callee` |
| `--peer-ip` | *required* | Remote client's IP address |
| `--peer-port` | *required* | Remote client's SIP port |
| `--local-ip` | `127.0.0.1` | Local bind IP |
| `--sip-port` | `5060` | Local SIP port |
| `--rtp-port` | `5004` | Local RTP port (RTCP = RTP+1) |
| `--wav` | `None` | WAV file to stream (caller mode) |
| `--codec` | `PCMU` | `PCMU` (8kHz µ-law) or `L16` (44.1kHz PCM) |
| `--mic` | `False` | Use microphone instead of WAV file |
| `--full-duplex` | `False` | Enable bidirectional audio |

## Test Cases

### 1. SIP Handshake Verification
- Run callee then caller on localhost
- **Expected:** Both terminals log INVITE, 200 OK, ACK messages with correct headers (Call-ID, CSeq, From/To tags, Via branch)

### 2. RTP Audio Streaming
- Provide a short `.wav` file as caller input
- **Expected:** Callee plays received audio audibly; both sides log periodic RTP packet counts (every 500 packets)

### 3. RTCP Sender Reports
- During an active call
- **Expected:** Receiver logs SR statistics every ~5 seconds showing: SSRC, NTP timestamp, packet count, octet count

### 4. Graceful Teardown
- Press `Ctrl+C` on either terminal during an active call
- **Expected:** BYE sent, 200 OK received, all threads stop, sockets closed, "All resources released" message

### 5. Microphone Input
- Run caller with `--mic` flag
- **Expected:** Live audio captured and played on callee side

### 6. Full-Duplex
- Both sides use `--mic --full-duplex`
- **Expected:** Bidirectional audio — both sides can speak and hear each other simultaneously

### 7. Error Handling
- Send an INVITE with a malformed SDP body
- **Expected:** Callee responds with 400 Bad Request; no crash on either side

### 8. Codec Switching
- Run with `--codec L16` on both sides
- **Expected:** Audio streams correctly at 44.1kHz with 16-bit PCM payloads

## Protocol Details

### SIP Messages (Text over UDP)

All SIP messages follow RFC 3261 format:
```
INVITE sip:peer@192.168.1.10:5060 SIP/2.0
Via: SIP/2.0/UDP 192.168.1.5:5060;branch=z9hG4bK776asdhds
Max-Forwards: 70
To: <sip:peer@192.168.1.10:5060>
From: <sip:caller@192.168.1.5:5060>;tag=1928301774
Call-ID: a84b4c76e66710@192.168.1.5
CSeq: 1 INVITE
Contact: <sip:caller@192.168.1.5:5060>
Content-Type: application/sdp
Content-Length: 142

v=0
o=- 1234567890 1234567890 IN IP4 192.168.1.5
s=VoIP Call
c=IN IP4 192.168.1.5
t=0 0
m=audio 5004 RTP/AVP 0
a=rtpmap:0 PCMU/8000
a=sendrecv
```

### RTP Header (12 bytes, `struct.pack("!BBHII", ...)`)

```
Byte 0:  [V=2][P=0][X=0][CC=0]  → 0x80
Byte 1:  [M][PT]                 → payload type (0=PCMU, 11=L16)
Bytes 2-3:  Sequence Number      → increments by 1 per packet
Bytes 4-7:  Timestamp            → increments by samples/frame (160 for PCMU, 882 for L16)
Bytes 8-11: SSRC                 → random 32-bit identifier
```

### RTCP Sender Report (28 bytes, `struct.pack("!BBHIIIIIII", ...)`)

```
Header:  V=2, PT=200 (SR), Length=6
Body:    SSRC, NTP timestamp (hi+lo), RTP timestamp, packet count, octet count
```

## License

This project is for educational purposes — a proof-of-concept demonstrating RFC protocol implementations.
