# Running Everything on One Machine — Step-by-Step

This guide teaches you how to run the VoIP app entirely on your own computer (`127.0.0.1`). You will open **two terminal windows** that talk to each other through different UDP ports.

---

## Before You Start

### Install dependencies

```bash
pip install pyaudio
```

> **Windows:** If the above fails, try:
> ```bash
> pip install pipwin
> pipwin install pyaudio
> ```

### Understand the port setup

Each client needs its own ports. Here is the mapping we will use throughout this guide:

| | Callee (Terminal 1) | Caller (Terminal 2) |
|---|---|---|
| **SIP port** | `5061` | `5060` |
| **RTP port** | `5006` | `5004` |
| **RTCP port** | `5007` (automatic) | `5005` (automatic) |

- The **RTCP port** is always RTP + 1; you don't type it — the app assigns it automatically.
- `--peer-port` on one side must equal `--sip-port` on the other side so they can find each other.

### Open two terminals

Open **two** Command Prompt / PowerShell / Terminal windows. In **both**, navigate to the project folder:

```bash
cd path/to/realtime-audio-over-ip
```

Keep both terminals visible side by side so you can watch the logs.

---

## Tutorial 1 — WAV File Playback (Simplest)

> **What happens:** The caller reads a `.wav` file and streams it to the callee. The callee's speakers play the audio. The call ends automatically when the file finishes.

> **Default codec:** L16 (44.1kHz, 16-bit PCM, CD quality). This gives the highest quality audio playback for WAV files. You do not need to specify `--codec` because L16 is the default.

### Step 1: Start the Callee (Terminal 1)

Paste this and press Enter:

```bash
python src/client.py --mode callee --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 --peer-ip 127.0.0.1 --peer-port 5060
```

**What you should see:**

```
[MAIN] Starting VoIP client in CALLEE mode
[MAIN] Local:  127.0.0.1:5061 (RTP: 5006, RTCP: 5007)
[MAIN] Peer:   127.0.0.1:5060
[MAIN] Codec:  L16 (44100 Hz)
[NET]  Sockets bound — SIP:5061 RTP:5006 RTCP:5007

[SIP] ═══ Phase A: Waiting for Call (Callee) ═══
[SIP] Listening for INVITE...
```

It is now waiting. **Don't close this terminal.** Move to Terminal 2.

### Step 2: Start the Caller (Terminal 2)

Replace `audio_files/audio.wav` with the actual path to any `.wav` file on your machine:

```bash
python src/client.py --mode caller --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 --peer-ip 127.0.0.1 --peer-port 5061 --wav audio_files/audio.wav
```

### Step 3: Watch it work

As soon as Terminal 2 runs, both terminals will show:

1. **SIP handshake** logs — `INVITE` → `200 OK` → `ACK`
2. **RTP packets** being sent/received (logged every 500 packets)
3. **RTCP Sender Reports** every ~5 seconds
4. Audio plays through your **speakers** on the callee side

### Step 4: Call ends

- The call **auto-ends** when the WAV file finishes (a `BYE` is sent automatically).
- Or press **Ctrl+C** in either terminal to hang up early.

---

## Tutorial 2 — Microphone Input (Half-Duplex) — Bonus Feature

> **What happens:** The caller captures audio from your microphone and streams it to the callee. The callee plays it through speakers. Audio flows **one way only** — caller speaks, callee listens. This is "half-duplex."

### Step 1: Start the Callee (Terminal 1)

Same as before — no `--mic` flag needed on the callee:

```bash
python src/client.py --mode callee --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 --peer-ip 127.0.0.1 --peer-port 5060
```

Wait until you see `Listening for INVITE...`.

### Step 2: Start the Caller with Mic (Terminal 2)

Notice: `--mic` replaces `--wav`:

```bash
python src/client.py --mode caller --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 --peer-ip 127.0.0.1 --peer-port 5061 --mic
```

### Step 3: Speak

- Talk into your microphone — you should hear yourself through the callee's speaker output.
- Since this is on one machine, you will literally hear your own voice played back through your speakers (with a slight delay).

### Step 4: Hang up

Press **Ctrl+C** in either terminal. Both sides will exchange `BYE` / `200 OK` and shut down.

> **Why is this "half-duplex"?** Only the caller sends audio. The callee just receives and plays it. The callee has no microphone stream going back to the caller.

---

## Tutorial 3 — Full-Duplex (Both Sides Talk and Listen) — Bonus Feature

> **What happens:** Both sides capture microphone audio **and** play received audio simultaneously. Each person can talk and hear the other — like a real phone call.

### Step 1: Start the Callee with Mic + Full-Duplex (Terminal 1)

**This is different from before** — the callee now also has `--mic --full-duplex`:

```bash
python src/client.py --mode callee --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 --peer-ip 127.0.0.1 --peer-port 5060 --mic --full-duplex
```

Wait for `Listening for INVITE...`.

### Step 2: Start the Caller with Mic + Full-Duplex (Terminal 2)

```bash
python src/client.py --mode caller --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 --peer-ip 127.0.0.1 --peer-port 5061 --mic --full-duplex
```

### Step 3: Talk

Both sides are now sending **and** receiving audio at the same time.

> ⚠️ **Headphones strongly recommended!** On a single machine, both clients use the same speakers and microphone. Without headphones, the speaker output feeds back into the mic, creating an echo/feedback loop.

### Step 4: Hang up

Press **Ctrl+C** in either terminal.

---

## Using the PCMU Codec (Telephone Quality)

> By default the app uses `L16` (16-bit PCM, 44.1kHz, CD quality). You can switch to `PCMU` (G.711 µ-law, 8kHz, telephone quality) for any of the modes above.

**The only change:** Add `--codec PCMU` on **both** terminals. They must match.

Example (WAV file with PCMU):

```bash
# Terminal 1
python src/client.py --mode callee --local-ip 127.0.0.1 --sip-port 5061 --rtp-port 5006 --peer-ip 127.0.0.1 --peer-port 5060 --codec PCMU

# Terminal 2
python src/client.py --mode caller --local-ip 127.0.0.1 --sip-port 5060 --rtp-port 5004 --peer-ip 127.0.0.1 --peer-port 5061 --wav audio_files/audio.wav --codec PCMU
```

---

## Quick Summary of Flags

| Flags on the Caller | Flags on the Callee | Mode |
|---|---|---|
| `--wav file.wav` | *(none extra)* | WAV file → one-way playback |
| `--mic` | *(none extra)* | Mic → one-way (half-duplex) — **Bonus** |
| `--mic --full-duplex` | `--mic --full-duplex` | Mic → two-way (full-duplex) — **Bonus** |

---

## Demo Order (Recommended)

For the demonstration, show the features in this order:

1. **WAV File Playback** (Tutorial 1) — demonstrates all core rubric items: SIP handshake, SDP negotiation, RTP streaming, RTCP reports, and graceful teardown
2. **Microphone Input** (Tutorial 2) — bonus feature: real-time mic capture
3. **Full-Duplex** (Tutorial 3) — bonus feature: two-way communication

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `Address already in use` | A previous run is still holding ports. Wait a few seconds, or change the port numbers. |
| `Timeout waiting for INVITE` | You started the caller before the callee. Start callee **first**. |
| `Timeout waiting for 200 OK` | Callee isn't running, or your `--peer-port` doesn't match the callee's `--sip-port`. |
| No sound plays | Make sure `pyaudio` is installed and your system has a working audio output device. |
| Echo / feedback | Use headphones in full-duplex mode on a single machine. |
| `Unknown codec` warning | Both sides must use the same `--codec` (`L16` or `PCMU`). |
