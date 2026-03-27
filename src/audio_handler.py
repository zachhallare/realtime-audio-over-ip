"""
audio_handler.py — Audio I/O Manager (WAV file, microphone, and playback)

Provides audio input sources (WAV file reader, microphone capture) and
an audio output sink (speaker playback) using pyaudio.

Supports:
    - PCMU (G.711 µ-law): 8kHz, mono, 8-bit encoded
    - L16 (Linear 16-bit PCM): 44100Hz, mono, 16-bit signed big-endian

The µ-law encoding/decoding is implemented manually to avoid external
codec libraries, following the ITU-T G.711 specification.
"""

import wave
import struct
import threading
import time

try:
    import pyaudio
    PYAUDIO_AVAILABLE = True
except ImportError:
    PYAUDIO_AVAILABLE = False
    print("[WARN] pyaudio not installed. Audio capture/playback unavailable.")
    print("       Install with: pip install pyaudio")


# ─── G.711 µ-law Codec (ITU-T G.711) ──────────────────────────────────────────
# PCMU encodes 16-bit linear PCM samples into 8-bit µ-law compressed samples.
# This is a lossless-to-lossy compression used in telephony (RTP PT=0).

# Bias value for µ-law encoding
MULAW_BIAS = 0x84   # 132
MULAW_MAX = 0x7FFF  # 32767 (max 16-bit signed value)


def _linear_to_ulaw(sample):
    """
    Encode a single 16-bit signed PCM sample to 8-bit µ-law.

    Per ITU-T G.711, µ-law uses a logarithmic compression curve:
        1. Clip sample to ±32635 range
        2. Add bias (132)
        3. Find the segment (exponent) and quantize
        4. Invert all bits (per G.711 convention)

    Args:
        sample: 16-bit signed integer (-32768 to 32767).

    Returns:
        int: 8-bit unsigned µ-law value (0-255).
    """
    # Determine sign
    sign = 0
    if sample < 0:
        sign = 0x80
        sample = -sample

    # Clip to maximum
    if sample > MULAW_MAX:
        sample = MULAW_MAX

    # Add bias
    sample += MULAW_BIAS

    # Find the segment (exponent) — number of leading zeros
    exponent = 7
    for i in range(7, 0, -1):
        if sample & (1 << (i + 3)):
            exponent = i
            break
    else:
        exponent = 0

    # Extract mantissa (4 bits)
    mantissa = (sample >> (exponent + 3)) & 0x0F

    # Compose the µ-law byte and invert all bits
    ulaw_byte = ~(sign | (exponent << 4) | mantissa) & 0xFF
    return ulaw_byte


def _ulaw_to_linear(ulaw_byte):
    """
    Decode a single 8-bit µ-law sample to 16-bit signed PCM.

    Args:
        ulaw_byte: 8-bit unsigned µ-law value (0-255).

    Returns:
        int: 16-bit signed PCM sample.
    """
    # Invert all bits (per G.711 convention)
    ulaw_byte = ~ulaw_byte & 0xFF

    sign = ulaw_byte & 0x80
    exponent = (ulaw_byte >> 4) & 0x07
    mantissa = ulaw_byte & 0x0F

    # Reconstruct the linear value
    sample = ((mantissa << 3) + MULAW_BIAS) << exponent
    sample -= MULAW_BIAS

    if sign:
        sample = -sample

    return sample


def pcm16_to_ulaw(pcm_data):
    """
    Convert a block of 16-bit signed PCM bytes (little-endian) to µ-law bytes.

    Args:
        pcm_data: bytes of 16-bit signed LE PCM samples.

    Returns:
        bytes: µ-law encoded bytes (1 byte per sample).
    """
    num_samples = len(pcm_data) // 2
    samples = struct.unpack(f"<{num_samples}h", pcm_data)
    ulaw_bytes = bytes(_linear_to_ulaw(s) for s in samples)
    return ulaw_bytes


def ulaw_to_pcm16(ulaw_data):
    """
    Convert a block of µ-law bytes to 16-bit signed PCM bytes (little-endian).

    Args:
        ulaw_data: µ-law encoded bytes.

    Returns:
        bytes: 16-bit signed LE PCM samples.
    """
    samples = [_ulaw_to_linear(b) for b in ulaw_data]
    pcm_data = struct.pack(f"<{len(samples)}h", *samples)
    return pcm_data


