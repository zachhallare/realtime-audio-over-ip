"""
sdp_handler.py — SDP (Session Description Protocol) Builder & Parser

Implements SDP per RFC 4566 for media negotiation within SIP messages.
Supports PCMU (G.711 µ-law, PT=0, 8kHz) and L16 (16-bit PCM, PT=11, 44100Hz).

Reference: RFC 4566 — https://tools.ietf.org/html/rfc4566
           RFC 3551 — https://tools.ietf.org/html/rfc3551 (payload type table)
"""

import time
import random


# ─── Codec Definitions (per RFC 3551 Table 4) ──────────────────────────────────

CODEC_PCMU = {
    "payload_type": 0,
    "name": "PCMU",
    "clock_rate": 8000,
    "channels": 1,
    "sample_width": 1,         # 8 bits per encoded sample (µ-law compressed)
    "frame_duration_ms": 20,   # 20ms frames per RFC 3551 §4.2
}

CODEC_L16 = {
    "payload_type": 11,
    "name": "L16",
    "clock_rate": 44100,
    "channels": 1,
    "sample_width": 2,         # 16 bits per sample (linear PCM, network byte order)
    "frame_duration_ms": 20,
}

# Map payload type number → codec info
CODEC_TABLE = {
    CODEC_PCMU["payload_type"]: CODEC_PCMU,
    CODEC_L16["payload_type"]: CODEC_L16,
}


def get_frame_size(codec):
    """
    Calculate the number of bytes per RTP frame for a given codec.

    For sample-based codecs (RFC 3551 §4.3):
        frame_bytes = (clock_rate * frame_duration_s) * sample_width * channels

    Returns:
        int: Number of payload bytes per RTP packet.
    """
    samples_per_frame = int(
        codec["clock_rate"] * (codec["frame_duration_ms"] / 1000.0)
    )
    return samples_per_frame * codec["sample_width"] * codec["channels"]


def get_timestamp_increment(codec):
    """
    Calculate the RTP timestamp increment per frame.

    Per RFC 3550 §5.1: "the timestamp clock would likely increment by one
    for each sampling period" — so for a 20ms frame at 8kHz, increment = 160.

    Returns:
        int: Timestamp increment per RTP packet.
    """
    return int(codec["clock_rate"] * (codec["frame_duration_ms"] / 1000.0))


# ─── SDP Builder ────────────────────────────────────────────────────────────────

def build_sdp(local_ip, rtp_port, codecs=None):
    """
    Build an SDP session description body per RFC 4566 §5.

    Format:
        v=0                                         (protocol version)
        o=<username> <sess-id> <sess-ver> IN IP4 <ip>  (origin)
        s=VoIP Call                                  (session name)
        c=IN IP4 <ip>                                (connection data)
        t=0 0                                        (timing: unbounded)
        m=audio <port> RTP/AVP <pt1> <pt2> ...       (media description)
        a=rtpmap:<pt> <name>/<clock_rate>[/<channels>]  (per-codec attributes)

    Args:
        local_ip: Local IP address for the c= and o= lines.
        rtp_port: Local RTP port to advertise in the m= line.
        codecs:   List of codec dicts (default: [PCMU, L16]).

    Returns:
        str: Complete SDP body as a string with CRLF line endings.
    """
    if codecs is None:
        codecs = [CODEC_PCMU, CODEC_L16]

    # Generate session identifiers (RFC 4566 §5.2 recommends NTP timestamp)
    sess_id = str(int(time.time()))
    sess_version = sess_id

    # Payload type list for the m= line (e.g., "0 11")
    pt_list = " ".join(str(c["payload_type"]) for c in codecs)

    lines = [
        "v=0",
        f"o=- {sess_id} {sess_version} IN IP4 {local_ip}",
        "s=VoIP Call",
        f"c=IN IP4 {local_ip}",
        "t=0 0",
        f"m=audio {rtp_port} RTP/AVP {pt_list}",
    ]

    # Add rtpmap attributes for each codec (RFC 4566 §6, RFC 3551 §6)
    for codec in codecs:
        if codec["channels"] == 1:
            lines.append(
                f"a=rtpmap:{codec['payload_type']} "
                f"{codec['name']}/{codec['clock_rate']}"
            )
        else:
            lines.append(
                f"a=rtpmap:{codec['payload_type']} "
                f"{codec['name']}/{codec['clock_rate']}/{codec['channels']}"
            )

    # Add sendrecv direction (default per RFC 3264)
    lines.append("a=sendrecv")

    # SDP uses CRLF line endings (RFC 4566 §5)
    return "\r\n".join(lines) + "\r\n"


# ─── SDP Parser ─────────────────────────────────────────────────────────────────

def parse_sdp(sdp_body):
    """
    Parse an SDP body and extract media negotiation parameters.

    Per RFC 4566 §5, fields are parsed in order:
        - c= line → remote IP
        - m= line → media type, port, transport, payload type list
        - a=rtpmap lines → codec name / clock rate / channels per PT

    Args:
        sdp_body: Raw SDP string (may use CRLF or LF line endings).

    Returns:
        dict: {
            "remote_ip": str,
            "rtp_port": int,
            "codecs": [{"payload_type": int, "name": str, "clock_rate": int, "channels": int}, ...]
        }
    """
    result = {
        "remote_ip": None,
        "rtp_port": None,
        "codecs": [],
    }

    # Normalize line endings
    lines = sdp_body.replace("\r\n", "\n").strip().split("\n")

    # Collect payload types from m= line and rtpmap details from a= lines
    payload_types = []
    rtpmap = {}  # pt_number → {"name": ..., "clock_rate": ..., "channels": ...}

    for line in lines:
        line = line.strip()

        # ── c=IN IP4 <address> ──
        if line.startswith("c="):
            parts = line[2:].split()
            if len(parts) >= 3 and parts[0] == "IN" and parts[1] == "IP4":
                # Strip any TTL suffix (e.g., 224.2.36.42/127)
                result["remote_ip"] = parts[2].split("/")[0]

        # ── m=audio <port> RTP/AVP <pt1> <pt2> ... ──
        elif line.startswith("m="):
            parts = line[2:].split()
            if len(parts) >= 4 and parts[0] == "audio":
                result["rtp_port"] = int(parts[1])
                # Payload types are everything after "RTP/AVP"
                payload_types = [int(pt) for pt in parts[3:]]

        # ── a=rtpmap:<pt> <encoding>/<clock_rate>[/<channels>] ──
        elif line.startswith("a=rtpmap:"):
            attr = line[len("a=rtpmap:"):]
            pt_str, encoding_info = attr.split(" ", 1)
            pt = int(pt_str)
            enc_parts = encoding_info.split("/")
            codec_info = {
                "payload_type": pt,
                "name": enc_parts[0],
                "clock_rate": int(enc_parts[1]),
                "channels": int(enc_parts[2]) if len(enc_parts) > 2 else 1,
            }
            rtpmap[pt] = codec_info

    # Build the codec list in the order they appeared in the m= line
    for pt in payload_types:
        if pt in rtpmap:
            result["codecs"].append(rtpmap[pt])
        elif pt in CODEC_TABLE:
            # Fall back to well-known static payload types (RFC 3551 Table 4)
            c = CODEC_TABLE[pt]
            result["codecs"].append({
                "payload_type": c["payload_type"],
                "name": c["name"],
                "clock_rate": c["clock_rate"],
                "channels": c["channels"],
            })

    return result
