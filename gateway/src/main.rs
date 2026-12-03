mod aaudio;
mod playback_gain;
mod vpm;

use aaudio::Stream;
use home_mate_device_gateway::firmware::{
    leds, ButtonEvent, Firmware, FirmwareConfig, Hardware, PLAY_PERIOD,
};
use std::{
    io,
    path::PathBuf,
    sync::{Arc, Mutex},
    time::Instant,
};

#[derive(Default)]
struct Playback {
    stream: Option<Stream>,
    closed_xruns: u64,
    first_write_xruns: u64,
    write_timing: WriteTiming,
    samples: u64,
    energy: u64,
    peak: u16,
    gain: Option<playback_gain::PlaybackGain>,
    adjusted: Vec<i16>,
}

#[derive(Default)]
struct WriteTiming {
    previous_end: Option<Instant>,
    previous_xruns: u64,
    longest_gap_us: u128,
    longest_write_us: u128,
    xrun_longest_gap_us: u128,
    xrun_before_write: u64,
    xrun_min_queued_frames: Option<u64>,
}

#[derive(Default)]
struct Capture {
    stream: Option<Stream>,
    frames: u64,
    closed_xruns: u64,
}

#[derive(Default)]
struct Lx04 {
    input: Mutex<Capture>,
    vpm: Mutex<Option<vpm::Vpm>>,
    dual_kws: bool,
    spatial_kws: bool,
    paired_kws: bool,
    parallel_kws: bool,
    output: Mutex<Playback>,
}

impl Lx04 {
    fn finish_output(&self, finish: fn(&mut Stream) -> io::Result<()>) -> io::Result<()> {
        let mut output = self.output.lock().unwrap();
        let Some(mut stream) = output.stream.take() else {
            return Ok(());
        };
        let before_finish_xruns = stream.xruns();
        let result = finish(&mut stream);
        let xruns = stream.xruns();
        output.closed_xruns += xruns;
        if output.samples > 0 {
            let rms = (output.energy as f64 / output.samples as f64).sqrt();
            eprintln!(
                "LX04 AAudio output samples={} rms={rms:.2} peak={} xruns={xruns} first_write_xruns={} before_finish_xruns={before_finish_xruns}",
                output.samples, output.peak, output.first_write_xruns
            );
        }
        if output.samples > 0 {
            let timing = &output.write_timing;
            eprintln!(
                "LX04 AAudio output timing max_gap_us={} max_write_us={} xrun_max_gap_us={} xrun_before_write={} xrun_min_queued_frames={:?}",
                timing.longest_gap_us,
                timing.longest_write_us,
                timing.xrun_longest_gap_us,
                timing.xrun_before_write,
                timing.xrun_min_queued_frames
            );
        }
        output.write_timing = WriteTiming::default();
        output.samples = 0;
        output.first_write_xruns = 0;
        output.energy = 0;
        output.peak = 0;
        if output.gain.is_some() {
            output.gain = Some(playback_gain::PlaybackGain::new());
        }
        result.and(stream.close())
    }
}

impl Hardware for Lx04 {
    fn kws_frontend(&self, raw: &[u8], enhanced: &mut Vec<i16>, reference: &mut Vec<i16>) -> bool {
        self.vpm
            .lock()
            .unwrap()
            .as_mut()
            .is_some_and(|vpm| vpm.process(raw, enhanced, reference))
    }

    fn dual_kws(&self) -> bool {
        self.dual_kws
    }

    fn spatial_kws(&self) -> bool {
        self.spatial_kws
    }

    fn parallel_kws(&self) -> bool {
        self.parallel_kws
    }
    fn paired_kws(&self) -> bool {
        self.paired_kws
    }