# ─── L16 Byte-Order Helpers ───────────────────────────────────────────────────
# RTP L16 uses network byte order (big-endian) per RFC 3551 §4.5.11,
# but pyaudio and .wav files use little-endian (host byte order on x86).

def pcm16_le_to_be(pcm_data):
    """Convert 16-bit PCM from little-endian to big-endian (for RTP L16)."""
    num_samples = len(pcm_data) // 2
    samples = struct.unpack(f"<{num_samples}h", pcm_data)
    return struct.pack(f">{num_samples}h", *samples)


def pcm16_be_to_le(pcm_data):
    """Convert 16-bit PCM from big-endian (RTP L16) to little-endian (for playback)."""
    num_samples = len(pcm_data) // 2
    samples = struct.unpack(f">{num_samples}h", pcm_data)
    return struct.pack(f"<{num_samples}h", *samples)


# ─── WAV File Reader ───────────────────────────────────────────────────────────

class WavReader:
    """
    Reads audio data from a .wav file and provides it in chunks.

    The WAV file is read at the native sample rate and converted
    to the appropriate codec format for RTP transmission.
    """

    def __init__(self, filepath, codec):
        """
        Args:
            filepath: Path to the .wav file.
            codec:    Codec dict from sdp_handler (CODEC_PCMU or CODEC_L16).
        """
        self.filepath = filepath
        self.codec = codec
        self._wav = None
        self._finished = False

        # Open and validate the WAV file
        self._wav = wave.open(filepath, "rb")
        self.sample_rate = self._wav.getframerate()
        self.channels = self._wav.getnchannels()
        self.sample_width = self._wav.getsampwidth()

        print(f"[AUDIO] Opened WAV: {filepath}")
        print(f"        Sample Rate: {self.sample_rate} Hz, "
              f"Channels: {self.channels}, "
              f"Sample Width: {self.sample_width * 8}-bit")

        # Calculate how many WAV frames to read per RTP packet
        # This depends on the codec's frame duration
        self.wav_frames_per_packet = int(
            self.sample_rate * (codec["frame_duration_ms"] / 1000.0)
        )

    def read_chunk(self):
        """
        Read the next chunk of audio data, encoded for the selected codec.

        For PCMU: reads 16-bit PCM frames, resamples if needed, encodes to µ-law.
        For L16:  reads 16-bit PCM frames, converts to network byte order.

        Returns:
            bytes: Encoded audio data for one RTP frame, or None if EOF.
        """
        if self._finished or self._wav is None:
            return None

        # Read raw PCM frames from WAV
        raw_frames = self._wav.readframes(self.wav_frames_per_packet)
        if not raw_frames or len(raw_frames) == 0:
            self._finished = True
            return None

        # The WAV file is 16-bit LE PCM (standard .wav format)
        if self.codec["name"] == "PCMU":
            # Encode 16-bit LE PCM → 8-bit µ-law
            # If WAV is stereo, mix down to mono first
            if self.channels == 2:
                raw_frames = self._stereo_to_mono(raw_frames)
            return pcm16_to_ulaw(raw_frames)

        elif self.codec["name"] == "L16":
            # Convert 16-bit LE PCM → 16-bit BE PCM (network byte order)
            if self.channels == 2:
                raw_frames = self._stereo_to_mono(raw_frames)
            return pcm16_le_to_be(raw_frames)

        else:
            # Unsupported codec — return raw
            return raw_frames

    def _stereo_to_mono(self, pcm_data):
        """Mix stereo 16-bit LE PCM down to mono by averaging channels."""
        num_samples = len(pcm_data) // (2 * self.channels)
        stereo = struct.unpack(f"<{num_samples * self.channels}h", pcm_data)
        mono = []
        for i in range(0, len(stereo), self.channels):
            avg = sum(stereo[i:i + self.channels]) // self.channels
            mono.append(avg)
        return struct.pack(f"<{len(mono)}h", *mono)

    @property
    def is_finished(self):
        return self._finished

    def close(self):
        """Release the WAV file handle."""
        if self._wav:
            self._wav.close()
            self._wav = None


# ─── Microphone Capture ───────────────────────────────────────────────────────

