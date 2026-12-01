#![allow(dead_code)]

use std::error::Error;
use std::fs::File;
use std::io::{BufReader, BufWriter, Read, Write};

mod aec;

#[macro_export]
macro_rules! fwlog {
    ($($arg:tt)*) => { eprintln!($($arg)*); };
}

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args().collect();
    if args.len() != 4 {
        return Err("usage: aec-replay <in.pcm> <new-out.pcm> <gain>".into());
    }
    let gain = args[3].parse()?;
    if !matches!(gain, 1 | 8 | 16 | 32 | 64) {
        return Err("invalid LX04 AEC gain".into());
    }
    let mut source = BufReader::new(File::open(&args[1])?);
    let length = source.get_ref().metadata()?.len();
    let frame_bytes = (aec::FRAME * 6) as u64;
    if length == 0 || length % frame_bytes != 0 {
        return Err("expected three S16LE channels in complete 20 ms frames".into());
    }
    let mut output = BufWriter::new(File::create_new(&args[2])?);
    let mut pipeline = aec::Pipeline::lx04(aec::TAIL, gain);
    let mut block = [[0i16; 9]; aec::FRAME];
    let mut fused = [0i16; aec::FRAME];
    let mut bytes = [0u8; aec::FRAME * 6];
    for _ in 0..length / frame_bytes {
        source.read_exact(&mut bytes)?;
        for (row, frame) in block.iter_mut().zip(bytes.chunks_exact(6)) {
            row[0] = i16::from_le_bytes([frame[0], frame[1]]);
            row[1] = i16::from_le_bytes([frame[2], frame[3]]);
            row[aec::REF_CHANNEL] = i16::from_le_bytes([frame[4], frame[5]]);
        }
        let (_, locked) = pipeline.process(&block, &mut fused);
        assert!(locked, "LX04 direct capture reference should be locked");
        let (left, right) = pipeline.replay_mic_frames();
        for (i, (&left, &right)) in left.iter().zip(right).enumerate() {
            assert_eq!(fused[i], aec::mean_pair(left, right));
            let offset = i * 6;
            bytes[offset..offset + 2].copy_from_slice(&left.to_le_bytes());
            bytes[offset + 2..offset + 4].copy_from_slice(&right.to_le_bytes());
        }
        output.write_all(&bytes)?;
    }
    output.flush()?;
    Ok(())
}
