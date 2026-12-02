use std::{
    io::{self, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::mpsc::{self, Receiver, SyncSender, TryRecvError},
    thread,
};

const VPM_HASH: &str = "ad2fe912865e8af2442e9db41490674d454073df281a9de21b961d1666b8829c";
const CALLBACK_SAMPLES: usize = 256;

pub struct Vpm {
    program: PathBuf,
    spatial_profile: Option<PathBuf>,
    worker: Option<Worker>,
    disabled: bool,
}

impl Vpm {
    pub fn new(program: PathBuf, spatial_profile: Option<PathBuf>) -> io::Result<Self> {
        let hash = Command::new("/system/bin/sha256sum")
            .arg("/system/lib/libvpm.so")
            .output()?;
        if !hash.status.success()
            || hash.stdout.split(|b| b.is_ascii_whitespace()).next() != Some(VPM_HASH.as_bytes())
        {
            return Err(io::Error::other("untested LX04 VPM library"));
        }
        Ok(Self {
            program,
            spatial_profile,
            worker: None,
            disabled: false,
        })
    }

    pub fn reset(&mut self) {
        self.worker = None;
    }

    pub fn process(
        &mut self,
        raw: &[u8],
        enhanced: &mut Vec<i16>,
        reference: &mut Vec<i16>,
    ) -> bool {
        enhanced.clear();
        reference.clear();
        if self.disabled {
            return false;
        }
        if self.worker.is_none() {
            match Worker::start(&self.program, self.spatial_profile.as_deref()) {
                Ok(worker) => self.worker = Some(worker),
                Err(error) => {
                    eprintln!("[vpm] cannot start worker: {error}");
                    self.disable_failed_mode();
                    return false;
                }
            }
        }
        if self.worker.as_mut().unwrap().process(raw, enhanced, reference) {
            true
        } else {
            self.disable_failed_mode();
            false
        }
    }

    fn disable_failed_mode(&mut self) {
        self.reset();
        if self.spatial_profile.take().is_some() {
            eprintln!("[vpm] spatial worker unavailable; reverting to single-track VPM");
        } else {
            eprintln!("[vpm] worker unavailable; reverting to existing LX04 KWS audio");
            self.disabled = true;
        }
    }
}

struct Worker {
    child: Child,
    input: SyncSender<Vec<u8>>,
    output: Receiver<[i16; CALLBACK_SAMPLES * 2]>,
    channels: usize,
    submitted: usize,
    received: usize,
}

impl Worker {
    fn start(program: &Path, spatial_profile: Option<&Path>) -> io::Result<Self> {
        let mut command = Command::new(program);
        command.args(["--stock-start", "--stdio"]);
        let channels = if let Some(profile) = spatial_profile {
            command.args(["--paired-output", "--spatial-reference-profile"]).arg(profile);
            2
        } else {
            1
        };
        let mut child = command.stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let mut stdin = child.stdin.take().unwrap();
        let mut stdout = child.stdout.take().unwrap();
        let (input, outgoing) = mpsc::sync_channel::<Vec<u8>>(4);
        let (incoming, output) = mpsc::sync_channel(32);
        thread::spawn(move || {
            for chunk in outgoing {
                if stdin.write_all(&chunk).is_err() {
                    break;
                }
            }
        });
        thread::spawn(move || {
            let mut bytes = [0; CALLBACK_SAMPLES * 4];
            while stdout.read_exact(&mut bytes[..CALLBACK_SAMPLES * channels * 2]).is_ok() {
                let chunk =
                    std::array::from_fn(|i| i16::from_le_bytes([bytes[i * 2], bytes[i * 2 + 1]]));
                if incoming.try_send(chunk).is_err() {
                    break;
                }
            }
        });
        eprintln!("[vpm] LX04 worker started channels={channels}");
        Ok(Self {
            child,
            input,
            output,
            channels,
            submitted: 0,
            received: 0,
        })
    }

    fn process(&mut self, raw: &[u8], enhanced: &mut Vec<i16>, reference: &mut Vec<i16>) -> bool {
        let mut bytes = Vec::with_capacity(raw.len() / 27 * 6);
        for row in raw.chunks_exact(27) {
            for (slot, shift) in [(0, 4), (1, 4), (8, 8)] {
                let offset = slot * 3;
                let packed = i32::from_le_bytes([0, row[offset], row[offset + 1], row[offset + 2]]);
                bytes.extend_from_slice(&((packed >> (8 + shift)) as i16).to_le_bytes());
            }
        }
        if self.input.try_send(bytes).is_err() {
            return false;
        }
        self.submitted += raw.len() / 27;
        loop {
            match self.output.try_recv() {
                Ok(chunk) => {
                    if self.channels == 1 {
                        enhanced.extend_from_slice(&chunk[..CALLBACK_SAMPLES]);
                    } else {
                        for frame in chunk.chunks_exact(2) {
                            enhanced.push(frame[0]);
                            reference.push(frame[1]);
                        }
                    }
                }
                Err(TryRecvError::Empty) => break,
                Err(TryRecvError::Disconnected) => return false,
            }
        }
        self.received += enhanced.len();
        if self.submitted % 160_000 == 0 {
            eprintln!(
                "[vpm] submitted={} received={} queued_frames={}",
                self.submitted,
                self.received,
                self.submitted.saturating_sub(self.received)
            );
        }
        self.submitted.saturating_sub(self.received) <= 8_000
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
