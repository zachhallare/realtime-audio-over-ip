"""
rtp_handler.py — RTP (Real-time Transport Protocol) Packet Builder & Parser

Manually constructs and parses RTP packets using Python's struct module
per RFC 3550 §5.1.

RTP Fixed Header Format (12 bytes):
     0                   1                   2                   3
     0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
    +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
    |V=2|P|X|  CC   |M|     PT      |       sequence number         |
    +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
    |                           timestamp                           |
    +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
    |           synchronization source (SSRC) identifier            |
    +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+

Struct format: !BBHII (network byte order / big-endian)
    Byte 0:  V(2) | P(1) | X(1) | CC(4)
    Byte 1:  M(1) | PT(7)
    Bytes 2-3:  Sequence Number (16-bit unsigned)
    Bytes 4-7:  Timestamp (32-bit unsigned)
    Bytes 8-11: SSRC (32-bit unsigned)

Reference: RFC 3550 — https://tools.ietf.org/html/rfc3550
"""

import struct
import random

# ─── Constants ──────────────────────────────────────────────────────────────────

RTP_VERSION = 2
RTP_HEADER_SIZE = 12  # Fixed header is always 12 bytes (no CSRC)
MAX_SEQUENCE_NUMBER = 0xFFFF  # 16-bit wrapping


# ─── SSRC Generation ───────────────────────────────────────────────────────────

def generate_ssrc():
    """
    Generate a random 32-bit SSRC identifier.

    Per RFC 3550 §8.1: "The SSRC identifier is a randomly chosen value
    meant to be globally unique within a particular RTP session."
    Per Appendix A.6: use a random 32-bit integer.

    Returns:
        int: Random 32-bit unsigned integer.
    """
    return random.randint(0, 0xFFFFFFFF)


# ─── RTP Packet Builder ────────────────────────────────────────────────────────

def build_rtp_packet(payload_type, sequence_number, timestamp, ssrc,
                     payload, marker=False):
    """
    Construct an RTP packet with a 12-byte fixed header + payload.

    Per RFC 3550 §5.1:
        Byte 0: Version (2 bits, always 2) | Padding (1 bit) | Extension (1 bit) | CC (4 bits)
        Byte 1: Marker (1 bit) | Payload Type (7 bits)
        Bytes 2-3: Sequence Number (16 bits, wraps at 65535)
        Bytes 4-7: Timestamp (32 bits, increments per sampling period)
        Bytes 8-11: SSRC (32 bits, randomly chosen)

    Args:
        payload_type:    RTP payload type number (0=PCMU, 11=L16).
        sequence_number: 16-bit sequence number (incremented per packet).
        timestamp:       32-bit timestamp (incremented by samples per frame).
        ssrc:            32-bit synchronization source identifier.
        payload:         Raw audio bytes for this frame.
        marker:          Marker bit (True for first packet of a talkspurt,
                         per RFC 3551 §4.1).

    Returns:
        bytes: Complete RTP packet (header + payload).
    """
    # ── Byte 0: V=2 | P=0 | X=0 | CC=0 ──
    # Binary: 10 0 0 0000 = 0x80
    byte0 = (RTP_VERSION << 6)  # V=2, P=0, X=0, CC=0

    # ── Byte 1: M | PT ──
    byte1 = (payload_type & 0x7F)
    if marker:
        byte1 |= 0x80  # Set marker bit

    # ── Pack the 12-byte header (network byte order) ──
    # !BBHII = 1 + 1 + 2 + 4 + 4 = 12 bytes
    header = struct.pack(
        "!BBHII",
        byte0,
        byte1,
        sequence_number & MAX_SEQUENCE_NUMBER,  # Wrap at 16 bits
        timestamp & 0xFFFFFFFF,                 # Wrap at 32 bits
        ssrc & 0xFFFFFFFF,
    )

    return header + payload


# ─── RTP Packet Parser ─────────────────────────────────────────────────────────

