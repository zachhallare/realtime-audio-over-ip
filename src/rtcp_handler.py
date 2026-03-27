"""
rtcp_handler.py — RTCP (RTP Control Protocol) Sender Report Builder & Parser

Constructs and parses RTCP Sender Report (SR) packets per RFC 3550 §6.4.1.

RTCP SR Packet Format (28 bytes, RC=0 with no report blocks):

        0                   1                   2                   3
        0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1 2 3 4 5 6 7 8 9 0 1
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
header |V=2|P|    RC   |   PT=SR=200   |             length            |
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
       |                         SSRC of sender                       |
       +=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+=+
sender |              NTP timestamp, most significant word             |
info   +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
       |             NTP timestamp, least significant word             |
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
       |                         RTP timestamp                        |
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
       |                     sender's packet count                    |
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
       |                      sender's octet count                    |
       +-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+

Struct format: !BBHIIIIII (network byte order)

Reference: RFC 3550 — https://tools.ietf.org/html/rfc3550
"""

import struct
import time

# ─── Constants ──────────────────────────────────────────────────────────────────

RTCP_VERSION = 2
RTCP_PT_SR = 200      # Sender Report packet type
RTCP_PT_RR = 201      # Receiver Report packet type
RTCP_SR_SIZE = 28     # SR with 0 report blocks

# NTP epoch offset: seconds between 1900-01-01 and 1970-01-01
NTP_EPOCH_OFFSET = 2208988800

# Default RTCP transmission interval (seconds) per RFC 3550 §6.2
RTCP_INTERVAL_SECONDS = 5.0


# ─── NTP Timestamp Helpers ─────────────────────────────────────────────────────

def _unix_to_ntp(unix_time):
    """
    Convert Unix timestamp to NTP timestamp (64-bit: 32-bit seconds + 32-bit fraction).

    Per RFC 3550 §4: NTP timestamps are in seconds relative to 0h UTC on
    1 January 1900. The Unix epoch starts at 1 January 1970, so we add
    the offset of 2208988800 seconds.

    Args:
        unix_time: Python time.time() float.

    Returns:
        tuple: (ntp_seconds_hi, ntp_seconds_lo) as two 32-bit unsigned ints.
    """
    ntp_time = unix_time + NTP_EPOCH_OFFSET
    ntp_hi = int(ntp_time) & 0xFFFFFFFF
    ntp_lo = int((ntp_time % 1) * (2**32)) & 0xFFFFFFFF
    return ntp_hi, ntp_lo


def _ntp_to_unix(ntp_hi, ntp_lo):
    """
    Convert NTP timestamp back to Unix timestamp (float).

    Args:
        ntp_hi: NTP seconds (high 32 bits).
        ntp_lo: NTP fraction (low 32 bits).

    Returns:
        float: Unix timestamp.
    """
    return (ntp_hi - NTP_EPOCH_OFFSET) + (ntp_lo / (2**32))


# ─── RTCP Sender Report Builder ────────────────────────────────────────────────

