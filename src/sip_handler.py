"""
sip_handler.py — SIP (Session Initiation Protocol) Message Builder & Parser

Manually constructs and parses SIP messages over UDP per RFC 3261.
Supports: INVITE, 200 OK, ACK, BYE, and error responses (4xx/5xx).

SIP messages are text-based (UTF-8) with the format:
    Request:   METHOD sip:user@host SIP/2.0\\r\\n  <headers>\\r\\n\\r\\n  [body]
    Response:  SIP/2.0 <status-code> <reason>\\r\\n  <headers>\\r\\n\\r\\n  [body]

Reference: RFC 3261 — https://tools.ietf.org/html/rfc3261
"""

import uuid
import random
import socket


# ─── SIP Constants ──────────────────────────────────────────────────────────────

SIP_VERSION = "SIP/2.0"
CRLF = "\r\n"
SIP_PORT_DEFAULT = 5060
MAX_FORWARDS = 70


# ─── Helper: Generate Unique Identifiers ────────────────────────────────────────

def _generate_call_id(local_ip):
    """
    Generate a globally unique Call-ID per RFC 3261 §8.1.1.4.
    Format: <uuid>@<host>
    """
    return f"{uuid.uuid4().hex[:16]}@{local_ip}"


def _generate_tag():
    """
    Generate a random tag for From/To headers per RFC 3261 §19.3.
    """
    return str(random.randint(100000000, 999999999))


def _generate_branch():
    """
    Generate a Via branch parameter per RFC 3261 §8.1.1.7.
    Must begin with "z9hG4bK" (magic cookie) to identify RFC 3261 compliance.
    """
    return f"z9hG4bK{uuid.uuid4().hex[:12]}"


# ─── SIP Message Builders ──────────────────────────────────────────────────────

def build_invite(local_ip, local_sip_port, peer_ip, peer_sip_port,
                 sdp_body, call_id=None, from_tag=None, cseq=1):
    """
    Construct a SIP INVITE request with an SDP body.

    Per RFC 3261 §13.2.1, the INVITE establishes a dialog and carries
    the caller's session description (offer) in the message body.

    Args:
        local_ip:       Caller's IP address.
        local_sip_port: Caller's SIP listening port.
        peer_ip:        Callee's IP address.
        peer_sip_port:  Callee's SIP port.
        sdp_body:       SDP string (from sdp_handler.build_sdp).
        call_id:        Optional Call-ID (auto-generated if None).
        from_tag:       Optional From tag (auto-generated if None).
        cseq:           CSeq sequence number (default 1).

    Returns:
        tuple: (message_bytes, call_id, from_tag, branch)
    """
    if call_id is None:
        call_id = _generate_call_id(local_ip)
    if from_tag is None:
        from_tag = _generate_tag()
    branch = _generate_branch()

    # Request line (RFC 3261 §7.1)
    request_line = f"INVITE sip:peer@{peer_ip}:{peer_sip_port} {SIP_VERSION}"

    # Mandatory headers (RFC 3261 §8.1.1)
    headers = [
        f"Via: {SIP_VERSION}/UDP {local_ip}:{local_sip_port};branch={branch}",
        f"Max-Forwards: {MAX_FORWARDS}",
        f"To: <sip:peer@{peer_ip}:{peer_sip_port}>",
        f"From: <sip:caller@{local_ip}:{local_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} INVITE",
        f"Contact: <sip:caller@{local_ip}:{local_sip_port}>",
        "Content-Type: application/sdp",
        f"Content-Length: {len(sdp_body.encode('utf-8'))}",
    ]

    # Assemble message: request-line CRLF headers CRLF CRLF body
    message = request_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF  # Blank line separating headers from body
    message += sdp_body

    return message.encode("utf-8"), call_id, from_tag, branch