class MicCapture:
    """
    Captures audio from the system microphone using pyaudio.
    Provides chunks in the appropriate codec format for RTP transmission.
    """

    def __init__(self, codec):
        """
        Args:
            codec: Codec dict from sdp_handler (CODEC_PCMU or CODEC_L16).
        """
        if not PYAUDIO_AVAILABLE:
            raise RuntimeError("pyaudio is required for microphone capture")

        self.codec = codec
        self._pa = pyaudio.PyAudio()
        self._stream = None
        self._running = False

        # Audio parameters for capture
        # Always capture as 16-bit PCM, then encode for the codec
        self.sample_rate = codec["clock_rate"]
        self.channels = codec["channels"]
        self.chunk_size = int(
            self.sample_rate * (codec["frame_duration_ms"] / 1000.0)
        )

        print(f"[AUDIO] Mic capture: {self.sample_rate} Hz, "
              f"{self.channels}ch, {self.chunk_size} samples/frame")

    def start(self):
        """Open the microphone input stream."""
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.sample_rate,
            input=True,
            frames_per_buffer=self.chunk_size,
        )
        self._running = True
        print("[AUDIO] Microphone capture started")

    def read_chunk(self):
        """
        Read one frame of audio from the microphone.

        Returns:
            bytes: Encoded audio data for one RTP frame, or None if stopped.
        """
        if not self._running or self._stream is None:
            return None

        try:
            # Read 16-bit LE PCM from mic
            pcm_data = self._stream.read(self.chunk_size, exception_on_overflow=False)

            if self.codec["name"] == "PCMU":
                return pcm16_to_ulaw(pcm_data)
            elif self.codec["name"] == "L16":
                return pcm16_le_to_be(pcm_data)
            else:
                return pcm_data

        except Exception as e:
            print(f"[AUDIO] Mic read error: {e}")
            return None

    @property
    def is_finished(self):
        """Mic is never 'finished' — it runs until stopped."""
        return not self._running

    def stop(self):
        """Stop and close the microphone stream."""
        self._running = False
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        print("[AUDIO] Microphone capture stopped")

    def close(self):
        """Release all pyaudio resources."""
        self.stop()
        if self._pa:
            self._pa.terminate()
            self._pa = None


# ─── Audio Player (Speaker Output) ────────────────────────────────────────────

class AudioPlayer:
    """
    Plays received RTP audio data through the system speakers using pyaudio.
    """

    def __init__(self, codec):
        """
        Args:
            codec: Codec dict from sdp_handler (CODEC_PCMU or CODEC_L16).
        """
        if not PYAUDIO_AVAILABLE:
            raise RuntimeError("pyaudio is required for audio playback")

        self.codec = codec
        self._pa = pyaudio.PyAudio()
        self._stream = None
        self._running = False

        # Playback parameters — always output 16-bit PCM
        self.sample_rate = codec["clock_rate"]
        self.channels = codec["channels"]

        print(f"[AUDIO] Player: {self.sample_rate} Hz, {self.channels}ch")

    def start(self):
        """Open the speaker output stream."""
        self._stream = self._pa.open(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.sample_rate,
            output=True,
        )
        self._running = True
        print("[AUDIO] Audio playback started")

    def play(self, rtp_payload):
        """
        Decode and play one frame of RTP audio data.

        Args:
            rtp_payload: Raw bytes from an RTP packet payload.
        """
        if not self._running or self._stream is None:
            return

        try:
            if self.codec["name"] == "PCMU":
                # Decode µ-law → 16-bit LE PCM
                pcm_data = ulaw_to_pcm16(rtp_payload)
            elif self.codec["name"] == "L16":
                # Convert 16-bit BE (network order) → 16-bit LE (host order)
                pcm_data = pcm16_be_to_le(rtp_payload)
            else:
                pcm_data = rtp_payload

            self._stream.write(pcm_data)

        except Exception as e:
            print(f"[AUDIO] Playback error: {e}")

    def stop(self):
        """Stop and close the speaker stream."""
        self._running = False
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        print("[AUDIO] Audio playback stopped")

    def close(self):
        """Release all pyaudio resources."""
        self.stop()
        if self._pa:
            self._pa.terminate()
            self._pa = None