def build_sender_report(ssrc, rtp_timestamp, packets_sent, octets_sent):
    """
    Construct an RTCP Sender Report (SR) packet.

    Per RFC 3550 §6.4.1, the SR contains:
        - Header: V=2, P=0, RC=0, PT=200, length (in 32-bit words minus 1)
        - SSRC of the sender
        - NTP timestamp (64-bit wallclock time)
        - RTP timestamp (corresponding to NTP timestamp)
        - Cumulative packet count
        - Cumulative octet count

    The 'length' field value is: (packet_size / 4) - 1 = (28 / 4) - 1 = 6

    Args:
        ssrc:          SSRC identifier of the sender.
        rtp_timestamp: Current RTP timestamp.
        packets_sent:  Cumulative number of RTP packets sent.
        octets_sent:   Cumulative number of payload octets sent.

    Returns:
        bytes: 28-byte RTCP SR packet.
    """
    # Current wallclock time as NTP
    now = time.time()
    ntp_hi, ntp_lo = _unix_to_ntp(now)

    # ── Header byte 0: V=2 | P=0 | RC=0 ──
    # Binary: 10 0 00000 = 0x80
    byte0 = (RTCP_VERSION << 6)  # V=2, P=0, RC=0

    # ── Header byte 1: PT=200 (SR) ──
    byte1 = RTCP_PT_SR

    # ── Length: number of 32-bit words - 1 ──
    # SR with no report blocks = 28 bytes = 7 words → length = 6
    length = 6

    # Pack the complete SR (28 bytes)
    # Format: !BBHIIIIII = 1+1+2+4+4+4+4+4+4 = 28 bytes
    packet = struct.pack(
        "!BBHIIIIII",
        byte0,                          # V=2, P=0, RC=0
        byte1,                          # PT=200 (SR)
        length,                         # Length = 6
        ssrc & 0xFFFFFFFF,              # SSRC of sender
        ntp_hi,                         # NTP timestamp (MSW)
        ntp_lo,                         # NTP timestamp (LSW)
        rtp_timestamp & 0xFFFFFFFF,     # RTP timestamp
        packets_sent & 0xFFFFFFFF,      # Sender's packet count
        octets_sent & 0xFFFFFFFF,       # Sender's octet count
    )

    return packet


# ─── RTCP Sender Report Parser ─────────────────────────────────────────────────

def parse_sender_report(data):
    """
    Parse an RTCP Sender Report (SR) packet.

    Args:
        data: Raw bytes received (at least 28 bytes for a basic SR).

    Returns:
        dict: {
            "version":       int,
            "padding":       bool,
            "report_count":  int,
            "packet_type":   int (200 for SR),
            "length":        int (in 32-bit words minus 1),
            "ssrc":          int,
            "ntp_hi":        int,
            "ntp_lo":        int,
            "ntp_timestamp": float (Unix time),
            "rtp_timestamp": int,
            "packets_sent":  int,
            "octets_sent":   int,
        }
        or None if the packet is too small or invalid.
    """
    if len(data) < RTCP_SR_SIZE:
        return None

    byte0, byte1, length, ssrc, ntp_hi, ntp_lo, rtp_ts, pkt_count, oct_count = \
        struct.unpack("!BBHIIIIII", data[:RTCP_SR_SIZE])

    version = (byte0 >> 6) & 0x03
    padding = bool((byte0 >> 5) & 0x01)
    report_count = byte0 & 0x1F
    packet_type = byte1

    # Validate
    if version != RTCP_VERSION:
        return None
    if packet_type != RTCP_PT_SR:
        return None

    return {
        "version": version,
        "padding": padding,
        "report_count": report_count,
        "packet_type": packet_type,
        "length": length,
        "ssrc": ssrc,
        "ntp_hi": ntp_hi,
        "ntp_lo": ntp_lo,
        "ntp_timestamp": _ntp_to_unix(ntp_hi, ntp_lo),
        "rtp_timestamp": rtp_ts,
        "packets_sent": pkt_count,
        "octets_sent": oct_count,
    }


def format_sr_log(sr):
    """
    Format a parsed Sender Report into a human-readable log string.

    Args:
        sr: Result from parse_sender_report().

    Returns:
        str: Multi-line log string.
    """
    if sr is None:
        return "[RTCP] Invalid Sender Report"

    ntp_time_str = time.strftime(
        "%Y-%m-%d %H:%M:%S", time.localtime(sr["ntp_timestamp"])
    )

    return (
        f"[RTCP] ── Sender Report ──────────────────────\n"
        f"  SSRC:           0x{sr['ssrc']:08X}\n"
        f"  NTP Timestamp:  {ntp_time_str} "
        f"({sr['ntp_hi']}:{sr['ntp_lo']})\n"
        f"  RTP Timestamp:  {sr['rtp_timestamp']}\n"
        f"  Packets Sent:   {sr['packets_sent']}\n"
        f"  Octets Sent:    {sr['octets_sent']}\n"
        f"[RTCP] ──────────────────────────────────────"
    )
