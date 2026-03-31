# NSCOM01 Code Defense — Q&A Guide

> This document contains every question a panelist might ask during your defense,
> organized by rubric category. Each question is followed by the **expected answer**
> with exact file and line references from your codebase.

---

## 1. SIP Handshake (8 pts)

### Q1.1: Walk me through the complete SIP three-way handshake. Where in the code does each step happen?

**Answer:**

The three-way handshake is INVITE → 200 OK → ACK, following RFC 3261 §13.

| Step | Who | Code Location | Function |
|------|-----|---------------|----------|
| **INVITE** | Caller sends | `client.py` lines 216–224 | `_run_caller()` calls `build_invite()` then `sip_socket.sendto()` |
| **200 OK** | Callee sends | `client.py` lines 342–353 | `_run_callee()` calls `build_200_ok()` then `sip_socket.sendto()` |
| **ACK** | Caller sends | `client.py` lines 264–271 | `_run_caller()` calls `build_ack()` then `sip_socket.sendto()` |

On the callee side, the INVITE is received in `_wait_for_sip_request("INVITE", ...)` at line 300.
The ACK is received in `_wait_for_sip_request("ACK", ...)` at line 357.

---

### Q1.2: What are the *mandatory* SIP headers you include in your INVITE, and which RFC sections mandate them?

**Answer:**

Per RFC 3261 §8.1.1, every SIP request MUST contain these headers. They are built in `sip_handler.py` lines 85–95 (`build_invite`):

| Header | RFC Section | Value in Code |
|--------|-------------|---------------|
| **Via** | §8.1.1.7 | `SIP/2.0/UDP <local_ip>:<port>;branch=z9hG4bK...` |
| **Max-Forwards** | §8.1.1.6 | `70` (hop limit to prevent infinite loops) |
| **To** | §8.1.1.2 | `<sip:peer@<peer_ip>:<peer_port>>` |
| **From** | §8.1.1.3 | `<sip:caller@<local_ip>:<local_port>>;tag=<random>` |
| **Call-ID** | §8.1.1.4 | `<uuid_hex>@<local_ip>` — globally unique per dialog |
| **CSeq** | §8.1.1.5 | `1 INVITE` — sequence number + method |
| **Contact** | §8.1.1.8 | `<sip:caller@<local_ip>:<local_port>>` |
| **Content-Type** | §7.4 | `application/sdp` (since body is SDP) |
| **Content-Length** | §7.4 | Byte count of SDP body |

---

### Q1.3: Why does your Via branch parameter start with `z9hG4bK`? What would happen if it didn't?

**Answer:**

Per RFC 3261 §8.1.1.7, the branch parameter MUST start with the magic cookie `z9hG4bK`. This tells proxies and UAS that the request is compliant with RFC 3261 (as opposed to RFC 2543). If it didn't start with this cookie, the receiving party might fall back to RFC 2543 transaction matching, which uses a much more complex algorithm comparing the entire set of To tag, From tag, Call-ID, CSeq, Via, and Request-URI.

Code: `sip_handler.py` line 49:
```python
return f"z9hG4bK{uuid.uuid4().hex[:12]}"
```

---

### Q1.4: Why is SIP sent over UDP in your implementation instead of TCP? Isn't UDP unreliable?

**Answer:**

RFC 3261 §18.1 allows SIP over both UDP and TCP. We chose UDP because:

1. **The project rubric explicitly specifies UDP** for real-time audio streaming.
2. **SIP messages are small** (a few hundred bytes), well within a single UDP datagram (no fragmentation risk).
3. **In a real deployment**, SIP over UDP uses a retry timer (Timer A, RFC 3261 §17.1.1.2) to retransmit the INVITE if no response arrives. Our code uses a simpler polling loop with a 30-second timeout (`_wait_for_sip_response(timeout=30)` in `client.py` line 228).

The trade-off is that if the INVITE is lost, the connection fails. In a production system, you'd implement Timer A with exponential back-off. For a proof-of-concept on localhost/LAN, this is acceptable.

---

### Q1.5: Your callee echoes back the Via header from the INVITE in the 200 OK. Why is this required?

**Answer:**

Per RFC 3261 §8.2.6.2, a UAS MUST copy all Via header fields from the request into the response *in the same order*. This is because the Via header is used for response routing — the response follows the Via chain back to the UAC. If the Via were not echoed, the response could not be routed correctly through any proxies.

