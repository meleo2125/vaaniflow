"""Mix a speech WAV with a noise WAV at a chosen signal-to-noise ratio.

  uv run --with numpy python ../../scripts/noise_mix.py speech.wav noise.wav --snr 10 -o mixed.wav

Both files are 16 kHz mono PCM16 (convert with ffmpeg -ar 16000 -ac 1). The noise is looped or cut to
cover the speech plus 1 s of lead-in and 2 s of tail, so a replay hears noise before and after the words.
SNR is the ratio of speech RMS (over the voiced part) to noise RMS, in dB.
"""

import argparse
import wave

import numpy as np

RATE = 16_000
LEAD_SECONDS = 1.0
TAIL_SECONDS = 2.0


def read(path: str) -> np.ndarray:
    with wave.open(path, "rb") as handle:
        if (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) != (RATE, 1, 2):
            raise SystemExit(f"{path}: need 16 kHz mono PCM16")
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(np.float64)


def write(path: str, samples: np.ndarray) -> None:
    clipped = np.clip(samples, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(clipped.tobytes())


def voiced_rms(speech: np.ndarray) -> float:
    """RMS over the 20 ms frames that carry speech (not the pauses)."""
    frames = speech[: len(speech) // 320 * 320].reshape(-1, 320)
    energy = np.sqrt((frames**2).mean(axis=1))
    voiced = frames[energy > 0.1 * energy.max()]
    return float(np.sqrt((voiced**2).mean())) if voiced.size else 1.0


def mix(speech: np.ndarray, noise: np.ndarray, snr_db: float) -> np.ndarray:
    lead, tail = int(LEAD_SECONDS * RATE), int(TAIL_SECONDS * RATE)
    total = lead + len(speech) + tail
    looped = np.resize(noise, total)
    noise_rms = float(np.sqrt((looped**2).mean())) or 1.0
    gain = voiced_rms(speech) / (noise_rms * 10 ** (snr_db / 20))
    out = looped * gain
    out[lead : lead + len(speech)] += speech
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("speech")
    parser.add_argument("noise")
    parser.add_argument("--snr", type=float, required=True, help="speech over noise, in dB")
    parser.add_argument("-o", "--out", required=True)
    args = parser.parse_args()
    write(args.out, mix(read(args.speech), read(args.noise), args.snr))
    print(f"wrote {args.out} at {args.snr} dB SNR")


if __name__ == "__main__":
    main()
