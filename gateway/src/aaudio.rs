use std::{
    ffi::c_void,
    io,
    ptr::NonNull,
    time::{Duration, Instant},
};

const OPEN: i32 = 2;
const STARTING: i32 = 3;
const PAUSING: i32 = 5;
const PAUSED: i32 = 6;
const FLUSHING: i32 = 7;
const FLUSHED: i32 = 8;
const STOPPING: i32 = 9;
const STOPPED: i32 = 10;
const IO_TIMEOUT: i64 = 300_000_000;

#[link(name = "aaudio")]
extern "C" {
    fn AAudio_createStreamBuilder(builder: *mut *mut c_void) -> i32;
    fn AAudioStreamBuilder_delete(builder: *mut c_void) -> i32;
    fn AAudioStreamBuilder_openStream(builder: *mut c_void, stream: *mut *mut c_void) -> i32;
    fn AAudioStreamBuilder_setDirection(builder: *mut c_void, direction: i32);
    fn AAudioStreamBuilder_setSampleRate(builder: *mut c_void, rate: i32);
    fn AAudioStreamBuilder_setChannelCount(builder: *mut c_void, channels: i32);
    fn AAudioStreamBuilder_setFormat(builder: *mut c_void, format: i32);
    fn AAudioStream_getSampleRate(stream: *mut c_void) -> i32;
    fn AAudioStream_getChannelCount(stream: *mut c_void) -> i32;
    fn AAudioStream_getFormat(stream: *mut c_void) -> i32;
    fn AAudioStream_getDeviceId(stream: *mut c_void) -> i32;
    fn AAudioStream_getSharingMode(stream: *mut c_void) -> i32;
    fn AAudioStream_getXRunCount(stream: *mut c_void) -> i32;
    fn AAudioStream_requestStart(stream: *mut c_void) -> i32;
    fn AAudioStream_requestStop(stream: *mut c_void) -> i32;
    fn AAudioStream_requestPause(stream: *mut c_void) -> i32;
    fn AAudioStream_requestFlush(stream: *mut c_void) -> i32;
    fn AAudioStream_getState(stream: *mut c_void) -> i32;
    fn AAudioStream_waitForStateChange(
        stream: *mut c_void,
        current: i32,
        next: *mut i32,
        timeout: i64,
    ) -> i32;
    fn AAudioStream_close(stream: *mut c_void) -> i32;
    fn AAudioStream_getFramesRead(stream: *mut c_void) -> i64;
    fn AAudioStream_getFramesWritten(stream: *mut c_void) -> i64;
    fn AAudioStream_write(stream: *mut c_void, data: *const i16, frames: i32, timeout: i64) -> i32;
    fn AAudioStream_read(stream: *mut c_void, data: *mut i16, frames: i32, timeout: i64) -> i32;
}

fn check(operation: &str, code: i32) -> io::Result<i32> {
    if code < 0 {
        Err(io::Error::other(format!("AAudio {operation}: {code}")))
    } else {
        Ok(code)
    }
}

pub struct Stream(NonNull<c_void>);
// The Hardware adapter serializes all access to each owned stream with a mutex.
unsafe impl Send for Stream {}

impl Stream {
    pub fn open(input: bool) -> io::Result<Self> {
        let stream = Self::open_unstarted(input)?;
        stream.start()?;
        Ok(stream)
    }

    pub fn open_playback(samples: &[i16]) -> io::Result<(Self, usize)> {
        let stream = Self::open_unstarted(false)?;
        let frames = check("prime", unsafe {
            AAudioStream_write(
                stream.0.as_ptr(),
                samples.as_ptr(),
                (samples.len() / 2) as i32,
                0,
            )
        })? as usize;
        stream.start()?;
        Ok((stream, frames))
    }

    fn start(&self) -> io::Result<()> {
        check("start", unsafe {
            AAudioStream_requestStart(self.0.as_ptr())
        })
        .map(|_| ())
    }