Code: `sip_handler.py` lines 138–144 (`build_200_ok`):
```python
if via_header:
    headers.append(f"Via: {via_header}")
else:
    headers.append(f"Via: {SIP_VERSION}/UDP {peer_ip}:{peer_sip_port}")
```

---

### Q1.6: How does your code generate the Call-ID, and why must it be globally unique?

**Answer:**

The Call-ID is generated in `sip_handler.py` line 34:
```python
return f"{uuid.uuid4().hex[:16]}@{local_ip}"
```

Per RFC 3261 §8.1.1.4, the Call-ID MUST be globally unique. It identifies a particular invitation or all registrations of a particular client. The format `<unique>@<host>` is recommended. I use a 16-character UUID hex string to ensure statistical uniqueness. Two different calls will never collide, which is critical because the Call-ID is used (along with From/To tags) to match requests and responses to a specific dialog.

---

### Q1.7: What happens if the callee receives a request with a method it doesn't understand during the handshake?

**Answer:**

In `client.py` lines 411–421, within `_wait_for_sip_request()`, if the received method doesn't match what we're waiting for and it's not a BYE, we send a **405 Method Not Allowed** error response using `build_error_response()`. This follows RFC 3261 §21.4.6, which states that the server MUST generate a 405 response when it understands the request but the method isn't supported.

---

## 2. SDP Negotiation (5 pts)

### Q2.1: Show me the SDP body your code embeds in the INVITE. Walk me through every line and its RFC reference.

**Answer:**

Built in `sdp_handler.py` lines 104–130 (`build_sdp`). Example output:

```
v=0                                    ← Protocol version (always 0, RFC 4566 §5.1)
o=- 1711843200 1711843200 IN IP4 127.0.0.1  ← Origin: session-id, version, net type, addr (§5.2)
s=VoIP Call                            ← Session name (§5.3, mandatory)
c=IN IP4 127.0.0.1                     ← Connection data: where to send media (§5.7)
t=0 0                                  ← Timing: 0 0 means permanent/unbounded session (§5.9)
m=audio 5004 RTP/AVP 11               ← Media: type=audio, port=5004, transport=RTP/AVP, PT=11 (§5.14)
a=rtpmap:11 L16/44100                  ← Attribute: maps PT 11 to L16 codec at 44100 Hz (§6)
a=sendrecv                             ← Direction: we can send and receive (RFC 3264 §5.1)
```

The `c=` line tells the remote side where to send RTP packets. The `m=` line advertises the RTP port and supported payload types. The `a=rtpmap:` lines provide codec details beyond what the static payload type number implies.

---

### Q2.2: How does the callee parse the SDP from the INVITE to extract the remote IP, port, and codec?

**Answer:**

In `sdp_handler.py` lines 135–213 (`parse_sdp`):

1. **Remote IP**: Extracted from the `c=IN IP4 <address>` line (line 171–175). It even strips TTL suffixes for multicast addresses.
2. **RTP Port**: Extracted from the `m=audio <port> RTP/AVP <pt_list>` line (line 181).
3. **Codecs**: First, payload type numbers are collected from the `m=` line. Then `a=rtpmap:` lines map each PT to its name, clock rate, and channels. If no `a=rtpmap` is present for a static PT, the code falls back to the built-in `CODEC_TABLE` (RFC 3551 Table 4 well-known types).

This parsed info is then stored in `client.py` lines 248–253:
```python
self.remote_rtp_ip = sdp_info["remote_ip"]
self.remote_rtp_port = sdp_info["rtp_port"]
self.remote_rtcp_port = self.remote_rtp_port + 1
```

---

### Q2.3: What is the offer/answer model in SDP, and which SIP messages carry the offer and answer in your code?

**Answer:**