    fn reset_kws_frontend(&self) {
        if let Some(vpm) = self.vpm.lock().unwrap().as_mut() {
            vpm.reset();
        }
    }
    fn capture_read(&self, bytes: &mut [u8], frames: u32) -> io::Result<u32> {
        // The upstream transport accepts 9 slots. LX04 supplies only two mics and one reference.
        let mut samples = [0i16; 1280 * 3];
        let frames = (frames as usize).min(1280);
        if bytes.len() < frames * 27 {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let mut input = self.input.lock().unwrap();
        if input.stream.is_none() {
            input.stream = Some(Stream::open(true)?);
        }
        let count = input
            .stream
            .as_mut()
            .unwrap()
            .read(&mut samples[..frames * 3]);
        let count = match count {
            Ok(count) => count,
            Err(error) => {
                let stream = input.stream.take().unwrap();
                input.closed_xruns += stream.xruns();
                eprintln!(
                    "LX04 AAudio input interrupted frames={} xruns={}",
                    input.frames, input.closed_xruns
                );
                return Err(error);
            }
        };
        const REPORT_FRAMES: u64 = 160_000;
        let previous_frames = input.frames;
        input.frames += count as u64;
        if input.frames / REPORT_FRAMES != previous_frames / REPORT_FRAMES {
            let xruns = input.closed_xruns + input.stream.as_ref().unwrap().xruns();
            eprintln!("LX04 AAudio input frames={} xruns={xruns}", input.frames);
        }
        for (out, row) in bytes
            .chunks_exact_mut(27)
            .zip(samples[..count * 3].chunks_exact(3))
        {
            out.fill(0);
            // The upstream non-AEC downmix shifts by four. Preserve the measured S16 levels.
            for (slot, value) in [0, 1, 8].into_iter().zip(row) {
                let shift = if slot == 8 { 8 } else { 4 };
                let packed = (i32::from(*value) << shift).to_le_bytes();
                out[slot * 3..slot * 3 + 3].copy_from_slice(&packed[..3]);
            }
        }
        Ok(count as u32)
    }

    fn playback_write(&self, samples: &[i16], frames: u32) -> io::Result<u32> {
        let samples = samples
            .get(..frames as usize * 2)
            .ok_or(io::ErrorKind::InvalidInput)?;
        if samples.is_empty() {
            return Ok(0);
        }
        let mut output = self.output.lock().unwrap();
        if output.stream.is_none() {
            output.stream = Some(Stream::open(false)?);
        }
        let Playback {
            stream,
            gain,
            adjusted,
            samples: count,
            first_write_xruns,
            write_timing,
            energy,
            peak,
            ..
        } = &mut *output;
        let samples = if let Some(gain) = gain {
            gain.process(samples, adjusted);
            adjusted.as_slice()
        } else {
            samples
        };
        let stream = stream.as_mut().unwrap();
        let queued_before = stream.queued_frames();
        let xruns_before = stream.xruns();
        let begin = Instant::now();
        stream.write(samples)?;
        let end = Instant::now();
        let xruns_after = stream.xruns();
        if let Some(previous_end) = write_timing.previous_end {
            let gap = begin.duration_since(previous_end).as_micros();
            write_timing.longest_gap_us = write_timing.longest_gap_us.max(gap);
            write_timing.longest_write_us = write_timing
                .longest_write_us
                .max(end.duration_since(begin).as_micros());
            write_timing.xrun_before_write +=
                xruns_before.saturating_sub(write_timing.previous_xruns);
            if xruns_after > write_timing.previous_xruns {
                write_timing.xrun_longest_gap_us = write_timing.xrun_longest_gap_us.max(gap);
                if let Some(queued) = queued_before {
                    write_timing.xrun_min_queued_frames = Some(
                        write_timing
                            .xrun_min_queued_frames
                            .map_or(queued, |min| min.min(queued)),
                    );
                }
            }
        } else {
            *first_write_xruns = xruns_after;
        }
        write_timing.previous_end = Some(end);
        write_timing.previous_xruns = xruns_after;
        *count += samples.len() as u64;
        for &sample in samples {
            *energy += i64::from(sample).pow(2) as u64;
            *peak = (*peak).max(sample.unsigned_abs());
        }
        Ok(frames)
    }

    fn playback_flush(&self) -> io::Result<()> {
        self.finish_output(Stream::flush)
    }
    fn playback_drain(&self) -> io::Result<()> {
        self.finish_output(Stream::drain)
    }
    fn playback_releases_when_idle(&self) -> bool {
        true
    }
    fn playback_underruns(&self) -> u64 {
        let output = self.output.lock().unwrap();
        output.closed_xruns + output.stream.as_ref().map_or(0, Stream::xruns)
    }
    fn led_write(&self, _: &[(u8, u8, u8); leds::RING_LEDS]) -> io::Result<()> {
        Ok(())
    }
    fn button_next(&self) -> io::Result<ButtonEvent> {
        Err(io::ErrorKind::Unsupported.into())
    }
    fn wake_lock(&self) -> io::Result<()> {
        Ok(())
    }
}

fn smoke_test() -> io::Result<()> {
    let hw = Lx04::default();
    let mut capture = [0; 1280 * 27];
    let frames = hw.capture_read(&mut capture, 1280)?;
    if frames == 0 {
        return Err(io::Error::other("empty LX04 capture"));
    }
    let period = PLAY_PERIOD as usize;
    let tone = |base: usize, duration: usize| -> Vec<i16> {
        (base..base + period)
            .flat_map(|i| {
                let ramp = i.min(duration.saturating_sub(i)).min(480) as f32 / 480.0;
                let s = ((i as f32 * std::f32::consts::TAU * 440.0 / 48_000.0).sin()
                    * 8192.0
                    * ramp) as i16;
                [s, s]
            })
            .collect()
    };
    for block in 0..12 {
        hw.playback_write(&tone(block * period, 36 * period), PLAY_PERIOD)?;
    }
    hw.playback_flush()?;
    eprintln!("LX04 stop and close ok");
    for block in 0..24 {
        hw.playback_write(&tone(block * period, 24 * period), PLAY_PERIOD)?;
    }
    hw.playback_drain()?;
    eprintln!(
        "LX04 reopen, drain and close ok; capture_frames={frames}; output_xruns={}",
        hw.playback_underruns()
    );
    Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let mut args = std::env::args().skip(1);
    if args.len() == 1 && args.next_back().as_deref() == Some("--audio-smoke") {
        return Ok(smoke_test()?);
    }
    let core_port: u16 = args
        .next()
        .ok_or("usage: lx04-mate-gateway CORE_PORT STATE_DIR [KWS_DIR] [--experimental-playback-gain] [--experimental-barge-in] [--experimental-vpm WORKER] [--experimental-dual-kws | --experimental-spatial-kws PROFILE] [--experimental-spatial-paired-review | --spatial-parallel-kws] [--aec | --aec-measure [--aec-measure-secs SECONDS]] | --audio-smoke")?
        .parse()?;
    let state_dir = args.next().ok_or("missing STATE_DIR")?.into();
    let mut kws_dir = None;
    let mut aec = false;
    let mut aec_measure = false;
    let mut aec_measure_secs = None;
    let mut experimental_playback_gain = false;
    let mut experimental_barge_in = false;
    let mut vpm_worker = None;
    let mut dual_kws = false;
    let mut spatial_profile = None;
    let mut paired_kws = false;
    let mut parallel_kws = false;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--experimental-playback-gain" if !experimental_playback_gain => {
                experimental_playback_gain = true
            }
            "--experimental-barge-in" if !experimental_barge_in => experimental_barge_in = true,
            "--experimental-vpm" if vpm_worker.is_none() => {
                vpm_worker = Some(std::fs::canonicalize(
                    args.next().ok_or("missing VPM worker path")?,
                )?);
            }
            "--experimental-dual-kws" if !dual_kws => dual_kws = true,
            "--experimental-spatial-kws" if spatial_profile.is_none() => {
                spatial_profile = Some(PathBuf::from(args.next().ok_or("missing spatial profile path")?));
            }
            "--experimental-spatial-paired-review" if !paired_kws && !parallel_kws => paired_kws = true,
            "--spatial-parallel-kws" if !parallel_kws && !paired_kws => parallel_kws = true,
            "--aec" if !aec => aec = true,
            "--aec-measure" if !aec => {
                aec = true;
                aec_measure = true;
            }
            "--aec-measure-secs" if aec_measure && aec_measure_secs.is_none() => {
                let seconds = args
                    .next()
                    .ok_or("missing AEC measurement duration")?
                    .parse::<u64>()?;
                if !(1..=120).contains(&seconds) {
                    return Err("AEC measurement duration must be 1–120 seconds".into());
                }
                aec_measure_secs = Some(seconds);
            }
            _ if !arg.starts_with('-') && kws_dir.is_none() => {
                kws_dir = Some(std::fs::canonicalize(PathBuf::from(arg))?);
            }
            _ => return Err("invalid gateway arguments".into()),
        }
    }
    if core_port == 0 {
        return Err("invalid Core port".into());
    }
    if experimental_barge_in && !aec {
        return Err("--experimental-barge-in requires --aec or --aec-measure".into());
    }
    if dual_kws && spatial_profile.is_some() {
        return Err("choose one dual wake input mode".into());
    }
    let spatial_kws = spatial_profile.is_some();
    if (paired_kws || parallel_kws) && !spatial_kws {
        return Err("Paired KWS requires --experimental-spatial-kws".into());
    }
    let dual_kws = dual_kws || spatial_kws;
    let mut cfg = FirmwareConfig {
        core_addr: format!("127.0.0.1:{core_port}"),
        device_id: "lx04-mate".into(),
        model: "LX04".into(),
        version: concat!("lx04-mate-gateway ", env!("CARGO_PKG_VERSION")).into(),
        state_dir,
        wifi: false,
        loudness: false,
        boot_health: false,
        mic_channels: vec![0, 1],
        barge_in: experimental_barge_in,
        aec,
        aec_measure,
        aec_measure_secs: aec_measure_secs.unwrap_or(24),
        kws_reload_timeout_ms: if dual_kws {
            55_000
        } else {
            home_mate_device_gateway::firmware::KWS_RELOAD_TIMEOUT_MS
        },
        ..FirmwareConfig::default()
    };
    if let Some(dir) = kws_dir {
        if !dir.join("run.sh").is_file() {
            return Err("KWS_DIR must contain run.sh".into());
        }
        cfg.kws = true;
        cfg.kws_dir = dir;
    }
    cfg.profile.model = cfg.model.clone();
    cfg.profile.unit_id = cfg.device_id.clone();
    if dual_kws && vpm_worker.is_none() {
        return Err("--experimental-dual-kws requires --experimental-vpm".into());
    }
    let hardware = Lx04 {
        dual_kws,
        spatial_kws,
        paired_kws: paired_kws || parallel_kws,
        parallel_kws,
        ..Lx04::default()
    };
    if let Some(path) = vpm_worker {
        if !cfg.kws || !cfg.aec {
            return Err("--experimental-vpm requires KWS_DIR and --aec".into());
        }
        *hardware.vpm.lock().unwrap() = Some(vpm::Vpm::new(path, spatial_profile)?);
    }
    if experimental_playback_gain {
        hardware.output.lock().unwrap().gain = Some(playback_gain::PlaybackGain::new());
        eprintln!("LX04 experimental peak-limited playback gain enabled");
    }
    Firmware::new(cfg, Arc::new(hardware)).run()
}
