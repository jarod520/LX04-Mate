// Stereo-linked peak limiter at the LX04 playback rate, after resampling.
const GAIN: f32 = 3.981_071_7; // +12 dB
const PEAK: f32 = 26_027.0; // -2 dBFS, rounded down
const RELEASE: f32 = 0.999_583_4; // 50 ms at 48 kHz

pub struct PlaybackGain(f32);

impl PlaybackGain {
    pub fn new() -> Self {
        Self(GAIN)
    }

    pub fn process(&mut self, input: &[i16], output: &mut Vec<i16>) {
        debug_assert_eq!(input.len() % 2, 0);
        output.clear();
        output.reserve(input.len());
        for frame in input.chunks_exact(2) {
            let peak = f32::from(frame[0].unsigned_abs().max(frame[1].unsigned_abs()).max(1));
            self.0 = (GAIN + (self.0 - GAIN) * RELEASE).min(PEAK / peak);
            output.extend(
                frame
                    .iter()
                    .map(|&sample| (f32::from(sample) * self.0).round() as i16),
            );
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limits_full_scale_and_preserves_stereo_balance() {
        let mut gain = PlaybackGain::new();
        let mut output = Vec::new();
        gain.process(&[-32768, 16384, 32767, -1, 0, 0], &mut output);
        assert_eq!(output[0], -26027);
        assert_eq!(output[1], 13014);
        assert!(output.iter().all(|value| value.unsigned_abs() <= 26027));
        assert_eq!(&output[4..], &[0, 0]);
    }

    #[test]
    fn chunk_boundaries_do_not_change_gain() {
        let input = [300, 400, 31000, 500, 1000, 1000, 300, 400];
        let mut whole = Vec::new();
        PlaybackGain::new().process(&input, &mut whole);
        let mut gain = PlaybackGain::new();
        let mut left = Vec::new();
        let mut right = Vec::new();
        gain.process(&input[..4], &mut left);
        gain.process(&input[4..], &mut right);
        left.extend(right);
        assert_eq!(whole, left);
    }
}