Per RFC 3264 (An Offer/Answer Model with SDP):
- **Offer** = the SDP body in the INVITE (caller's media capabilities)
- **Answer** = the SDP body in the 200 OK (callee's selected media parameters)

In code:
- Caller builds the offer: `client.py` line 214: `sdp_offer = build_sdp(self.local_ip, self.rtp_port, [self.codec])`
- Callee builds the answer: `client.py` line 343–344: `sdp_answer = build_sdp(self.local_ip, self.rtp_port, [self.negotiated_codec])`

The callee's answer uses the **negotiated** codec (the first matching codec from the offer), not necessarily its own preference. This is the correct behavior per RFC 3264 §6.1.

---

### Q2.4: How does codec negotiation work in your code? What if both sides support different codecs?

**Answer:**

Codec negotiation happens in `client.py` lines 430–448 (`_negotiate_codec`):

1. **First pass**: Check if the remote side offers our preferred codec. If yes, use it.
2. **Second pass**: If not, iterate through the remote codecs and pick the first one we recognize from `CODEC_TABLE`.
3. **Fallback**: If no common codec is found, use our local preference and print a warning.

This means the system gracefully degrades — if the caller offers L16 and the callee prefers PCMU, but the callee recognizes L16 (PT=11) from the CODEC_TABLE, it will still accept L16.

---

### Q2.5: Why does your SDP include `a=sendrecv`? What are the alternatives?

**Answer:**

Per RFC 3264 §5.1, the `a=sendrecv` attribute (line 127 of `sdp_handler.py`) indicates that the endpoint is willing to both send and receive media. The alternatives defined by the RFC are:

| Attribute | Meaning |
|-----------|---------|
| `a=sendrecv` | Both send and receive (default if omitted) |
| `a=sendonly` | Only sends media |
| `a=recvonly` | Only receives media |
| `a=inactive` | Neither sends nor receives |

We use `sendrecv` because our application supports bidirectional audio (full-duplex), and even in half-duplex mode, the callee should still be able to receive. Explicitly stating it (rather than relying on the default) makes the SDP self-documenting.

---

## 3. RTP Packet Generation (10 pts)

### Q3.1: Walk me through the exact byte layout of your RTP header. How do you pack it using `struct`?

**Answer:**

Per RFC 3550 §5.1. Built in `rtp_handler.py` lines 80–100 (`build_rtp_packet`):

```
Byte 0:  V(2)|P(1)|X(1)|CC(4)  = 10|0|0|0000 = 0x80
Byte 1:  M(1)|PT(7)            = marker_bit | payload_type
Bytes 2-3:  Sequence Number    = 16-bit unsigned, wraps at 0xFFFF
Bytes 4-7:  Timestamp          = 32-bit unsigned, wraps at 0xFFFFFFFF
Bytes 8-11: SSRC               = 32-bit random unique identifier
```

Packed using: `struct.pack("!BBHII", byte0, byte1, seq, ts, ssrc)`

- `!` = network byte order (big-endian), which is mandatory for network protocols
- `B` = unsigned byte (for the two flag bytes)
- `H` = unsigned short (16-bit sequence number)
- `I` = unsigned int (32-bit timestamp and SSRC)

Total header = 1+1+2+4+4 = **12 bytes**, followed by the raw audio payload.

---

### Q3.2: Why does your sequence number start at a random value rather than 0?

**Answer:**

Per RFC 3550 §5.1: *"The initial value of the sequence number SHOULD be random (unpredictable) to make known-plaintext attacks on [SRTP] encryption more difficult"*. Even though we don't use SRTP, following the RFC's recommendation is best practice.

Code: `rtp_handler.py` line 211:
```python
self.sequence_number = random.randint(0, MAX_SEQUENCE_NUMBER)
```

Similarly, the timestamp also starts at a random value (line 212):
```python
self.timestamp = random.randint(0, 0xFFFFFFFF)
```

---

### Q3.3: Explain the timestamp increment. Why is it 160 for PCMU and 882 for L16?

**Answer:**

Per RFC 3550 §5.1, the timestamp reflects the sampling instant of the first sample in the packet, in units of the codec's clock rate. With 20ms frames:

- **PCMU**: 8000 Hz × 0.020s = **160** samples per frame
- **L16**: 44100 Hz × 0.020s = **882** samples per frame

Calculated in `sdp_handler.py` line 68:
```python
return int(codec["clock_rate"] * (codec["frame_duration_ms"] / 1000.0))
```

The receiver uses the timestamp to reconstruct the correct playout timing. If the increment were wrong, audio would play at the wrong speed.

---

### Q3.4: What is the marker bit, and when do you set it?

**Answer:**

Per RFC 3551 §4.1, the marker bit signals the beginning of a new talkspurt (a period of audio after silence). It helps the receiver's jitter buffer detect when to begin playout.

In my code, the marker bit is set only on the **very first RTP packet** of the session:

`client.py` lines 601, 619–620:
```python
marker = True  # First packet gets marker bit
...
packet = self.rtp_sequencer.next_packet(chunk, marker=marker)
marker = False  # Only first packet has marker
```

In a VAD (Voice Activity Detection) system, you'd re-set the marker after each silence period, but since our application streams continuously, only the first packet needs it.

---

### Q3.5: How do you achieve real-time pacing of RTP packet transmission? What would happen if you removed the sleep?

**Answer:**

In `client.py` lines 607, 637–641:
```python
send_time = time.time()
# ... read chunk and send packet ...
elapsed = time.time() - send_time
sleep_time = frame_duration_s - elapsed
if sleep_time > 0:
    time.sleep(sleep_time)
```

This ensures each packet is sent approximately every 20ms (the frame duration). The code measures how long reading+encoding+sending took, then sleeps for the remainder of the 20ms window.

**If removed:** Packets would blast out as fast as the CPU can produce them. The receiver's playout buffer would overflow, audio would play too fast (chipmunk effect), and the network would be flooded. The timing would be completely wrong — real-time audio requires isochronous delivery.

---

### Q3.6: What is the SSRC field, and why is it randomly generated?

**Answer:**

SSRC = Synchronization Source identifier. Per RFC 3550 §8.1, it's a randomly chosen 32-bit value meant to be *globally unique within a particular RTP session*. It uniquely identifies a source of RTP packets.

Generated in `rtp_handler.py` lines 40–51:
```python
def generate_ssrc():
    return random.randint(0, 0xFFFFFFFF)
```

The randomness avoids collisions — if two senders accidentally used the same SSRC, the receiver wouldn't be able to distinguish their streams. Per Appendix A.6 of RFC 3550, a random 32-bit integer is sufficient for collision avoidance.

---

### Q3.7: How does your code handle 16-bit sequence number wraparound?

**Answer:**

In `rtp_handler.py` line 239:
```python
self.sequence_number = (self.sequence_number + 1) & MAX_SEQUENCE_NUMBER
```

Where `MAX_SEQUENCE_NUMBER = 0xFFFF` (65535). The bitwise AND ensures it wraps back to 0 after 65535. Similarly, the timestamp wraps at 32 bits (line 240):
```python
self.timestamp = (self.timestamp + self.timestamp_increment) & 0xFFFFFFFF
```

Both `build_rtp_packet` also applies wrapping masks (lines 95–97) as a safety net:
```python
sequence_number & MAX_SEQUENCE_NUMBER,
timestamp & 0xFFFFFFFF,
ssrc & 0xFFFFFFFF,
```

---

## 4. RTP Receiving & Playback (10 pts)

### Q4.1: Describe your RTP receive loop. How do you extract audio from an incoming packet?

**Answer:**

`client.py` lines 651–686 (`_rtp_recv_loop`):

1. **Receive UDP datagram**: `data, addr = self.rtp_socket.recvfrom(65535)` — uses non-blocking with 1s timeout.
2. **Parse RTP header**: `parsed = parse_rtp_packet(data)` — validates version == 2, unpacks all header fields, handles CSRC/extension/padding, extracts payload.
3. **Play audio**: `self.audio_player.play(parsed["payload"])` — sends the raw payload to the AudioPlayer.

The parser in `rtp_handler.py` (lines 105–182) correctly handles:
- CSRC entries (offset calculation: `payload_offset = 12 + csrc_count * 4`)
- Header extensions (RFC 3550 §5.3.1): reads the 2-byte length field and skips
- Padding (RFC 3550 §5.1): reads the last byte to determine pad count

---

### Q4.2: How does the AudioPlayer decode the RTP payload back into playable audio?

**Answer:**

`audio_handler.py` lines 387–410 (`AudioPlayer.play`):

For **PCMU**: Calls `ulaw_to_pcm16(rtp_payload)` which decodes each µ-law byte back to a 16-bit signed PCM sample. The G.711 decoder reconstructs the linear value using the exponent and mantissa: `sample = ((mantissa << 3) + BIAS) << exponent - BIAS` (lines 94–108).

For **L16**: Calls `pcm16_be_to_le(rtp_payload)` which swaps byte order from network byte order (big-endian, per RFC 3551 §4.5.11) to host byte order (little-endian on x86) so pyaudio can play it.

The decoded PCM bytes are written directly to pyaudio's output stream: `self._stream.write(pcm_data)`.

---

### Q4.3: Why do you use 65535 as the receive buffer size for `recvfrom()`?

**Answer:**

65535 bytes is the maximum size of a UDP datagram (the maximum value for the UDP length field, minus the 8-byte UDP header). Using this value ensures we never truncate a received packet. In practice, our RTP packets are much smaller:
- PCMU: 12-byte header + 160 bytes payload = 172 bytes
- L16: 12-byte header + 1764 bytes payload = 1776 bytes

But using the maximum avoids edge cases and is standard practice in network programming.

---

### Q4.4: Your receive loop has a 1-second socket timeout. Why not use blocking I/O?

**Answer:**

The 1-second timeout (set in `client.py` line 187: `self.rtp_socket.settimeout(1.0)`) is essential for **cooperative shutdown**. Each receive loop checks `while self.running and self.call_established:` at the start of each iteration. If we used blocking I/O (infinite timeout), the thread would hang forever on `recvfrom()` and never check the shutdown flags when BYE is received.

The 1-second interval is a trade-off: short enough that shutdown is responsive, long enough that the timeout exception doesn't waste CPU cycles with excessive looping.

---

### Q4.5: What happens to the audio if packets arrive out of order? Does your code handle reordering?

**Answer:**

Honestly, my code does **not** implement a jitter buffer or reordering mechanism. Packets are played back in the order they arrive (`audio_player.play(parsed["payload"])` is called immediately upon receipt). If packets arrive out of order, the audio will have brief glitches.

This is a known simplification. A production implementation would use a **jitter buffer** (per RFC 3550 §6.2) that:
1. Holds packets in a queue temporarily
2. Sorts them by sequence number
3. Plays them at fixed intervals

For localhost/LAN testing where UDP reordering is extremely rare, this simplification is acceptable.

---

## 5. RTCP Usage (5 pts)

### Q5.1: How often do you send RTCP Sender Reports, and what RFC section defines this interval?

**Answer:**

Per RFC 3550 §6.2, the default interval is **5 seconds**. Defined in `rtcp_handler.py` line 45:
```python
RTCP_INTERVAL_SECONDS = 5.0
```

The RTCP send loop (`client.py` lines 692–727) sleeps for this interval between each SR transmission:
```python
time.sleep(RTCP_INTERVAL_SECONDS)
```

In a production system, the interval would be dynamically calculated based on the number of participants and the RTCP bandwidth fraction (5% of session bandwidth, per RFC 3550 §6.2). Since our system is P2P (2 participants), the fixed 5-second interval is compliant.

---

### Q5.2: Walk me through the byte layout of your RTCP Sender Report.

**Answer:**

Per RFC 3550 §6.4.1. Built in `rtcp_handler.py` lines 86–139 (`build_sender_report`):

```
Bytes 0-3:    Header — V=2|P=0|RC=0 (byte), PT=200 (byte), Length=6 (short)
Bytes 4-7:    SSRC of sender (32-bit)
Bytes 8-11:   NTP timestamp MSW (32-bit) — seconds since 1900-01-01
Bytes 12-15:  NTP timestamp LSW (32-bit) — fractional seconds
Bytes 16-19:  RTP timestamp (32-bit) — corresponding RTP clock value
Bytes 20-23:  Sender's packet count (32-bit) — cumulative packets sent
Bytes 24-27:  Sender's octet count (32-bit) — cumulative payload bytes sent
```

Total: **28 bytes** (7 × 32-bit words). The length field is `(28/4) - 1 = 6`.

Packed with: `struct.pack("!BBHIIIIII", byte0, byte1, length, ssrc, ntp_hi, ntp_lo, rtp_ts, pkt_count, oct_count)`

---

### Q5.3: How do you convert Unix time to NTP timestamp?

**Answer:**

The NTP epoch is January 1, 1900. Unix epoch is January 1, 1970. The offset is 2,208,988,800 seconds.

`rtcp_handler.py` lines 50–67 (`_unix_to_ntp`):
```python
NTP_EPOCH_OFFSET = 2208988800

def _unix_to_ntp(unix_time):
    ntp_time = unix_time + NTP_EPOCH_OFFSET
    ntp_hi = int(ntp_time) & 0xFFFFFFFF        # Integer seconds
    ntp_lo = int((ntp_time % 1) * (2**32)) & 0xFFFFFFFF  # Fractional seconds
    return ntp_hi, ntp_lo
```

The fractional part is scaled to 32-bit fixed-point by multiplying by 2^32. This gives sub-nanosecond precision.

---

### Q5.4: Why is the RTCP port always RTP port + 1?

**Answer:**

Per RFC 3550 §11: *"For UDP, the RTP port SHOULD be an even number and the RTCP port SHOULD be the next higher (odd) number."*

Set in `client.py` line 102:
```python
self.rtcp_port = self.rtp_port + 1  # RTCP = RTP + 1 (RFC 3550 §11)
```

And when determining the remote RTCP port after SDP parsing (line 250):
```python
self.remote_rtcp_port = self.remote_rtp_port + 1
```

This convention allows firewalls and NAT devices to infer the RTCP port from the RTP port.

---

### Q5.5: You send Sender Reports but do you also process incoming Sender Reports? Why or why not?

**Answer:**

Yes! The RTCP receive loop (`client.py` lines 729–750, `_rtcp_recv_loop`) receives and parses incoming SRs:

```python
sr = parse_sender_report(data)
if sr:
    print(format_sr_log(sr))
```

The `parse_sender_report` function (lines 144–198) validates the version and PT fields, unpacks all 28 bytes, and converts the NTP timestamp back to human-readable format. The `format_sr_log` function formats it into a readable log.

We do **not** implement Receiver Reports (RR, PT=201) because:
1. The rubric says RTCP SR is required, RR is "optional"
2. RR is mainly useful for quality reporting (loss, jitter) which would require additional receiver-side statistics tracking

---

## 6. Call Teardown (5 pts)

### Q6.1: How is the call terminated? Walk me through the BYE flow.

**Answer:**

**Sending BYE** — `client.py` lines 471–497 (`_send_bye`):
1. Increment CSeq (line 477: `self.cseq += 1`)
2. Build BYE message with `build_bye()` — includes all dialog identifiers (Call-ID, From tag)
3. Send over SIP socket
4. Wait up to 5 seconds for 200 OK acknowledgment
5. Set `call_established = False` and `running = False` to stop all loops

**Receiving BYE** — `client.py` lines 451–469 (`_handle_bye`):
1. Detected in `_sip_listen_loop()` (line 766) which runs as a separate thread during the call
2. Send 200 OK for BYE using `build_200_ok_bye()` — echoes Call-ID, tags, CSeq
3. Set `call_established = False` and `running = False`

The SIP listener thread (`_sip_listen_loop`, lines 756–777) continuously monitors the SIP socket during active calls so a BYE can be handled even while RTP is streaming.

---

### Q6.2: What resources does your `shutdown()` method release?

**Answer:**

`client.py` lines 793–824 (`shutdown()`):

1. **Stop all threads**: Sets `running = False` and `call_established = False`, then joins each thread with a 3-second timeout (lines 803–804)
2. **Close audio source**: Calls `.close()` or `.stop()` on WavReader or MicCapture — releases file handles and pyaudio streams (lines 807–811)
3. **Close audio player**: Calls `.close()` on AudioPlayer — stops playback stream and terminates pyaudio (lines 813–814)
4. **Close sockets**: Closes all three UDP sockets (SIP, RTP, RTCP) in a loop with exception handling (lines 817–822)

This is a thorough cleanup — no file handles, sockets, or pyaudio resources leak.

---

### Q6.3: What triggers the BYE? Can either side initiate teardown?

**Answer:**

BYE can be triggered by:

1. **Ctrl+C (KeyboardInterrupt)**: Caught in `_wait_for_call_end()` (line 789–791) and `start()` (lines 167–169), which calls `_send_bye()`
2. **WAV file ends**: When `audio_source.is_finished` is True, the RTP send loop sends BYE after a 0.5s delay (lines 646–649)
3. **Remote BYE**: Received by `_sip_listen_loop()` and handled by `_handle_bye()`

So **yes, either side can initiate teardown**. This is correct per RFC 3261 §15.1 — either party in a dialog can send BYE.

---

### Q6.4: Why do you wait 0.5 seconds before sending BYE after the WAV file ends?

**Answer:**

`client.py` line 648:
```python
time.sleep(0.5)  # Let final packets arrive
```

This brief delay ensures the last few RTP packets have time to reach the receiver and be played before the call is torn down. Without it, the BYE might arrive before the final audio packets (since UDP doesn't guarantee ordering), causing the callee to stop playback before hearing the end of the file.

---

## 7. Bonus Features (10 pts)

### Q7.1: How does real-time microphone capture work?

**Answer:**

`audio_handler.py` lines 258–348 (`MicCapture`):

1. Opens a pyaudio input stream at the codec's sample rate (8000 Hz for PCMU, 44100 Hz for L16)
2. Reads chunks of 16-bit signed PCM using `stream.read(chunk_size, exception_on_overflow=False)`
3. The `exception_on_overflow=False` parameter prevents crashes when the mic buffer overflows (e.g., if the RTP send loop is temporarily slow)
4. Encodes the PCM to the appropriate codec (PCMU via µ-law encoding, or L16 via byte-order swap)

The chunk size matches exactly one RTP frame duration:
```python
self.chunk_size = int(self.sample_rate * (codec["frame_duration_ms"] / 1000.0))
```
For PCMU: `8000 × 0.020 = 160` samples. For L16: `44100 × 0.020 = 882` samples.

---

### Q7.2: How does full-duplex (two-way audio) work? What's the threading architecture?

**Answer:**

Full-duplex is achieved through **separate send and receive threads**:

In `_start_media_streams()` (client.py lines 503–587):
- `rtp_send_thread` reads from the mic and sends RTP packets
- `rtp_recv_thread` receives RTP packets and plays them through the speakers
- `rtcp_send_thread` sends periodic Sender Reports
- `rtcp_recv_thread` receives and logs incoming SRs
- `sip_listen_thread` listens for BYE

For full-duplex, both caller and callee have `should_send = True` (lines 528–533):
```python
if self.mode == "caller":
    should_send = True
elif self.full_duplex:
    should_send = True
```

So both sides run the send loop (mic → RTP → network) **and** the receive loop (network → RTP → speaker) simultaneously. The threads are independent — pyaudio handles separate input and output streams, and each uses its own socket. There's no interference because sending and receiving happen on the same RTP socket but to/from different addresses.

---

### Q7.3: How did you implement the G.711 µ-law codec without external libraries?

**Answer:**

The G.711 µ-law encoder/decoder is manually implemented in `audio_handler.py` lines 38–108 following ITU-T G.711:

**Encoding** (`_linear_to_ulaw`, lines 38–81):
1. Determine sign bit
2. Take absolute value, clip to 32635
3. Add bias (132) — this prevents log(0) issues
4. Find the segment (exponent) by checking which bit position the value reaches
5. Extract 4-bit mantissa from the appropriate position
6. Combine sign + exponent + mantissa, then **invert all bits** (G.711 convention for µ-law to avoid long runs of zeros)

**Decoding** (`_ulaw_to_linear`, lines 84–108):
1. Invert all bits
2. Extract sign, exponent, mantissa
3. Reconstruct: `sample = ((mantissa << 3) + BIAS) << exponent - BIAS`
4. Apply sign

This avoids depending on any external codec library, meeting the project's requirement for manual protocol implementation.

---

### Q7.4: Why do you need byte-order conversion for L16 but not for PCMU?

**Answer:**

Per RFC 3551 §4.5.11, **L16 uses network byte order (big-endian)** for its 16-bit samples on the wire. However, x86 systems (and pyaudio, and WAV files) use **little-endian**. So we must swap byte order:
- **Sending**: `pcm16_le_to_be()` — swap LE → BE before putting into RTP payload
- **Receiving**: `pcm16_be_to_le()` — swap BE → LE before sending to pyaudio

For PCMU, each encoded sample is only **1 byte** (8 bits), so byte order is irrelevant — there's nothing to swap.

Code in `audio_handler.py` lines 146–157.

---

## 8. Architecture & Engineering Design Questions

### Q8.1: Why did you separate the codebase into 6 modules instead of putting everything in one file?

**Answer:**

The modular architecture follows the ISO/OSI layering principle and makes the code maintainable:

| Module | Responsibility | Protocol Layer |
|--------|---------------|----------------|
| `main.py` | Interactive CLI | Application |
| `client.py` | Session orchestration, threading | Application |
| `sip_handler.py` | SIP message construction/parsing | Session (L5) |
| `sdp_handler.py` | SDP body construction/parsing | Presentation (L6) |
| `rtp_handler.py` | RTP packet construction/parsing | Transport (L4) |
| `rtcp_handler.py` | RTCP report construction/parsing | Transport (L4) |
| `audio_handler.py` | Audio I/O, codec conversion | Application (L7) |

Each module can be tested independently, and protocol changes (e.g., adding a new codec) only affect the relevant module.

---

### Q8.2: Why do you use daemon threads?

**Answer:**

All media/RTCP threads are created with `daemon=True` (`client.py` lines 558, 564, 571, 576, 582). Daemon threads automatically terminate when the main thread exits. This prevents the program from hanging if a thread gets stuck in a blocking `recvfrom()` and the main thread has already decided to shut down.

However, I also explicitly join threads with a 3-second timeout in `shutdown()` (line 804) for a more graceful cleanup — this gives threads a chance to finish their current operation before being killed.

---

### Q8.3: How does your code differ from the original RTSP sample code that was provided?

**Answer:**

The original sample was for RTSP (TCP-based video streaming). My implementation is fundamentally different:

| Aspect | Original RTSP Sample | My SIP-based Implementation |
|--------|---------------------|----------------------------|
| **Signaling** | RTSP over TCP | SIP over UDP |
| **Transport** | TCP (reliable, ordered) | UDP (connectionless) |
| **Media** | Video (MJPEG/H.264) | Audio (PCMU/L16) |
| **Session setup** | DESCRIBE/SETUP/PLAY | INVITE/200 OK/ACK |
| **Teardown** | TEARDOWN | BYE |
| **Direction** | Server→Client (one-way) | Bidirectional (full-duplex) |
| **Protocol parsing** | Library-assisted | Manual `struct.pack`/`unpack` |
| **SDP** | May use library | Manually built and parsed per RFC 4566 |

The RTSP sample could NOT be reused as-is. The entire protocol stack, packet formats, and signaling flow were written from scratch to comply with RFC 3261 (SIP), RFC 4566 (SDP), RFC 3550 (RTP/RTCP), and RFC 3551 (RTP profiles).

---

### Q8.4: What happens if the callee's SIP port is unreachable? Does the caller hang forever?

**Answer:**

No. The caller's `_wait_for_sip_response(timeout=30)` (client.py line 228) uses a 30-second timeout. If no 200 OK arrives within 30 seconds, it returns `None`, and the caller prints "Timeout waiting for response" and returns from `_run_caller()`. The `finally` block in `start()` then calls `shutdown()` to release all resources.

---

### Q8.5: Is your SIP parser robust enough to handle malformed messages?

**Answer:**

The parser (`sip_handler.py` lines 300–385) has several safety measures:

1. **UnicodeDecodeError catch**: Returns `None` if the data isn't valid UTF-8 (line 327)
2. **Empty message check**: Returns `None` if no lines are found (line 355)
3. **Flexible line endings**: Handles both `\r\n` (RFC-compliant) and `\n` (common in practice) — lines 342–348
4. **Header parsing**: Uses `split(":", 1)` to handle values containing colons (line 381)
5. **Case-insensitive headers**: All header names stored lowercase for easy lookup (line 383)

If any SIP message is unparseable, `parse_sip_message` returns `None`, and the caller simply ignores it and continues listening.

---

## 9. Potential Challenge Questions (Hard Mode)

### Q9.1: Your code doesn't implement SIP retransmissions (Timer A). Why not, and what are the consequences?

**Answer:**

Per RFC 3261 §17.1.1.2, Timer A governs INVITE retransmissions over unreliable transports (UDP). It starts at T1 (500ms) and doubles on each retransmission. I omitted this because:

1. The application is designed for LAN/localhost testing where packet loss is negligible
2. Implementing Timer A would add significant complexity (state machine for each transaction)
3. The 30-second timeout serves as a simpler fail-safe

**Consequence**: If the INVITE UDP datagram is lost, the call setup fails immediately instead of retrying. In a production system, this would be unacceptable.

---

### Q9.2: Your µ-law implementation — does it exactly match the ITU-T G.711 standard?

**Answer:**

Yes, the algorithm follows the standard segment-based logarithmic encoding. The key elements are:
- **Bias of 132** (0x84) — standard for µ-law to avoid log(0)
- **8 segments** (3-bit exponent) with **4-bit mantissa** per segment
- **Bit inversion** — the final byte is inverted (~), which is the defining characteristic of µ-law (as opposed to A-law which doesn't fully invert)
- **Clipping** to ±32635 range

The encoding produces identical output to any standard G.711 µ-law encoder for the same input samples.

---

### Q9.3: What would need to change if you wanted to support more than 2 participants?

**Answer:**

Several changes would be needed:

1. **SIP**: Would need a conference server (B2BUA or MCU) to handle multiple dialogs, or implement SIP multiway calling (RFC 4579)
2. **RTP**: SSRC collision detection (RFC 3550 §8.2), mixing multiple audio streams, handling CSRC lists
3. **RTCP**: Dynamic interval calculation based on participant count (RFC 3550 §6.2), receiver reports for each source
4. **Audio**: An audio mixer to combine multiple input streams into one output
5. **SDP**: Multiple m= lines or negotiation of multicast addresses

The current architecture (single SSRC, point-to-point sockets) would need fundamental restructuring.

---

*End of Defense Q&A Guide*