    fn open_unstarted(input: bool) -> io::Result<Self> {
        let (rate, channels) = if input { (16_000, 3) } else { (48_000, 2) };
        let mut builder = std::ptr::null_mut();
        let mut stream = std::ptr::null_mut();
        unsafe {
            check("builder", AAudio_createStreamBuilder(&mut builder))?;
            AAudioStreamBuilder_setDirection(builder, i32::from(input));
            AAudioStreamBuilder_setSampleRate(builder, rate);
            AAudioStreamBuilder_setChannelCount(builder, channels);
            AAudioStreamBuilder_setFormat(builder, 1); // PCM_I16
            let result = AAudioStreamBuilder_openStream(builder, &mut stream);
            AAudioStreamBuilder_delete(builder);
            check("open", result)?;
            let stream =
                Self(NonNull::new(stream).ok_or_else(|| io::Error::other("null AAudio stream"))?);
            let ptr = stream.0.as_ptr();
            let actual = (
                AAudioStream_getSampleRate(ptr),
                AAudioStream_getChannelCount(ptr),
                AAudioStream_getFormat(ptr),
                AAudioStream_getSharingMode(ptr),
            );
            if actual != (rate, channels, 1, 1) {
                // PCM_I16, SHARED
                return Err(io::Error::other(format!(
                    "AAudio unexpected format {actual:?}"
                )));
            }
            eprintln!(
                "LX04 AAudio {} {rate}Hz {channels}ch S16 shared device={}",
                if input { "input" } else { "output" },
                AAudioStream_getDeviceId(ptr)
            );
            Ok(stream)
        }
    }

    pub fn read(&mut self, samples: &mut [i16]) -> io::Result<usize> {
        let frames = samples.len() / 3;
        let count = unsafe {
            AAudioStream_read(
                self.0.as_ptr(),
                samples.as_mut_ptr(),
                frames as i32,
                IO_TIMEOUT,
            )
        };
        Ok(check("read", count)? as usize)
    }

    pub fn write(&mut self, samples: &[i16]) -> io::Result<()> {
        let deadline = Instant::now() + Duration::from_millis(350);
        let mut samples = samples;
        while !samples.is_empty() {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return Err(io::Error::new(io::ErrorKind::TimedOut, "AAudio write"));
            }
            let count = unsafe {
                AAudioStream_write(
                    self.0.as_ptr(),
                    samples.as_ptr(),
                    (samples.len() / 2) as i32,
                    left.as_nanos() as i64,
                )
            };
            let count = check("write", count)? as usize;
            samples = &samples[count * 2..];
        }
        Ok(())
    }

    fn wait_while(&mut self, transitional: i32) -> io::Result<i32> {
        let ptr = self.0.as_ptr();
        let state = unsafe { AAudioStream_getState(ptr) };
        if state != transitional {
            return Ok(state);
        }
        let mut next = state;
        check("wait state", unsafe {
            AAudioStream_waitForStateChange(ptr, state, &mut next, IO_TIMEOUT)
        })?;
        Ok(next)
    }

    pub fn flush(&mut self) -> io::Result<()> {
        let ptr = self.0.as_ptr();
        let state = self.wait_while(STARTING)?;
        if state == OPEN {
            return Ok(());
        }
        check("pause", unsafe { AAudioStream_requestPause(ptr) })?;
        if self.wait_while(PAUSING)? != PAUSED {
            return Err(io::Error::other("AAudio did not pause"));
        }
        check("flush", unsafe { AAudioStream_requestFlush(ptr) })?;
        if self.wait_while(FLUSHING)? != FLUSHED {
            return Err(io::Error::other("AAudio did not flush"));
        }
        Ok(())
    }

    pub fn drain(&mut self) -> io::Result<()> {
        check("stop", unsafe { AAudioStream_requestStop(self.0.as_ptr()) })?;
        if self.wait_while(STOPPING)? != STOPPED {
            return Err(io::Error::other("AAudio did not stop after draining"));
        }
        if self.queued_frames().is_some_and(|queued| queued != 0) {
            return Err(io::Error::other(
                "AAudio stopped with queued playback frames",
            ));
        }
        Ok(())
    }

    pub fn queued_frames(&self) -> Option<u64> {
        let ptr = self.0.as_ptr();
        let (read, written) = unsafe {
            (
                AAudioStream_getFramesRead(ptr),
                AAudioStream_getFramesWritten(ptr),
            )
        };
        (read >= 0 && written >= 0).then(|| written.saturating_sub(read).max(0) as u64)
    }

    pub fn xruns(&self) -> u64 {
        unsafe { AAudioStream_getXRunCount(self.0.as_ptr()).max(0) as u64 }
    }

    pub fn close(self) -> io::Result<()> {
        let ptr = self.0.as_ptr();
        std::mem::forget(self);
        check("close", unsafe { AAudioStream_close(ptr) }).map(|_| ())
    }
}

impl Drop for Stream {
    fn drop(&mut self) {
        unsafe { AAudioStream_close(self.0.as_ptr()) };
    }
}
