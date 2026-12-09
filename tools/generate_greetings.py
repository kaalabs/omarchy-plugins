#!/usr/bin/env python3
"""Generate studio-quality Dutch alarm greetings for local.anp-journaal using Google Gemini TTS.

Uses only the Python standard library + ffmpeg/ffprobe.
Requires GEMINI_API_KEY in the environment (or --api-key-file).

Example:
  export GEMINI_API_KEY="..."
  python3 generate_greetings.py --audition          # compare Sulafat / Vindemiatrix / Aoede
  python3 generate_greetings.py --voice Sulafat     # generate all 3 greetings & install
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave

DEFAULT_MODEL = "gemini-2.5-pro-preview-tts"
DEFAULT_VOICE = "Sulafat"
AUDITION_VOICES = ("Sulafat", "Vindemiatrix", "Aoede")
GREETING_WORDS = ("Goedemorgen", "Goedemiddag", "Goedenavond")
GREETING_SECONDS = 4
SAMPLE_RATE = 44100
LEAD_IN_MS = 250

PROMPT_TEMPLATE = (
    "Spreek de volgende korte begroeting uit in natuurlijk, warm Standaardnederlands "
    "(Nederland, geen Vlaams en geen Engels accent), met een rustige, vriendelijke en warme "
    "stem alsof je iemand rustig begroet bij het wakker worden. "
    "Spreek de naam 'Caroline' uit op zijn Nederlands met een duidelijke zachte slot-e "
    "(vier lettergrepen: Ka-ro-lie-ne, dus niet 'Karolien' en niet op zijn Engels). "
    "Spreek natuurlijk, ontspannen en helder — niet te traag, niet overdreven enthousiast. "
    "Spreek uitsluitend de exacte zin uit:\n\n"
    "{phrase}"
)


def load_api_key(key_file: str | None) -> str:
    if key_file:
        key = Path(key_file).read_text(encoding="utf-8").strip()
        if key:
            return key
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    raise RuntimeError(
        "GEMINI_API_KEY is not set. Export GEMINI_API_KEY or pass --api-key-file."
    )


def synthesize_wav(phrase: str, voice: str, model: str, api_key: str, out_wav: Path) -> None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": PROMPT_TEMPLATE.format(phrase=phrase)}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {
                    "prebuiltVoiceConfig": {
                        "voiceName": voice,
                    }
                }
            },
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    last_err: Exception | None = None
    body = None
    for attempt in range(1, 4):
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(2 * attempt)
                last_err = RuntimeError(f"Gemini TTS HTTP {exc.code}: {detail}")
                continue
            raise RuntimeError(f"Gemini TTS HTTP {exc.code}: {detail}") from exc
        except (TimeoutError, OSError) as exc:
            last_err = exc
            if attempt < 3:
                time.sleep(2 * attempt)
                continue
            raise RuntimeError(f"Gemini TTS request failed after retries: {exc}") from exc
    if body is None:
        raise RuntimeError(f"Gemini TTS failed: {last_err}")

    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"No candidates in Gemini TTS response: {json.dumps(body)[:400]}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    inline = next((p.get("inlineData") or p.get("inline_data") for p in parts if p.get("inlineData") or p.get("inline_data")), None)
    if not inline or not inline.get("data"):
        raise RuntimeError(f"No audio inlineData in response: {json.dumps(body)[:400]}")

    raw_bytes = base64.b64decode(inline["data"])
    mime = inline.get("mimeType") or inline.get("mime_type") or ""

    if raw_bytes.startswith(b"RIFF"):
        out_wav.write_bytes(raw_bytes)
        return

    # Gemini TTS returns audio/L16;codec=pcm;rate=24000 (16-bit signed LE mono PCM)
    rate_match = re.search(r"rate=(\d+)", mime)
    rate = int(rate_match.group(1)) if rate_match else 24000
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(raw_bytes)


def master_to_mp3(raw_wav: Path, target_mp3: Path, title: str, voice: str, model: str,
                  exact_seconds: float | None = GREETING_SECONDS) -> float:
    """Two-pass linear loudness normalization + clean broadcast EQ + lead-in + stereo 192k MP3."""
    pre_chain = (
        "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.04,"
        "highpass=f=75,"
        "equalizer=f=180:t=q:w=1.0:g=1.5,"
        "equalizer=f=3200:t=q:w=1.2:g=-1.0,"
        f"aresample={SAMPLE_RATE}"
    )

    # Pass 1: measure loudness stats accurately for linear two-pass normalization
    p1 = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-y", "-i", str(raw_wav),
            "-af", f"{pre_chain},loudnorm=I=-20:TP=-2:LRA=7:print_format=json",
            "-f", "null", "-",
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, re.S)
    if not match:
        raise RuntimeError(f"Could not parse loudnorm stats:\n{p1.stderr[-500:]}")
    stats = json.loads(match.group(0))

    # Measure trimmed speech duration via ffprobe
    dur_wav = target_mp3.with_suffix(".measure.wav")
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(raw_wav), "-af", pre_chain, str(dur_wav)],
            check=True,
        )
        speech_dur = float(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(dur_wav)],
                text=True,
            ).strip()
        )
    finally:
        dur_wav.unlink(missing_ok=True)

    total_needed = speech_dur + (LEAD_IN_MS / 1000.0)
    if exact_seconds is not None and total_needed > exact_seconds - 0.1:
        raise RuntimeError(
            f"Generated speech ({speech_dur:.2f}s + {LEAD_IN_MS}ms lead-in = {total_needed:.2f}s) "
            f"would be too close to {exact_seconds}s limit for {title!r}"
        )

    # Pass 2: linear loudnorm + lead-in + subtle stereo framing matching alarm-clock.mp3 (44.1kHz stereo 192k)
    post = [
        pre_chain,
        (
            f"loudnorm=I=-20:TP=-2:LRA=7:linear=true:"
            f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}"
        ),
        f"aresample={SAMPLE_RATE}",
        "pan=stereo|c0=c0|c1=c0",
        f"adelay={LEAD_IN_MS}|{LEAD_IN_MS}",
    ]
    if exact_seconds is not None:
        frames = int(exact_seconds * SAMPLE_RATE)
        post += [f"apad=whole_len={frames}", f"atrim=end_sample={frames}", "asetpts=N/SR/TB"]

    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-i", str(raw_wav),
            "-af", ",".join(post),
            "-ar", str(SAMPLE_RATE), "-ac", "2",
            "-c:a", "libmp3lame", "-b:a", "192k",
            "-metadata", f"title={title}",
            "-metadata", f"artist=Google Gemini TTS ({voice}, {model})",
            str(target_mp3),
        ],
        check=True,
    )
    return speech_dur


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Gemini TTS model (default: {DEFAULT_MODEL})")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help=f"Prebuilt voice name (default: {DEFAULT_VOICE})")
    parser.add_argument("--api-key-file", default=None, help="Optional path to a file containing GEMINI_API_KEY")
    parser.add_argument("--audition", action="store_true", help="Generate Goedemiddag samples across 3 warm female voices")
    parser.add_argument("--words", nargs="+", choices=GREETING_WORDS, default=list(GREETING_WORDS),
                        help="Subset of greeting words to generate")
    parser.add_argument("--out-dir", default=".", help="Output directory for generated MP3s")
    parser.add_argument("--install", action="store_true", help="Install the 3 greetings directly into local.anp-journaal")
    args = parser.parse_args()

    api_key = load_api_key(args.api_key_file)
    out_dir = Path(args.out_dir).resolve()
    raw_dir = out_dir / ".gemini-tts-raw"
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    if args.audition:
        phrase = "Goedemiddag, Caroline en Remco."
        for voice in AUDITION_VOICES:
            raw_wav = raw_dir / f"audition-{voice.lower()}.wav"
            out_mp3 = out_dir / f"audition-goedemiddag-{voice.lower()}.mp3"
            print(f"Synthesizing {voice} ({args.model})...", flush=True)
            synthesize_wav(phrase, voice, args.model, api_key, raw_wav)
            dur = master_to_mp3(raw_wav, out_mp3, phrase, voice, args.model)
            print(f"  -> {out_mp3} (speech={dur:.2f}s)", flush=True)
        return 0

    generated: list[Path] = []
    for word in args.words:
        title = f"{word}, Caroline en Remco."
        # Phonetic Dutch spelling ensures consistent 4-syllable Dutch pronunciation of "Caroline".
        spoken = f"{word}, Caroliene en Remco."
        raw_wav = raw_dir / f"{word.lower()}-{args.voice.lower()}.wav"
        out_mp3 = out_dir / f"greeting-{word.lower()}.mp3"
        print(f"Synthesizing {title!r} with {args.voice} ({args.model})...", flush=True)
        synthesize_wav(spoken, args.voice, args.model, api_key, raw_wav)
        dur = master_to_mp3(raw_wav, out_mp3, title, args.voice, args.model)
        print(f"  -> {out_mp3} (speech={dur:.2f}s)", flush=True)
        generated.append(out_mp3)

    if args.install:
        home = Path.home()
        targets = [
            home / ".config/omarchy/plugins/local.anp-journaal",
            home / ".local/share/omarchy-anp-journaal",
        ]
        for dest in targets:
            if dest.is_dir():
                for mp3 in generated:
                    shutil.copyfile(mp3, dest / mp3.name)
                print(f"Installed into {dest}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
