# Wireshark Analysis Guide — Two Devices on a LAN

This guide explains how to run the VoIP app between **two separate devices** (e.g., two laptops on the same Wi-Fi network) and use **Wireshark** to inspect the SIP, RTP, and RTCP packets on the wire.

---

## Prerequisites

1. **Two devices** connected to the **same local network** (same Wi-Fi or same Ethernet switch)
2. **Python 3.7+** and **pyaudio** installed on both devices
3. **Wireshark** installed on at least one device — download from [wireshark.org](https://www.wireshark.org/)
4. The project code copied to both devices

---

## Step 1: Find Each Device's IP Address

On each device, find its **local/private IP** address (the one assigned by your router — usually `192.168.x.x` or `10.x.x.x`).

**Windows:**
```bash
ipconfig
```
Look for `IPv4 Address` under your Wi-Fi or Ethernet adapter.

**macOS / Linux:**
```bash
ifconfig
# or
ip addr show
```

Example result:
| | Device A (Caller) | Device B (Callee) |
|---|---|---|
| **IP address** | `192.168.1.100` | `192.168.1.101` |

---

## Step 2: Make Sure Devices Can Reach Each Other

From Device A, ping Device B (and vice versa):

```bash
ping 192.168.1.101
```

If pings fail, check:
- Both devices are on the **same network**
- **Windows Firewall** is not blocking UDP traffic (see Firewall section below)

---

## Step 3: Configure Firewall (Windows)

The app uses UDP ports for SIP (5060/5061), RTP (5004/5006), and RTCP (5005/5007). You need to allow these through the firewall.

**Quick method — allow Python through the firewall:**

When you first run the app, Windows will show a firewall popup. Click **"Allow access"** for both private and public networks.

**Manual method — allow specific ports:**

Open PowerShell as Administrator and run:
```powershell
# Allow SIP ports
netsh advfirewall firewall add rule name="VoIP SIP" dir=in action=allow protocol=UDP localport=5060-5061

# Allow RTP/RTCP ports
netsh advfirewall firewall add rule name="VoIP RTP" dir=in action=allow protocol=UDP localport=5004-5007
```

---

## Step 4: Start the VoIP Call

### On Device B (Callee) — start first:

```bash
python src/client.py --mode callee \
    --local-ip 192.168.1.101 --sip-port 5061 --rtp-port 5006 \
    --peer-ip 192.168.1.100 --peer-port 5060
```

### On Device A (Caller) — start second:

```bash
python src/client.py --mode caller \
    --local-ip 192.168.1.100 --sip-port 5060 --rtp-port 5004 \
    --peer-ip 192.168.1.101 --peer-port 5061 \
    --wav audio_files/audio.wav
```

> **Replace `192.168.1.100` and `192.168.1.101`** with the actual IP addresses from Step 1.

---

## Step 5: Capture Packets with Wireshark

You can run Wireshark on **either** device (or both). Whichever device you capture on, you will see all traffic flowing in and out.

### 5.1 Open Wireshark

1. Launch Wireshark
2. Select your **network interface** — choose the Wi-Fi or Ethernet adapter that connects to your LAN (the one whose IP matches what you found in Step 1)
3. Click the **blue shark fin** button (or double-click the interface) to start capturing

### 5.2 Apply a Display Filter

Once packets are flowing, use these display filters to focus on only the VoIP traffic:

**See ALL VoIP traffic (SIP + RTP + RTCP):**
```
udp.port == 5060 || udp.port == 5061 || udp.port == 5004 || udp.port == 5005 || udp.port == 5006 || udp.port == 5007
```

**See only SIP messages:**
```
sip
```

**See only RTP packets:**
```
rtp
```

**See only RTCP packets:**
```
rtcp
```

> **Tip:** Type the filter in the green filter bar at the top of Wireshark and press Enter.

---

## Step 6: Decode RTP and RTCP (Important!)

By default, Wireshark may show RTP/RTCP packets as plain `UDP`. You need to tell Wireshark to interpret them correctly.

### Method 1: Decode As (manual)

1. Find a UDP packet going to/from port **5004** or **5006** (an RTP port)
2. Right-click the packet → **Decode As...**
3. In the dialog, set:
   - **Current column**: the port number (e.g., 5004)
   - **Decode As**: `RTP`
4. Click **OK**
5. Repeat for port **5005** or **5007** → Decode As `RTCP`

### Method 2: Use RTP Heuristic Dissector

1. Go to **Analyze** → **Enabled Protocols...**
2. Search for `rtp_udp`
3. Check the box to enable **RTP over UDP heuristic dissector**
4. Click OK — Wireshark will now auto-detect RTP packets

---

## Step 7: Inspecting the Packets

### 7.1 SIP Messages

After filtering with `sip`, you will see the full call flow:

| # | Direction | Message | Key Fields |
|---|-----------|---------|------------|
| 1 | A → B | `INVITE` | Via, From (with tag), To, Call-ID, CSeq, SDP body |
| 2 | B → A | `200 OK` | Via (echoed), From, To (with tag), Call-ID, CSeq, SDP body |
| 3 | A → B | `ACK` | Via, From, To, Call-ID, CSeq |
| 4 | A → B | `BYE` | Via, From, To, Call-ID, CSeq |
| 5 | B → A | `200 OK` | Via, From, To, Call-ID, CSeq |

Click on any SIP packet to expand it in the **packet detail pane** (middle section). You can expand `Session Initiation Protocol` to see all headers, and `Session Description Protocol` to see the SDP body with codec and port information.

### 7.2 RTP Packets

After decoding RTP (see Step 6), each RTP packet shows:

- **Version**: 2
- **Payload type**: 11 (L16) or 0 (PCMU)
- **Sequence number**: incrementing by 1 per packet
- **Timestamp**: incrementing by 882 (L16) or 160 (PCMU) per packet
- **SSRC**: random 32-bit identifier (same for all packets in one stream)
- **Marker bit**: set on the first packet (start of talkspurt)

### 7.3 RTCP Sender Reports

After decoding RTCP, each SR shows:

- **Packet type**: 200 (Sender Report)
- **SSRC**: matches the RTP stream's SSRC
- **NTP timestamp**: wallclock time of the report
- **RTP timestamp**: corresponding RTP timestamp
- **Sender's packet count**: cumulative packets sent so far
- **Sender's octet count**: cumulative payload bytes sent

---

## Step 8: Wireshark's Built-in VoIP Tools

Wireshark has specialized tools for analyzing VoIP calls:

### RTP Stream Analysis
1. Go to **Telephony** → **RTP** → **RTP Streams**
2. This shows all detected RTP streams with statistics:
   - Packet count, lost packets, jitter, max delta
3. Select a stream and click **Analyze** for per-packet breakdown

### VoIP Call Flow Diagram
1. Go to **Telephony** → **VoIP Calls**
2. Select the call and click **Flow Sequence**
3. This generates an **arrow diagram** showing the SIP signaling sequence (INVITE → 200 OK → ACK → BYE → 200 OK)

### Play RTP Audio
1. Go to **Telephony** → **RTP** → **RTP Streams**
2. Select a stream → click **Play Streams**
3. Wireshark can decode and play back the captured audio (works best with PCMU/G.711)

---

## What to Look For (Rubric Checklist)

Use Wireshark to verify each rubric item:

| Rubric Item | What to See in Wireshark |
|-------------|--------------------------|
| **Sends INVITE** | SIP INVITE packet from caller to callee with SDP body |
| **Processes 200 OK** | SIP 200 OK response from callee with SDP answer |
| **Sends ACK** | SIP ACK packet from caller to callee |
| **All SIP headers** | Expand any SIP packet: Via, Max-Forwards, To, From (with tag), Call-ID, CSeq, Contact, Content-Type, Content-Length |
| **SDP in INVITE** | Expand the INVITE's SDP section: v=, o=, s=, c=, t=, m=audio, a=rtpmap |
| **Parses SDP from 200 OK** | The 200 OK contains SDP with callee's RTP port and codec — subsequent RTP goes to that port |
| **Valid RTP headers** | Each RTP packet has V=2, correct PT, incrementing sequence numbers, incrementing timestamps, consistent SSRC |
| **Sends audio in a timely manner** | RTP packets arrive at regular 20ms intervals (check Delta column in RTP stream analysis) |
| **Receives RTP** | RTP packets flow from caller to callee (and back in full-duplex) |
| **Audio playback** | Audio plays on the receiving side (verify by listening during the demo) |
| **RTCP Sender Reports** | RTCP SR packets (PT=200) appear every ~5 seconds with packet count and octet count |
| **BYE teardown** | SIP BYE sent, followed by 200 OK; no more RTP/RTCP packets after that |

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| No packets appear | Check you selected the correct network interface in Wireshark |
| Packets show as plain `UDP` | Decode As → RTP/RTCP (see Step 6) |
| SIP not detected | Try display filter `udp.port == 5060 or udp.port == 5061` instead of `sip` |
| Devices can't connect | Check firewall, same subnet, and correct IP addresses |
| Only one direction shows | Make sure `--local-ip` and `--peer-ip` are correct on **both** devices |

---

## Quick Reference — Two-Device Command Summary

**Device A** (Caller, IP: `192.168.1.100`):
```bash
python src/client.py --mode caller --local-ip 192.168.1.100 --sip-port 5060 --rtp-port 5004 --peer-ip 192.168.1.101 --peer-port 5061 --wav audio_files/audio.wav
```

**Device B** (Callee, IP: `192.168.1.101`):
```bash
python src/client.py --mode callee --local-ip 192.168.1.101 --sip-port 5061 --rtp-port 5006 --peer-ip 192.168.1.100 --peer-port 5060
```

> Replace the IP addresses with your actual device IPs.