def build_200_ok(local_ip, local_sip_port, peer_ip, peer_sip_port,
                 sdp_body, call_id, from_tag, to_tag=None, cseq=1,
                 via_header=None):
    """
    Construct a SIP 200 OK response to an INVITE, carrying the callee's SDP.

    Per RFC 3261 §13.3.1.4, the 200 OK completes the offer/answer exchange.
    The To header must include a tag to establish the dialog.

    Args:
        local_ip:       Callee's IP address.
        local_sip_port: Callee's SIP listening port.
        peer_ip:        Caller's IP address.
        peer_sip_port:  Caller's SIP port.
        sdp_body:       Callee's SDP body (answer).
        call_id:        Call-ID from the INVITE.
        from_tag:       From tag from the INVITE.
        to_tag:         Optional To tag (auto-generated if None).
        cseq:           CSeq number from the INVITE.
        via_header:     Original Via header from the INVITE (echoed back).

    Returns:
        tuple: (message_bytes, to_tag)
    """
    if to_tag is None:
        to_tag = _generate_tag()

    # Status line (RFC 3261 §7.2)
    status_line = f"{SIP_VERSION} 200 OK"

    headers = []

    # Echo the Via header from the request (RFC 3261 §8.2.6.2)
    if via_header:
        headers.append(f"Via: {via_header}")
    else:
        headers.append(
            f"Via: {SIP_VERSION}/UDP {peer_ip}:{peer_sip_port}"
        )

    headers.extend([
        f"To: <sip:peer@{local_ip}:{local_sip_port}>;tag={to_tag}",
        f"From: <sip:caller@{peer_ip}:{peer_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} INVITE",
        f"Contact: <sip:callee@{local_ip}:{local_sip_port}>",
        "Content-Type: application/sdp",
        f"Content-Length: {len(sdp_body.encode('utf-8'))}",
    ])

    message = status_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF
    message += sdp_body

    return message.encode("utf-8"), to_tag


def build_ack(local_ip, local_sip_port, peer_ip, peer_sip_port,
              call_id, from_tag, cseq=1):
    """
    Construct a SIP ACK request to confirm receipt of a 200 OK.

    Per RFC 3261 §17.1.1.3, the ACK for a 2xx response is constructed
    by the UAC and sent directly to the UAS (Contact address).

    Returns:
        bytes: Encoded ACK message.
    """
    branch = _generate_branch()

    request_line = f"ACK sip:peer@{peer_ip}:{peer_sip_port} {SIP_VERSION}"

    headers = [
        f"Via: {SIP_VERSION}/UDP {local_ip}:{local_sip_port};branch={branch}",
        f"Max-Forwards: {MAX_FORWARDS}",
        f"To: <sip:peer@{peer_ip}:{peer_sip_port}>",
        f"From: <sip:caller@{local_ip}:{local_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} ACK",
        "Content-Length: 0",
    ]

    message = request_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF

    return message.encode("utf-8")


def build_bye(local_ip, local_sip_port, peer_ip, peer_sip_port,
              call_id, from_tag, cseq=2):
    """
    Construct a SIP BYE request to terminate the session.

    Per RFC 3261 §15.1.1, BYE is sent within an established dialog
    and causes the session to be released.

    Returns:
        bytes: Encoded BYE message.
    """
    branch = _generate_branch()

    request_line = f"BYE sip:peer@{peer_ip}:{peer_sip_port} {SIP_VERSION}"

    headers = [
        f"Via: {SIP_VERSION}/UDP {local_ip}:{local_sip_port};branch={branch}",
        f"Max-Forwards: {MAX_FORWARDS}",
        f"To: <sip:peer@{peer_ip}:{peer_sip_port}>",
        f"From: <sip:caller@{local_ip}:{local_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} BYE",
        "Content-Length: 0",
    ]

    message = request_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF

    return message.encode("utf-8")


def build_200_ok_bye(call_id, from_tag, to_tag, cseq,
                     local_ip, local_sip_port, peer_ip, peer_sip_port,
                     via_header=None):
    """
    Construct a SIP 200 OK response to a BYE request.

    Per RFC 3261 §15.1.2, the UAS responds to BYE with 200 OK and
    releases the session resources.

    Returns:
        bytes: Encoded 200 OK (for BYE) message.
    """
    status_line = f"{SIP_VERSION} 200 OK"

    headers = []
    if via_header:
        headers.append(f"Via: {via_header}")
    else:
        headers.append(f"Via: {SIP_VERSION}/UDP {peer_ip}:{peer_sip_port}")

    headers.extend([
        f"To: <sip:peer@{local_ip}:{local_sip_port}>;tag={to_tag}",
        f"From: <sip:caller@{peer_ip}:{peer_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} BYE",
        "Content-Length: 0",
    ])

    message = status_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF

    return message.encode("utf-8")