def parse_rtp_packet(data):
    """
    Parse a raw RTP packet into header fields and payload.

    Per RFC 3550 §5.1, the first 12 bytes are the fixed header.
    CSRC entries (if CC > 0) follow the fixed header, each 4 bytes.

    Args:
        data: Raw bytes received from the UDP socket.

    Returns:
        dict: {
            "version":         int (should be 2),
            "padding":         bool,
            "extension":       bool,
            "csrc_count":      int,
            "marker":          bool,
            "payload_type":    int,
            "sequence_number": int,
            "timestamp":       int,
            "ssrc":            int,
            "payload":         bytes,
        }
        or None if the packet is too small or invalid.
    """
    if len(data) < RTP_HEADER_SIZE:
        return None

    # Unpack the 12-byte fixed header
    byte0, byte1, seq, ts, ssrc = struct.unpack("!BBHII", data[:RTP_HEADER_SIZE])

    # ── Byte 0: V(2) | P(1) | X(1) | CC(4) ──
    version = (byte0 >> 6) & 0x03
    padding = bool((byte0 >> 5) & 0x01)
    extension = bool((byte0 >> 4) & 0x01)
    csrc_count = byte0 & 0x0F

    # ── Byte 1: M(1) | PT(7) ──
    marker = bool((byte1 >> 7) & 0x01)
    payload_type = byte1 & 0x7F

    # Validate version (must be 2 per RFC 3550 §5.1)
    if version != RTP_VERSION:
        return None

    # Calculate payload offset (skip CSRC list)
    payload_offset = RTP_HEADER_SIZE + (csrc_count * 4)

    # Handle header extension (RFC 3550 §5.3.1)
    if extension and len(data) > payload_offset + 4:
        # Extension header: 2 bytes profile + 2 bytes length (in 32-bit words)
        ext_length_words = struct.unpack(
            "!H", data[payload_offset + 2:payload_offset + 4]
        )[0]
        payload_offset += 4 + (ext_length_words * 4)

    # Handle padding (RFC 3550 §5.1)
    payload_end = len(data)
    if padding and len(data) > payload_offset:
        # Last byte indicates number of padding bytes
        pad_count = data[-1]
        payload_end -= pad_count

    # Extract payload
    payload = data[payload_offset:payload_end]

    return {
        "version": version,
        "padding": padding,
        "extension": extension,
        "csrc_count": csrc_count,
        "marker": marker,
        "payload_type": payload_type,
        "sequence_number": seq,
        "timestamp": ts,
        "ssrc": ssrc,
        "payload": payload,
    }


# ─── Sequence Number Management ────────────────────────────────────────────────

class RTPSequencer:
    """
    Manages RTP sequence numbers and timestamps for a sending stream.

    Per RFC 3550 §5.1:
        - Sequence number starts at a random value and increments by 1 per packet.
        - Timestamp starts at a random value and increments by the frame size
          in sampling periods per packet.
    """

    def __init__(self, payload_type, ssrc=None, timestamp_increment=160):
        """
        Args:
            payload_type:        RTP payload type number.
            ssrc:                SSRC identifier (auto-generated if None).
            timestamp_increment: Number of timestamp units per RTP packet
                                 (e.g., 160 for 20ms at 8kHz).
        """
        self.payload_type = payload_type
        self.ssrc = ssrc if ssrc is not None else generate_ssrc()
        self.timestamp_increment = timestamp_increment

        # Per RFC 3550 §5.1: "The initial value of the sequence number
        # SHOULD be random (unpredictable)"
        self.sequence_number = random.randint(0, MAX_SEQUENCE_NUMBER)
        self.timestamp = random.randint(0, 0xFFFFFFFF)

        # Statistics for RTCP Sender Reports
        self.packets_sent = 0
        self.octets_sent = 0

    def next_packet(self, payload, marker=False):
        """
        Build the next RTP packet, auto-incrementing sequence and timestamp.

        Args:
            payload: Raw audio bytes for this frame.
            marker:  Set marker bit (first packet of talkspurt).

        Returns:
            bytes: Complete RTP packet.
        """
        packet = build_rtp_packet(
            self.payload_type,
            self.sequence_number,
            self.timestamp,
            self.ssrc,
            payload,
            marker=marker,
        )

        # Increment counters
        self.sequence_number = (self.sequence_number + 1) & MAX_SEQUENCE_NUMBER
        self.timestamp = (self.timestamp + self.timestamp_increment) & 0xFFFFFFFF
        self.packets_sent += 1
        self.octets_sent += len(payload)

        return packet
