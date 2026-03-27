"""
client.py — P2P VoIP Client Orchestrator

Main entry point for the peer-to-peer VoIP application. Implements the
complete call lifecycle using manually constructed SIP, SDP, RTP, and
RTCP packets over UDP.

Call Flow (per RFC 3261 §4):
    Caller                                  Callee
      |  ──── INVITE + SDP (offer) ────▶      |
      |  ◀──── 200 OK + SDP (answer) ───      |
      |  ──── ACK ────────────────────▶       |
      |  ◀════ RTP Media (bidirectional) ════▶ |
      |  ◀──── RTCP SR (periodic) ────▶       |
      |  ──── BYE ────────────────────▶       |
      |  ◀──── 200 OK (BYE) ──────────       |

Usage:
    # Callee (starts listening first):
    python client.py --mode callee --peer-ip 127.0.0.1 --peer-port 5060

    # Caller (initiates the call):
    python client.py --mode caller --peer-ip 127.0.0.1 --peer-port 5061 \\
                     --wav test.wav

    # Full-duplex with mic:
    python client.py --mode caller --peer-ip 127.0.0.1 --peer-port 5061 \\
                     --mic --full-duplex

References:
    RFC 3261 (SIP), RFC 4566 (SDP), RFC 3550 (RTP/RTCP), RFC 3551 (RTP Profile)
"""

import sys
import os
import socket
import threading
import time
import argparse
import signal

# ── Import our protocol modules ──
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sip_handler import (
    build_invite, build_200_ok, build_ack, build_bye,
    build_200_ok_bye, build_error_response,
    parse_sip_message, get_header,
)
from sdp_handler import (
    build_sdp, parse_sdp,
    CODEC_PCMU, CODEC_L16, CODEC_TABLE,
    get_frame_size, get_timestamp_increment,
)
from rtp_handler import RTPSequencer, parse_rtp_packet
from rtcp_handler import (
    build_sender_report, parse_sender_report, format_sr_log,
    RTCP_INTERVAL_SECONDS,
)
from audio_handler import WavReader, MicCapture, AudioPlayer


# ─── Logging Helpers ────────────────────────────────────────────────────────────

def log_sip(direction, msg_text, addr=None):
    """Pretty-print a SIP message with direction arrow."""
    arrow = "◀──" if direction == "recv" else "──▶"
    peer = f" {addr[0]}:{addr[1]}" if addr else ""
    # Show first line of the SIP message
    first_line = msg_text.split("\r\n")[0] if "\r\n" in msg_text else msg_text.split("\n")[0]
    print(f"\n[SIP] {arrow}{peer}  {first_line}")
    # Print full message with indentation
    for line in msg_text.strip().split("\n"):
        print(f"      {line.strip()}")
    print()


# ─── VoIP Session ───────────────────────────────────────────────────────────────

