use ed25519_dalek::{Signature, Signer, SigningKey, VerifyingKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    env, fs,
    io::{self, Read},
    path::Path,
};

const RELEASES: &str = "https://github.com/jarod520/LX04-Mate/releases/download";
const MAX_MANIFEST_BYTES: u64 = 4096;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    format: u32,
    model: String,
    abi: String,
    serial: u64,
    tag: String,
    size: u64,
    sha256: String,
}

impl Manifest {
    fn url(&self) -> Result<String, String> {
        if self.format != 1 || self.model != "LX04" || self.abi != "armv7-linux-androideabi" {
            return Err("unsupported manifest format, model or ABI".into());
        }
        if self.serial == 0
            || self.size == 0
            || self.tag.is_empty()
            || self.tag.len() > 80
            || !self.tag.as_bytes()[0].is_ascii_alphanumeric()
            || self.tag.contains("..")
            || !self
                .tag
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'))
        {
            return Err("invalid serial, archive size or release tag".into());
        }
        decode::<32>(&self.sha256)?;
        Ok(format!("{RELEASES}/{}/lx04-mate.tar.gz", self.tag))
    }
}

fn decode<const N: usize>(text: &str) -> Result<[u8; N], String> {
    let mut bytes = [0; N];
    hex::decode_to_slice(text.trim(), &mut bytes)
        .map_err(|_| format!("expected {N} bytes of hex"))?;
    Ok(bytes)
}

fn read_small(path: &str, limit: u64) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    fs::File::open(path)
        .and_then(|file| file.take(limit + 1).read_to_end(&mut bytes))
        .map_err(|e| e.to_string())?;
    if bytes.len() as u64 > limit {
        return Err("metadata file exceeds its size limit".into());
    }
    Ok(bytes)
}

fn read_hex<const N: usize>(path: &str) -> Result<[u8; N], String> {
    decode(std::str::from_utf8(&read_small(path, (2 * N + 2) as u64)?).map_err(|e| e.to_string())?)
}

fn archive(path: &Path) -> io::Result<(u64, String)> {
    let mut file = fs::File::open(path)?;
    let mut hash = Sha256::new();
    let size = io::copy(&mut file, &mut hash)?;
    Ok((size, hex::encode(hash.finalize())))
}

fn run(args: &[String]) -> Result<(), String> {
    match args {
        [cmd, seed] if cmd == "pubkey" => {
            println!(
                "{}",
                hex::encode(
                    SigningKey::from_bytes(&read_hex(seed)?)
                        .verifying_key()
                        .as_bytes()
                )
            );
        }
        [cmd, seed, tag, serial, payload, metadata, sig] if cmd == "sign" => {
            let (size, sha256) = archive(Path::new(payload)).map_err(|e| e.to_string())?;
            let manifest = Manifest {
                format: 1,
                model: "LX04".into(),
                abi: "armv7-linux-androideabi".into(),
                serial: serial.parse().map_err(|_| "invalid release serial")?,
                tag: tag.clone(),
                size,
                sha256,
            };
            let url = manifest.url()?;
            let bytes = serde_json::to_vec_pretty(&manifest).map_err(|e| e.to_string())?;
            let signature = SigningKey::from_bytes(&read_hex(seed)?).sign(&bytes);
            fs::write(metadata, bytes).map_err(|e| e.to_string())?;
            fs::write(sig, hex::encode(signature.to_bytes())).map_err(|e| e.to_string())?;
            println!("{url}");
        }
        [cmd, key, floor, metadata, sig, payload] if cmd == "verify" => {
            let key = VerifyingKey::from_bytes(&read_hex(key)?).map_err(|e| e.to_string())?;
            let manifest_bytes = read_small(metadata, MAX_MANIFEST_BYTES)?;
            key.verify_strict(&manifest_bytes, &Signature::from_bytes(&read_hex(sig)?))
                .map_err(|_| "invalid manifest signature")?;
            let manifest: Manifest =
                serde_json::from_slice(&manifest_bytes).map_err(|e| e.to_string())?;
            let url = manifest.url()?;
            if manifest.serial
                <= floor
                    .parse::<u64>()
                    .map_err(|_| "invalid installed serial")?
            {
                return Err("release serial must exceed the installed serial".into());
            }
            let (size, digest) = archive(Path::new(payload)).map_err(|e| e.to_string())?;
            if size != manifest.size || digest != manifest.sha256 {
                return Err("archive size or SHA-256 mismatch".into());
            }
            println!("{url}");
        }
        _ => {
            return Err(concat!(
                "usage: lx04-ota pubkey SEED | ",
                "sign SEED TAG SERIAL ARCHIVE MANIFEST SIGNATURE | ",
                "verify PUBKEY INSTALLED_SERIAL MANIFEST SIGNATURE ARCHIVE"
            )
            .into())
        }
    }
    Ok(())
}

fn main() {
    if let Err(error) = run(&env::args().skip(1).collect::<Vec<_>>()) {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
