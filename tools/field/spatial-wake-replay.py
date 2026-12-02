"""Prepare offline LX04 dual-mic KWS comparisons. Requires NumPy on the host."""

import argparse
from pathlib import Path

import numpy as np

RATE = 16000
FFT_SIZE = 512
HOP = 128
WINDOW = np.sqrt(np.hanning(FFT_SIZE))


def read_pcm(path, channels):
    data = path.read_bytes()
    if not data or len(data) % (2 * channels):
        raise ValueError(f"{path}: expected complete S16LE frames")
    return np.frombuffer(data, dtype="<i2").reshape(-1, channels).astype(float)


def rms(signal):
    return np.sqrt(np.mean(signal ** 2))


def spectrum(signal):
    padded = np.pad(signal, (FFT_SIZE // 2, FFT_SIZE))
    frames = np.lib.stride_tricks.sliding_window_view(padded, FFT_SIZE)[::HOP]
    return np.fft.rfft(frames * WINDOW, axis=1)


def reconstruct(spectra, length):
    frames = np.fft.irfft(spectra, axis=1) * WINDOW
    signal = np.zeros((len(frames) - 1) * HOP + FFT_SIZE)
    norm = np.zeros_like(signal)
    for index, frame in enumerate(frames):
        region = slice(index * HOP, index * HOP + FFT_SIZE)
        signal[region] += frame
        norm[region] += WINDOW ** 2
    region = slice(FFT_SIZE // 2, FFT_SIZE // 2 + length)
    return signal[region] / np.maximum(norm[region], 1e-12)


def mid_side(mics):
    return spectrum(mics.mean(axis=1)), spectrum((mics[:, 0] - mics[:, 1]) / 2)


def delay_sum(microphones):
    """Reproduce the xiaoai-doubao correlation search with two LX04 mics."""
    mics = np.rint(microphones).astype(np.int64)
    output = np.empty(len(mics))
    for start in range(0, len(mics), 1440):
        left, right = mics[start:start + 1440].T
        length = len(left)
        max_lag = min(3, length - 1)

        def correlation(lag):
            begin = max(0, -lag)
            end = length - max(0, lag)
            return np.dot(left[begin:end], right[begin + lag:end + lag])

        lag = max(range(-max_lag, max_lag + 1), key=correlation)
        indices = np.clip(np.arange(length) + lag, 0, length - 1)
        output[start:start + length] = np.trunc((left + right[indices]) / 2)
    return output


def write_pcm(path, signal):
    rounded = np.rint(signal)
    if rounded.min() < -32768 or rounded.max() > 32767:
        raise ValueError(f"{path}: experiment signal clips")
    rounded.astype("<i2").tofile(path)


def fit_weights(noise):
    mid, side = mid_side(noise)
    cross = np.mean(mid * side.conj(), axis=0)
    mid_power = np.mean(abs(mid) ** 2, axis=0)
    side_power = np.mean(abs(side) ** 2, axis=0)
    weights = {}
    for label, regularization in (("soft", 0.10), ("strong", 0.025)):
        weight = cross / (side_power + regularization * mid_power + 1e-12)
        weights[label] = weight / np.maximum(1, abs(weight) / 2)
    return weights


def filtered(microphones, weight):
    mid, side = mid_side(microphones)
    return reconstruct(mid - weight * side, len(microphones))


def limit_peaks(signal, knee):
    magnitude = np.abs(signal)
    headroom = 32760 - knee
    excess = np.maximum(magnitude - knee, 0)
    return np.sign(signal) * (np.minimum(magnitude, knee) - headroom * np.expm1(-excess / headroom))


def prepare_field_tracks(mics, vpm, control, output, gain_scale, limiter_knee, export_profile):
    if len(mics) != len(vpm) or len(mics) < 20 * RATE:
        raise ValueError("field capture and VPM track must have the same length and 20 seconds of TV-only pre-roll")
    weight = fit_weights(mics[2 * RATE:12 * RATE])["soft"]
    held_tv = slice(12 * RATE, 20 * RATE)
    mono = {"mean": mics.mean(axis=1), "soft": filtered(mics, weight)}
    target_rms = rms(vpm[held_tv])
    if target_rms == 0 or any(rms(track[held_tv]) == 0 for track in mono.values()):
        raise ValueError("field TV-only calibration window is silent")
    gains = {name: gain_scale * target_rms / rms(track[held_tv]) for name, track in mono.items()}
    batches = {"field": mono}
    if control is not None:
        batches["control"] = {"mean": control.mean(axis=1), "soft": filtered(control, weight)}
    output.mkdir()
    if export_profile:
        if gains["soft"] > 2048:
            raise ValueError("soft reference gain exceeds the probe profile limit")
        # Match the ARMv7 probe format: 257 complex float32 weights, gain, knee.
        profile = np.concatenate((np.column_stack((weight.real, weight.imag)).ravel(),
                                  [gains["soft"], limiter_knee]))
        profile.astype("<f4").tofile(output / "soft-reference.f32")
    for name, tracks in batches.items():
        for kind, track in tracks.items():
            scaled = track * gains[kind]
            if limiter_knee is not None:
                scaled = limit_peaks(scaled, limiter_knee)
            scaled = np.rint(scaled)
            clipped = np.count_nonzero((scaled < -32768) | (scaled > 32767))
            write_pcm(output / f"{name}-{kind}.pcm", np.clip(scaled, -32768, 32767))
            print(f"{name}-{kind} samples={len(track)} gain={gains[kind]:.6f} clipped={clipped}")
        measured = held_tv if name == "field" else slice(None)
        soft_rms, mean_rms = (rms(tracks[kind][measured]) for kind in ("soft", "mean"))
        if soft_rms > 0 and mean_rms > 0:
            print(f"{name} TV residual change {20 * np.log10(soft_rms / mean_rms):.2f} dB before gain")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="16 kHz three-channel S16LE with a TV-only pre-roll")
    parser.add_argument("wake_fixture", nargs="?", type=Path, help="16 kHz mono S16LE with known wake words")
    parser.add_argument("output_directory", type=Path, help="new directory for offline replay files")
    parser.add_argument("--delay-sum", action="store_true", help="also reproduce the xiaoai-doubao two-mic comparison")
    parser.add_argument("--field-vpm", type=Path, help="matched VPM mono track for a capture with 20 seconds of TV-only pre-roll")
    parser.add_argument("--control", type=Path, help="separate three-channel control capture to process with the same field filter and gain")
    parser.add_argument("--field-gain-scale", type=float, help="fraction of the matched TV RMS gain in field mode")
    parser.add_argument("--field-limiter-knee", type=int, help="start soft peak compression at this S16 amplitude in field mode")
    parser.add_argument("--export-spatial-profile", action="store_true",
                        help="write soft-reference.f32 for the ARMv7 paired audio probe")
    args = parser.parse_args()
    if args.export_spatial_profile and (args.field_vpm is None or args.field_limiter_knee is None):
        parser.error("--export-spatial-profile requires --field-vpm and --field-limiter-knee")
    if args.field_vpm:
        if args.wake_fixture or args.delay_sum:
            parser.error("--field-vpm replaces the wake fixture and --delay-sum")
        mics = read_pcm(args.capture, 3)[:, :2]
        vpm = read_pcm(args.field_vpm, 1)[:, 0]
        control = read_pcm(args.control, 3)[:, :2] if args.control else None
        gain_scale = 1.0 if args.field_gain_scale is None else args.field_gain_scale
        if not 0 < gain_scale <= 1:
            parser.error("--field-gain-scale must be greater than 0 and at most 1")
        if args.field_limiter_knee is not None and not 0 < args.field_limiter_knee < 32760:
            parser.error("--field-limiter-knee must be between 1 and 32759")
        prepare_field_tracks(mics, vpm, control, args.output_directory, gain_scale,
                             args.field_limiter_knee, args.export_spatial_profile)
        return
    if (args.wake_fixture is None or args.control or args.field_gain_scale is not None
            or args.field_limiter_knee is not None):
        parser.error("supply a wake fixture or use --field-vpm [--control PCM]")
    mics = read_pcm(args.capture, 3)[:, :2]
    voice = read_pcm(args.wake_fixture, 1)[:, 0]
    if len(mics) <= 5 * RATE:
        parser.error("need a five-second TV-only pre-roll and additional capture audio")

    train = mics[:2 * RATE]
    held_tv = mics[2 * RATE:5 * RATE]
    voice_level = rms(voice)
    tv_level = rms(held_tv.mean(axis=1))
    if min(voice_level, tv_level) == 0:
        parser.error("need non-silent wake fixture and held-out television audio")
    weights = fit_weights(train)

    background = np.tile(held_tv, ((len(voice) + len(held_tv) - 1) // len(held_tv), 1))[:len(voice)]
    background *= voice_level / rms(background.mean(axis=1))
    centered = np.column_stack([voice, voice])
    inputs = {
        "clean": centered,
        "tv": background,
        "plus6": centered + background * 10 ** (-6 / 20),
        "zero": centered + background,
        "real": mics,
    }
    args.output_directory.mkdir()
    for label, microphones in inputs.items():
        write_pcm(args.output_directory / f"{label}-mean.pcm", microphones.mean(axis=1))
        if args.delay_sum:
            result = delay_sum(microphones)
            if label == "clean" and not np.array_equal(result, voice):
                raise RuntimeError("delay-and-sum changed the centered wake control")
            write_pcm(args.output_directory / f"{label}-delay-sum.pcm", result)
        for method, weight in weights.items():
            result = filtered(microphones, weight)
            if label == "clean":
                if not np.array_equal(np.rint(result), voice):
                    raise RuntimeError("spatial filter changed the centered wake control")
                continue  # The control is byte-identical to clean-mean.pcm.
            write_pcm(args.output_directory / f"{label}-{method}.pcm", result)
    for method, weight in weights.items():
        residual = rms(filtered(held_tv, weight))
        print(f"{method}: held-out TV change {20 * np.log10(residual / tv_level):.2f} dB")


if __name__ == "__main__":
    main()