class VoIPSession:
    """
    Manages a complete VoIP call session including SIP signaling,
    RTP media streaming, and RTCP statistics reporting.

    Threading model:
        - Main thread:     SIP signaling (INVITE/200/ACK/BYE)
        - RTP send thread: Reads audio and sends RTP packets
        - RTP recv thread: Receives RTP packets and plays audio
        - RTCP send thread: Periodically sends Sender Reports
        - RTCP recv thread: Receives and logs Sender Reports
    """

    def __init__(self, args):
        """
        Initialize the VoIP session from parsed CLI arguments.
        """
        self.mode = args.mode           # "caller" or "callee"
        self.local_ip = args.local_ip
        self.sip_port = args.sip_port
        self.peer_ip = args.peer_ip
        self.peer_port = args.peer_port
        self.rtp_port = args.rtp_port
        self.rtcp_port = self.rtp_port + 1  # RTCP = RTP + 1 (RFC 3550 §11)
        self.wav_file = args.wav
        self.use_mic = args.mic
        self.full_duplex = args.full_duplex
        self.codec_name = args.codec.upper()

        # Select codec
        if self.codec_name == "PCMU":
            self.codec = CODEC_PCMU
        elif self.codec_name == "L16":
            self.codec = CODEC_L16
        else:
            print(f"[ERROR] Unknown codec: {self.codec_name}. Using PCMU.")
            self.codec = CODEC_PCMU

        # ── Session state ──
        self.running = False
        self.call_established = False
        self.call_id = None
        self.from_tag = None
        self.to_tag = None
        self.cseq = 1

        # ── Remote media parameters (populated from SDP answer) ──
        self.remote_rtp_ip = None
        self.remote_rtp_port = None
        self.remote_rtcp_port = None
        self.negotiated_codec = None

        # ── Sockets ──
        self.sip_socket = None
        self.rtp_socket = None
        self.rtcp_socket = None

        # ── Audio I/O ──
        self.audio_source = None   # WavReader or MicCapture
        self.audio_player = None   # AudioPlayer

        # ── RTP sequencer ──
        self.rtp_sequencer = None

        # ── Threads ──
        self.threads = []

    def start(self):
        """
        Start the VoIP session based on the configured mode.
        """
        print(f"[MAIN] Starting VoIP client in {self.mode.upper()} mode")
        print(f"[MAIN] Local:  {self.local_ip}:{self.sip_port} "
              f"(RTP: {self.rtp_port}, RTCP: {self.rtcp_port})")
        print(f"[MAIN] Peer:   {self.peer_ip}:{self.peer_port}")
        print(f"[MAIN] Codec:  {self.codec['name']} "
              f"({self.codec['clock_rate']} Hz)")

        self.running = True

        # ── Create UDP sockets ──
        self._create_sockets()

        try:
            if self.mode == "caller":
                self._run_caller()
            else:
                self._run_callee()
        except KeyboardInterrupt:
            print("\n[MAIN] Interrupted by user (Ctrl+C)")
            self._send_bye()
        except Exception as e:
            print(f"[ERROR] Unexpected error: {e}")
        finally:
            self.shutdown()

    def _create_sockets(self):
        """Create and bind UDP sockets for SIP, RTP, and RTCP."""
        # SIP socket
        self.sip_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sip_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sip_socket.bind((self.local_ip, self.sip_port))
        self.sip_socket.settimeout(1.0)  # 1-second timeout for polling

        # RTP socket
        self.rtp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.rtp_socket.bind((self.local_ip, self.rtp_port))
        self.rtp_socket.settimeout(1.0)

        # RTCP socket (RTP port + 1 per RFC 3550 §11)
        self.rtcp_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtcp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.rtcp_socket.bind((self.local_ip, self.rtcp_port))
        self.rtcp_socket.settimeout(1.0)

        print(f"[NET]  Sockets bound — SIP:{self.sip_port} "
              f"RTP:{self.rtp_port} RTCP:{self.rtcp_port}")

    # ═══════════════════════════════════════════════════════════════════════════
    # Phase A: SIP Signaling — Caller
    # ═══════════════════════════════════════════════════════════════════════════

    def _run_caller(self):
        """
        Execute the caller's SIP signaling flow:
            1. Send INVITE + SDP
            2. Wait for 200 OK + SDP
            3. Send ACK
            4. Start media streams
            5. Wait for BYE or user interrupt
        """
        print("\n[SIP] ═══ Phase A: Call Setup (Caller) ═══")

        # ── Build our SDP offer ──
        sdp_offer = build_sdp(self.local_ip, self.rtp_port, [self.codec])

        # ── Send INVITE ──
        invite_msg, self.call_id, self.from_tag, branch = build_invite(
            self.local_ip, self.sip_port,
            self.peer_ip, self.peer_port,
            sdp_offer,
        )
        self.sip_socket.sendto(invite_msg, (self.peer_ip, self.peer_port))
        log_sip("send", invite_msg.decode("utf-8"),
                (self.peer_ip, self.peer_port))

        # ── Wait for 200 OK ──
        print("[SIP] Waiting for 200 OK from callee...")
        response = self._wait_for_sip_response(timeout=30)

        if response is None:
            print("[SIP] ERROR: Timeout waiting for response")
            return

        if response["type"] == "response":
            status = response["status_code"]

            if 400 <= status < 700:
                # ── Handle SIP error responses (4xx, 5xx, 6xx) ──
                print(f"[SIP] ERROR: Received {status} {response['reason']}")
                return

            if status != 200:
                print(f"[SIP] WARNING: Unexpected status {status}")
                return

        # ── Parse the SDP answer from 200 OK ──
        sdp_info = parse_sdp(response["body"])
        self.remote_rtp_ip = sdp_info["remote_ip"]
        self.remote_rtp_port = sdp_info["rtp_port"]
        self.remote_rtcp_port = self.remote_rtp_port + 1

        # Negotiate codec (use first matching)
        self._negotiate_codec(sdp_info)

        # Extract To tag from response
        to_header = get_header(response, "to")
        if to_header and "tag=" in to_header:
            self.to_tag = to_header.split("tag=")[1].split(";")[0].strip()

        print(f"[SIP] Remote media: {self.remote_rtp_ip}:{self.remote_rtp_port}")
        print(f"[SIP] Negotiated codec: {self.negotiated_codec['name']}")

        # ── Send ACK ──
        ack_msg = build_ack(
            self.local_ip, self.sip_port,
            self.peer_ip, self.peer_port,
            self.call_id, self.from_tag,
        )
        self.sip_socket.sendto(ack_msg, (self.peer_ip, self.peer_port))
        log_sip("send", ack_msg.decode("utf-8"),
                (self.peer_ip, self.peer_port))

        self.call_established = True
        print("[SIP] ═══ Call Established ═══\n")

        # ── Phase B & C: Start media and RTCP ──
        self._start_media_streams()

        # ── Phase D: Wait for call to end ──
        self._wait_for_call_end()

    # ═══════════════════════════════════════════════════════════════════════════
    # Phase A: SIP Signaling — Callee
    # ═══════════════════════════════════════════════════════════════════════════

    def _run_callee(self):
        """
        Execute the callee's SIP signaling flow:
            1. Wait for INVITE
            2. Parse SDP offer
            3. Send 200 OK + SDP answer
            4. Wait for ACK
            5. Start media streams
            6. Wait for BYE or user interrupt
        """
        print("\n[SIP] ═══ Phase A: Waiting for Call (Callee) ═══")
        print("[SIP] Listening for INVITE...")

        # ── Wait for INVITE ──
        invite = self._wait_for_sip_request("INVITE", timeout=300)
        if invite is None:
            print("[SIP] ERROR: Timeout waiting for INVITE")
            return

        # Extract dialog parameters from INVITE
        self.call_id = get_header(invite, "call-id")
        from_header = get_header(invite, "from")
        if from_header and "tag=" in from_header:
            self.from_tag = from_header.split("tag=")[1].split(";")[0].strip()
        via_header = get_header(invite, "via")

        # Extract CSeq
        cseq_header = get_header(invite, "cseq")
        if cseq_header:
            self.cseq = int(cseq_header.split()[0])

        # ── Parse SDP offer ──
        sdp_info = parse_sdp(invite["body"])
        self.remote_rtp_ip = sdp_info["remote_ip"]
        self.remote_rtp_port = sdp_info["rtp_port"]
        self.remote_rtcp_port = self.remote_rtp_port + 1

        # Negotiate codec
        self._negotiate_codec(sdp_info)

        print(f"[SIP] Remote media: {self.remote_rtp_ip}:{self.remote_rtp_port}")
        print(f"[SIP] Negotiated codec: {self.negotiated_codec['name']}")

        # ── Validate the request ──
        if not self.call_id or not invite["body"]:
            # Send 400 Bad Request (RFC 3261 §21.4.1)
            err = build_error_response(
                400, "Bad Request", self.call_id or "", self.from_tag or "",
                self.cseq, "INVITE",
                self.local_ip, self.sip_port, self.peer_ip, self.peer_port,
                via_header,
            )
            self.sip_socket.sendto(err, (self.peer_ip, self.peer_port))
            log_sip("send", err.decode("utf-8"))
            return

        # ── Build and send 200 OK with our SDP answer ──
        sdp_answer = build_sdp(self.local_ip, self.rtp_port,
                               [self.negotiated_codec])
        ok_msg, self.to_tag = build_200_ok(
            self.local_ip, self.sip_port,
            self.peer_ip, self.peer_port,
            sdp_answer, self.call_id, self.from_tag,
            cseq=self.cseq, via_header=via_header,
        )
        self.sip_socket.sendto(ok_msg, (self.peer_ip, self.peer_port))
        log_sip("send", ok_msg.decode("utf-8"),
                (self.peer_ip, self.peer_port))

        # ── Wait for ACK ──
        print("[SIP] Waiting for ACK...")
        ack = self._wait_for_sip_request("ACK", timeout=30)
        if ack is None:
            print("[SIP] WARNING: Timeout waiting for ACK, proceeding anyway")

        self.call_established = True
        print("[SIP] ═══ Call Established ═══\n")

        # ── Phase B & C: Start media and RTCP ──
        self._start_media_streams()

        # ── Phase D: Wait for call to end ──
        self._wait_for_call_end()

    # ═══════════════════════════════════════════════════════════════════════════
    # SIP Helpers
    # ═══════════════════════════════════════════════════════════════════════════

    def _wait_for_sip_response(self, timeout=30):
        """Wait for a SIP response on the SIP socket."""
        deadline = time.time() + timeout
        while self.running and time.time() < deadline:
            try:
                data, addr = self.sip_socket.recvfrom(65535)
                parsed = parse_sip_message(data)
                if parsed and parsed["type"] == "response":
                    log_sip("recv", parsed["raw"], addr)
                    return parsed
            except socket.timeout:
                continue
            except Exception as e:
                print(f"[SIP] Error receiving: {e}")
                continue
        return None

    def _wait_for_sip_request(self, method, timeout=30):
        """Wait for a specific SIP request method on the SIP socket."""
        deadline = time.time() + timeout
        while self.running and time.time() < deadline:
            try:
                data, addr = self.sip_socket.recvfrom(65535)
                parsed = parse_sip_message(data)
                if parsed is None:
                    continue

                log_sip("recv", parsed["raw"], addr)

                if parsed["type"] == "request":
                    if parsed["method"] == method:
                        return parsed
                    elif parsed["method"] == "BYE":
                        # Handle BYE received at any time
                        self._handle_bye(parsed)
                        return None
                    else:
                        # Unknown method → 405 Method Not Allowed
                        err = build_error_response(
                            405, "Method Not Allowed",
                            get_header(parsed, "call-id") or "",
                            self.from_tag or "", self.cseq,
                            parsed["method"],
                            self.local_ip, self.sip_port,
                            self.peer_ip, self.peer_port,
                        )
                        self.sip_socket.sendto(
                            err, (self.peer_ip, self.peer_port))

            except socket.timeout:
                continue
            except Exception as e:
                print(f"[SIP] Error receiving: {e}")
                continue
        return None

    def _negotiate_codec(self, sdp_info):
        """
        Negotiate a codec based on the remote SDP offer/answer.
        Uses the first codec that we support.
        """
        for remote_codec in sdp_info.get("codecs", []):
            if remote_codec["name"] == self.codec["name"]:
                self.negotiated_codec = self.codec
                return

        # If our preferred codec isn't offered, use the first one we know about
        for remote_codec in sdp_info.get("codecs", []):
            pt = remote_codec.get("payload_type")
            if pt in CODEC_TABLE:
                self.negotiated_codec = CODEC_TABLE[pt]
                return

        # Fallback to our codec
        self.negotiated_codec = self.codec
        print("[SIP] WARNING: No common codec found, using local preference")

    def _handle_bye(self, parsed_bye):
        """Handle an incoming BYE request."""
        print("[SIP] ═══ Phase D: Call Teardown (BYE received) ═══")

        # Send 200 OK for BYE
        via_header = get_header(parsed_bye, "via")
        cseq_header = get_header(parsed_bye, "cseq")
        cseq_num = int(cseq_header.split()[0]) if cseq_header else self.cseq

        ok_msg = build_200_ok_bye(
            self.call_id, self.from_tag, self.to_tag or "", cseq_num,
            self.local_ip, self.sip_port, self.peer_ip, self.peer_port,
            via_header,
        )
        self.sip_socket.sendto(ok_msg, (self.peer_ip, self.peer_port))
        log_sip("send", ok_msg.decode("utf-8"))

        self.call_established = False
        self.running = False

    def _send_bye(self):
        """Send a BYE request to terminate the call."""
        if not self.call_id:
            return

        print("[SIP] ═══ Phase D: Call Teardown (sending BYE) ═══")
        self.cseq += 1
        bye_msg = build_bye(
            self.local_ip, self.sip_port,
            self.peer_ip, self.peer_port,
            self.call_id, self.from_tag,
            cseq=self.cseq,
        )
        try:
            self.sip_socket.sendto(bye_msg, (self.peer_ip, self.peer_port))
            log_sip("send", bye_msg.decode("utf-8"),
                    (self.peer_ip, self.peer_port))

            # Wait briefly for 200 OK
            resp = self._wait_for_sip_response(timeout=5)
            if resp and resp["status_code"] == 200:
                print("[SIP] BYE acknowledged (200 OK)")
        except Exception as e:
            print(f"[SIP] Error sending BYE: {e}")

        self.call_established = False
        self.running = False

    # ═══════════════════════════════════════════════════════════════════════════
    # Phase B: RTP Media Streaming
    # ═══════════════════════════════════════════════════════════════════════════

    def _start_media_streams(self):
        """
        Start RTP and RTCP threads based on the session configuration.

        Threading layout:
            - rtp_send_thread:  Reads audio → builds RTP → sends UDP
            - rtp_recv_thread:  Receives UDP → parses RTP → plays audio
            - rtcp_send_thread: Periodically sends SR packets
            - rtcp_recv_thread: Receives and logs SR packets
            - sip_listen_thread: Listens for BYE during the call
        """
        print("[MEDIA] ═══ Phase B: Starting Media Streams ═══")

        codec = self.negotiated_codec

        # ── Initialize RTP sequencer ──
        ts_increment = get_timestamp_increment(codec)
        self.rtp_sequencer = RTPSequencer(
            payload_type=codec["payload_type"],
            timestamp_increment=ts_increment,
        )

        # ── Determine what we're sending ──
        should_send = False

        if self.mode == "caller":
            # Caller always sends (wav or mic)
            should_send = True
        elif self.full_duplex:
            # In full-duplex, callee also sends (mic)
            should_send = True

        # ── Audio source (for sending) ──
        if should_send:
            if self.use_mic:
                self.audio_source = MicCapture(codec)
                self.audio_source.start()
            elif self.wav_file:
                self.audio_source = WavReader(self.wav_file, codec)
            else:
                print("[AUDIO] No audio source specified. Send disabled.")
                should_send = False

        # ── Audio player (for receiving) ──
        should_receive = True  # Both sides can receive
        if should_receive:
            try:
                self.audio_player = AudioPlayer(codec)
                self.audio_player.start()
            except Exception as e:
                print(f"[AUDIO] Cannot start player: {e}")
                self.audio_player = None

        # ── Start threads ──
        if should_send:
            t = threading.Thread(target=self._rtp_send_loop, daemon=True,
                                 name="rtp-send")
            t.start()
            self.threads.append(t)

        if should_receive:
            t = threading.Thread(target=self._rtp_recv_loop, daemon=True,
                                 name="rtp-recv")
            t.start()
            self.threads.append(t)

        # Phase C: RTCP
        if should_send:
            t = threading.Thread(target=self._rtcp_send_loop, daemon=True,
                                 name="rtcp-send")
            t.start()
            self.threads.append(t)

        t = threading.Thread(target=self._rtcp_recv_loop, daemon=True,
                             name="rtcp-recv")
        t.start()
        self.threads.append(t)

        # SIP listener (for BYE during call)
        t = threading.Thread(target=self._sip_listen_loop, daemon=True,
                             name="sip-listen")
        t.start()
        self.threads.append(t)

        print(f"[MEDIA] {len(self.threads)} threads started")

    def _rtp_send_loop(self):
        """
        RTP sending thread: reads audio frames and sends RTP packets.

        Per RFC 3550 §5.1:
            - Packets are sent at regular intervals (frame_duration_ms)
            - Sequence number increments by 1 per packet
            - Timestamp increments by frame_size in sampling periods
        """
        codec = self.negotiated_codec
        frame_duration_s = codec["frame_duration_ms"] / 1000.0
        frame_count = 0
        marker = True  # First packet gets marker bit (talkspurt, RFC 3551 §4.1)

        print(f"[RTP]  Send loop started → "
              f"{self.remote_rtp_ip}:{self.remote_rtp_port}")

        while self.running and self.call_established:
            send_time = time.time()

            # Read the next audio frame
            chunk = self.audio_source.read_chunk()
            if chunk is None:
                if hasattr(self.audio_source, 'is_finished') and \
                        self.audio_source.is_finished:
                    print("[RTP]  Audio source finished")
                    break
                continue

            # Build and send the RTP packet
            packet = self.rtp_sequencer.next_packet(chunk, marker=marker)
            marker = False  # Only first packet has marker

            try:
                self.rtp_socket.sendto(
                    packet,
                    (self.remote_rtp_ip, self.remote_rtp_port),
                )
            except Exception as e:
                print(f"[RTP]  Send error: {e}")
                continue

            frame_count += 1
            if frame_count % 500 == 0:
                print(f"[RTP]  Sent {frame_count} packets "
                      f"(seq={self.rtp_sequencer.sequence_number}, "
                      f"ts={self.rtp_sequencer.timestamp})")

            # ── Pace the sending to match real-time ──
            elapsed = time.time() - send_time
            sleep_time = frame_duration_s - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

        print(f"[RTP]  Send loop ended ({frame_count} packets total)")

        # If this was a WAV file that finished, initiate teardown
        if hasattr(self.audio_source, 'is_finished') and \
                self.audio_source.is_finished:
            time.sleep(0.5)  # Let final packets arrive
            self._send_bye()

    def _rtp_recv_loop(self):
        """
        RTP receiving thread: receives packets, strips headers, plays audio.

        Per RFC 3550 §5.1, we validate the version field and extract
        the payload for playback.
        """
        packet_count = 0
        print("[RTP]  Receive loop started")

        while self.running and self.call_established:
            try:
                data, addr = self.rtp_socket.recvfrom(65535)
            except socket.timeout:
                continue
            except Exception as e:
                if self.running:
                    print(f"[RTP]  Recv error: {e}")
                continue

            # Parse the RTP packet
            parsed = parse_rtp_packet(data)
            if parsed is None:
                continue

            # Play the audio payload
            if self.audio_player and parsed["payload"]:
                self.audio_player.play(parsed["payload"])

            packet_count += 1
            if packet_count % 500 == 0:
                print(f"[RTP]  Received {packet_count} packets "
                      f"(seq={parsed['sequence_number']}, "
                      f"ssrc=0x{parsed['ssrc']:08X})")

        print(f"[RTP]  Receive loop ended ({packet_count} packets total)")

    # ═══════════════════════════════════════════════════════════════════════════
    # Phase C: RTCP Statistics
    # ═══════════════════════════════════════════════════════════════════════════

    def _rtcp_send_loop(self):
        """
        RTCP sending thread: periodically sends Sender Reports.

        Per RFC 3550 §6.2, RTCP packets are sent at a regular interval
        (default 5 seconds) to report transmission statistics.
        """
        print(f"[RTCP] Send loop started (interval: {RTCP_INTERVAL_SECONDS}s)")

        while self.running and self.call_established:
            time.sleep(RTCP_INTERVAL_SECONDS)

            if not self.running or not self.call_established:
                break
            if self.rtp_sequencer is None:
                continue

            # Build and send Sender Report
            sr_packet = build_sender_report(
                ssrc=self.rtp_sequencer.ssrc,
                rtp_timestamp=self.rtp_sequencer.timestamp,
                packets_sent=self.rtp_sequencer.packets_sent,
                octets_sent=self.rtp_sequencer.octets_sent,
            )

            try:
                self.rtcp_socket.sendto(
                    sr_packet,
                    (self.remote_rtp_ip, self.remote_rtcp_port),
                )
                print(f"[RTCP] Sent SR: {self.rtp_sequencer.packets_sent} pkts, "
                      f"{self.rtp_sequencer.octets_sent} bytes")
            except Exception as e:
                print(f"[RTCP] Send error: {e}")

        print("[RTCP] Send loop ended")

    def _rtcp_recv_loop(self):
        """
        RTCP receiving thread: receives and logs Sender Reports.
        """
        print("[RTCP] Receive loop started")

        while self.running and self.call_established:
            try:
                data, addr = self.rtcp_socket.recvfrom(65535)
            except socket.timeout:
                continue
            except Exception as e:
                if self.running:
                    print(f"[RTCP] Recv error: {e}")
                continue

            # Parse the Sender Report
            sr = parse_sender_report(data)
            if sr:
                print(format_sr_log(sr))

        print("[RTCP] Receive loop ended")

    # ═══════════════════════════════════════════════════════════════════════════
    # SIP Listener (during call)
    # ═══════════════════════════════════════════════════════════════════════════

    def _sip_listen_loop(self):
        """Listen for BYE or other SIP messages during an active call."""
        while self.running and self.call_established:
            try:
                data, addr = self.sip_socket.recvfrom(65535)
                parsed = parse_sip_message(data)
                if parsed is None:
                    continue

                if parsed["type"] == "request":
                    if parsed["method"] == "BYE":
                        log_sip("recv", parsed["raw"], addr)
                        self._handle_bye(parsed)
                        break
                    else:
                        log_sip("recv", parsed["raw"], addr)
            except socket.timeout:
                continue
            except Exception:
                if self.running:
                    continue
                break

    # ═══════════════════════════════════════════════════════════════════════════
    # Call End & Cleanup
    # ═══════════════════════════════════════════════════════════════════════════

    def _wait_for_call_end(self):
        """Block until the call ends (BYE received, audio finished, or Ctrl+C)."""
        print("[MAIN] Call active. Press Ctrl+C to hang up.\n")
        try:
            while self.running and self.call_established:
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("\n[MAIN] Interrupted by user")
            self._send_bye()

    def shutdown(self):
        """
        Phase D: Clean shutdown — stop all threads, close sockets,
        release audio resources.
        """
        print("\n[MAIN] ═══ Shutting Down ═══")
        self.running = False
        self.call_established = False

        # Wait for threads to finish
        for t in self.threads:
            t.join(timeout=3)

        # Close audio resources
        if self.audio_source:
            if hasattr(self.audio_source, 'close'):
                self.audio_source.close()
            elif hasattr(self.audio_source, 'stop'):
                self.audio_source.stop()

        if self.audio_player:
            self.audio_player.close()

        # Close sockets
        for sock in [self.sip_socket, self.rtp_socket, self.rtcp_socket]:
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass

        print("[MAIN] All resources released. Goodbye!")