def build_error_response(status_code, reason, call_id, from_tag, cseq, method,
                         local_ip, local_sip_port, peer_ip, peer_sip_port,
                         via_header=None):
    """
    Construct a SIP error response (4xx or 5xx).

    Per RFC 3261 §21.4/21.5, the server responds with an error code
    when a request cannot be processed.

    Returns:
        bytes: Encoded error response message.
    """
    status_line = f"{SIP_VERSION} {status_code} {reason}"

    headers = []
    if via_header:
        headers.append(f"Via: {via_header}")
    else:
        headers.append(f"Via: {SIP_VERSION}/UDP {peer_ip}:{peer_sip_port}")

    headers.extend([
        f"To: <sip:peer@{local_ip}:{local_sip_port}>",
        f"From: <sip:caller@{peer_ip}:{peer_sip_port}>;tag={from_tag}",
        f"Call-ID: {call_id}",
        f"CSeq: {cseq} {method}",
        "Content-Length: 0",
    ])

    message = status_line + CRLF
    message += CRLF.join(headers) + CRLF
    message += CRLF

    return message.encode("utf-8")


# ─── SIP Message Parser ────────────────────────────────────────────────────────

def parse_sip_message(data):
    """
    Parse a raw SIP message (bytes) into its components.

    Per RFC 3261 §7, a SIP message consists of:
        - A start line (request-line or status-line)
        - One or more header fields
        - An empty line (CRLF) indicating end of headers
        - An optional message body

    Args:
        data: Raw bytes received from the UDP socket.

    Returns:
        dict: {
            "type":        "request" or "response",
            "method":      str (e.g., "INVITE", "ACK", "BYE") — for requests,
            "status_code": int (e.g., 200, 404) — for responses,
            "reason":      str (e.g., "OK") — for responses,
            "request_uri": str — for requests,
            "headers":     dict of header_name → value (case-insensitive keys),
            "body":        str (SDP body or empty string),
            "raw":         str (original message for logging),
        }
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None

    result = {
        "type": None,
        "method": None,
        "status_code": None,
        "reason": None,
        "request_uri": None,
        "headers": {},
        "body": "",
        "raw": text,
    }

    # Split headers from body at the blank line (CRLF CRLF)
    if "\r\n\r\n" in text:
        header_section, body = text.split("\r\n\r\n", 1)
    elif "\n\n" in text:
        header_section, body = text.split("\n\n", 1)
    else:
        header_section = text
        body = ""

    result["body"] = body

    # Split into lines
    lines = header_section.replace("\r\n", "\n").split("\n")
    if not lines:
        return None

    # Parse start line
    start_line = lines[0].strip()

    if start_line.startswith("SIP/"):
        # ── Response: "SIP/2.0 200 OK" ──
        result["type"] = "response"
        parts = start_line.split(" ", 2)
        if len(parts) >= 2:
            result["status_code"] = int(parts[1])
            result["reason"] = parts[2] if len(parts) > 2 else ""
    else:
        # ── Request: "INVITE sip:peer@host SIP/2.0" ──
        result["type"] = "request"
        parts = start_line.split(" ", 2)
        if len(parts) >= 3:
            result["method"] = parts[0]
            result["request_uri"] = parts[1]

    # Parse headers (case-insensitive storage)
    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            name, value = line.split(":", 1)
            # Store with lowercase key for easy lookup, preserve value
            result["headers"][name.strip().lower()] = value.strip()

    return result


def get_header(parsed_msg, header_name):
    """
    Retrieve a header value by name (case-insensitive).

    Args:
        parsed_msg:  Result from parse_sip_message().
        header_name: Header name (e.g., "Call-ID", "CSeq").

    Returns:
        str or None: The header value, or None if not found.
    """
    return parsed_msg["headers"].get(header_name.lower())
