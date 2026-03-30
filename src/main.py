"""
main.py — Interactive CLI Launcher for the P2P VoIP Application

Provides a friendly menu-driven interface that guides you through
all the settings before launching the call. Under the hood it
assembles the same arguments and delegates to client.py's VoIPSession.

Usage:
    python src/main.py

No command-line arguments needed — everything is prompted interactively.
"""

import sys
import os
import glob

# Make sure sibling modules are importable
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ─── Helpers ────────────────────────────────────────────────────────────────────

def _clear():
    """Clear the terminal screen."""
    os.system("cls" if os.name == "nt" else "clear")


def _banner():
    """Print the application banner."""
    print("╔══════════════════════════════════════════════════════╗")
    print("║      P2P VoIP Client — Interactive Launcher         ║")
    print("║      RFC 3261 / 4566 / 3550 / 3551                  ║")
    print("╚══════════════════════════════════════════════════════╝")
    print()


def _prompt(label, default=None, choices=None, cast=str):
    """
    Prompt the user for input with an optional default and choices.

    Args:
        label:    Display label for the prompt.
        default:  Default value shown in brackets.
        choices:  List of valid options (case-insensitive match).
        cast:     Type to cast the input to (str, int, etc.).

    Returns:
        The user's input, cast to the requested type.
    """
    suffix = f" [{default}]" if default is not None else ""
    if choices:
        choice_str = "/".join(str(c) for c in choices)
        suffix = f" ({choice_str}){suffix}"

    while True:
        raw = input(f"  {label}{suffix}: ").strip()
        if not raw and default is not None:
            return cast(default)
        if not raw:
            print("    ⚠  This field is required.")
            continue
        if choices and raw.lower() not in [str(c).lower() for c in choices]:
            print(f"    ⚠  Please choose one of: {', '.join(str(c) for c in choices)}")
            continue
        try:
            return cast(raw)
        except ValueError:
            print(f"    ⚠  Invalid value. Expected {cast.__name__}.")


def _prompt_yn(label, default=True):
    """Prompt for a yes/no answer."""
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"  {label} [{hint}]: ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("    ⚠  Please enter y or n.")


def _find_wav_files():
    """Search for .wav files in common locations relative to the project."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    audio_dir = os.path.join(project_root, "audio_files")
    wavs = []
    if os.path.isdir(audio_dir):
        wavs = glob.glob(os.path.join(audio_dir, "*.wav"))
    return wavs


# ─── Main Menu ──────────────────────────────────────────────────────────────────

def interactive_setup():
    """
    Walk the user through every setting and return a namespace object
    compatible with VoIPSession's constructor.
    """
    _clear()
    _banner()

    print("─── Step 1: Role ───────────────────────────────────────")
    print()
    print("  1) Caller  — initiates the call (sends audio)")
    print("  2) Callee  — waits for the call (receives audio)")
    print()
    role_num = _prompt("Choose role", default="1", choices=["1", "2"])
    mode = "caller" if role_num == "1" else "callee"
    print()

    print("─── Step 2: Network ────────────────────────────────────")
    print()
    local_ip  = _prompt("Your IP address", default="127.0.0.1")
    sip_port  = _prompt("Your SIP port",   default="5060" if mode == "caller" else "5061", cast=int)
    rtp_port  = _prompt("Your RTP port",   default="5004" if mode == "caller" else "5006", cast=int)
    print()
    peer_ip   = _prompt("Peer's IP address", default="127.0.0.1")
    peer_port = _prompt("Peer's SIP port",   default="5061" if mode == "caller" else "5060", cast=int)
    print()

    print("─── Step 3: Codec ──────────────────────────────────────")
    print()
    print("  L16  — 44.1 kHz, 16-bit PCM (CD quality, default)")
    print("  PCMU — 8 kHz, G.711 µ-law (telephone quality)")
    print()
    codec = _prompt("Codec", default="L16", choices=["L16", "PCMU"]).upper()
    print()

    # ── Audio source (caller-specific) ──
    wav_file = None
    use_mic = False
    full_duplex = False

    if mode == "caller":
        print("─── Step 4: Audio Source ────────────────────────────────")
        print()
        print("  1) WAV file   — stream a pre-recorded audio file")
        print("  2) Microphone — capture live audio from your mic")
        print()
        source_num = _prompt("Choose source", default="1", choices=["1", "2"])

        if source_num == "1":
            # WAV file
            wavs = _find_wav_files()
            if wavs:
                print()
                print("  Found WAV files:")
                for i, w in enumerate(wavs, 1):
                    print(f"    {i}) {os.path.basename(w)}")
                print(f"    {len(wavs)+1}) Enter a custom path")
                print()
                pick = _prompt("Choose file", default="1", cast=int)
                if 1 <= pick <= len(wavs):
                    wav_file = wavs[pick - 1]
                else:
                    wav_file = _prompt("Full path to WAV file")
            else:
                wav_file = _prompt("Full path to WAV file")

            if not os.path.isfile(wav_file):
                print(f"\n  ⚠  File not found: {wav_file}")
                print("  Exiting.")
                sys.exit(1)
        else:
            use_mic = True
            print()
            full_duplex = _prompt_yn("Enable full-duplex (two-way audio)?", default=False)
    else:
        print("─── Step 4: Audio Mode ─────────────────────────────────")
        print()
        use_mic_callee = _prompt_yn("Enable microphone for full-duplex (two-way)?", default=False)
        if use_mic_callee:
            use_mic = True
            full_duplex = True

    # ── Summary ──
    print()
    print("─── Configuration Summary ──────────────────────────────")
    print()
    print(f"  Role:        {mode.upper()}")
    print(f"  Local:       {local_ip}:{sip_port}  (RTP: {rtp_port}, RTCP: {rtp_port+1})")
    print(f"  Peer:        {peer_ip}:{peer_port}")
    print(f"  Codec:       {codec}")
    if wav_file:
        print(f"  Audio:       WAV file → {os.path.basename(wav_file)}")
    elif use_mic and full_duplex:
        print(f"  Audio:       Microphone (full-duplex)")
    elif use_mic:
        print(f"  Audio:       Microphone (half-duplex)")
    else:
        print(f"  Audio:       Receive-only")
    print()

    if not _prompt_yn("Start the call with these settings?", default=True):
        print("\n  Cancelled. Goodbye!")
        sys.exit(0)

    # ── Build an args-like namespace ──
    class Args:
        pass

    args = Args()
    args.mode        = mode
    args.local_ip    = local_ip
    args.sip_port    = sip_port
    args.rtp_port    = rtp_port
    args.peer_ip     = peer_ip
    args.peer_port   = peer_port
    args.codec       = codec
    args.wav         = wav_file
    args.mic         = use_mic
    args.full_duplex = full_duplex

    return args


# ─── Entry Point ────────────────────────────────────────────────────────────────

def main():
    try:
        args = interactive_setup()
    except KeyboardInterrupt:
        print("\n\n  Cancelled. Goodbye!")
        sys.exit(0)

    print()

    # Import and run the session
    from client import VoIPSession
    session = VoIPSession(args)
    session.start()


if __name__ == "__main__":
    main()