# ─── CLI Argument Parser ───────────────────────────────────────────────────────

def parse_args():
    """
    Parse command-line arguments.

    Examples:
        python client.py --mode callee --peer-ip 127.0.0.1 --peer-port 5060

        python client.py --mode caller --peer-ip 127.0.0.1 --peer-port 5061 \\
                         --wav test.wav --codec PCMU

        python client.py --mode caller --peer-ip 192.168.1.10 --peer-port 5061 \\
                         --mic --full-duplex --codec L16
    """
    parser = argparse.ArgumentParser(
        description="P2P VoIP Client — SIP/SDP/RTP/RTCP over UDP",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  Callee: python client.py --mode callee --local-ip 127.0.0.1 "
            "--sip-port 5061 --peer-ip 127.0.0.1 --peer-port 5060\n"
            "  Caller: python client.py --mode caller --local-ip 127.0.0.1 "
            "--sip-port 5060 --peer-ip 127.0.0.1 --peer-port 5061 "
            "--wav test.wav\n"
        ),
    )

    # Required arguments
    parser.add_argument(
        "--mode", required=True, choices=["caller", "callee"],
        help="Role: 'caller' initiates the call, 'callee' waits for it",
    )
    parser.add_argument(
        "--peer-ip", required=True,
        help="IP address of the other client",
    )
    parser.add_argument(
        "--peer-port", required=True, type=int,
        help="SIP port of the other client",
    )

    # Optional arguments
    parser.add_argument(
        "--local-ip", default="127.0.0.1",
        help="Local IP address to bind to (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--sip-port", default=5060, type=int,
        help="Local SIP port (default: 5060)",
    )
    parser.add_argument(
        "--rtp-port", default=5004, type=int,
        help="Local RTP port (default: 5004). RTCP uses RTP+1.",
    )
    parser.add_argument(
        "--wav", default=None,
        help="Path to a .wav file to send as audio (caller mode)",
    )
    parser.add_argument(
        "--codec", default="PCMU", choices=["PCMU", "L16", "pcmu", "l16"],
        help="Audio codec: PCMU (G.711 µ-law, 8kHz) or L16 (Linear PCM, 44.1kHz). "
             "Default: PCMU",
    )

    # Bonus features
    parser.add_argument(
        "--mic", action="store_true",
        help="[BONUS] Use microphone input instead of a WAV file",
    )
    parser.add_argument(
        "--full-duplex", action="store_true",
        help="[BONUS] Enable full-duplex (bidirectional audio). "
             "Both clients send and receive simultaneously.",
    )

    args = parser.parse_args()

    # Validation
    if args.mode == "caller" and not args.wav and not args.mic:
        parser.error("Caller mode requires --wav <file> or --mic")

    if args.wav and not os.path.isfile(args.wav):
        parser.error(f"WAV file not found: {args.wav}")

    return args


# ─── Entry Point ────────────────────────────────────────────────────────────────

def main():
    """Main entry point for the VoIP client."""
    print("╔══════════════════════════════════════════════════════╗")
    print("║      P2P VoIP Client — RFC 3261/4566/3550/3551      ║")
    print("╚══════════════════════════════════════════════════════╝")
    print()

    args = parse_args()
    session = VoIPSession(args)
    session.start()


if __name__ == "__main__":
    main()
