mod download;
mod stage;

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
        if self.serial == 0 || self.size == 0 {
            return Err("invalid serial or archive size".into());
        }
        validate_tag(&self.tag)?;
        decode::<32>(&self.sha256)?;
        Ok(format!("{RELEASES}/{}/lx04-mate.tar.gz", self.tag))
    }
}

fn validate_tag(tag: &str) -> Result<(), String> {
    if tag.is_empty()
        || tag.len() > 80
        || !tag.as_bytes()[0].is_ascii_alphanumeric()
        || tag.contains("..")
        || !tag
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-' | b'_'))
    {
        return Err("invalid release tag".into());
    }
    Ok(())
}

fn verified_manifest(key: &str, floor: &str, bytes: &[u8], sig: &[u8]) -> Result<Manifest, String> {
    let key = VerifyingKey::from_bytes(&read_hex(key)?).map_err(|e| e.to_string())?;
    let signature = Signature::from_bytes(&decode(
        std::str::from_utf8(sig).map_err(|e| e.to_string())?,
    )?);
    key.verify_strict(bytes, &signature)
        .map_err(|_| "invalid manifest signature")?;
    let manifest: Manifest = serde_json::from_slice(bytes).map_err(|e| e.to_string())?;
    manifest.url()?;
    if manifest.serial
        <= floor
            .parse::<u64>()
            .map_err(|_| "invalid installed serial")?
    {
        return Err("release serial must exceed the installed serial".into());
    }
    Ok(manifest)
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
    archive_hash(&mut fs::File::open(path)?)
}

fn archive_hash(file: &mut fs::File) -> io::Result<(u64, String)> {
    let mut hash = Sha256::new();
    let size = io::copy(file, &mut hash)?;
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
            let manifest = verified_manifest(
                key,
                floor,
                &read_small(metadata, MAX_MANIFEST_BYTES)?,
                &read_small(sig, 130)?,
            )?;
            let url = manifest.url()?;
            let (size, digest) = archive(Path::new(payload)).map_err(|e| e.to_string())?;
            if size != manifest.size || digest != manifest.sha256 {
                return Err("archive size or SHA-256 mismatch".into());
            }
            println!("{url}");
        }
        [cmd, key, floor, tag, destination] if cmd == "fetch" => {
            let path = download::fetch(key, floor, tag, Path::new(destination))?;
            println!("{}", path.display());
        }
        [cmd] if cmd == "health" => {
            let client = reqwest::blocking::Client::builder()
                .no_proxy()
                .redirect(reqwest::redirect::Policy::none())
                .timeout(std::time::Duration::from_secs(2))
                .build()
                .map_err(|e| e.to_string())?;
            let response = client
                .get("http://127.0.0.1:31889/api/v0/status")
                .send()
                .map_err(|e| e.to_string())?;
            if response.status() != reqwest::StatusCode::OK {
                return Err(format!("Core health returned HTTP {}", response.status()));
            }
        }
        [cmd, key, floor, source, incoming] if cmd == "stage" => {
            let release = stage::stage(key, floor, Path::new(source), Path::new(incoming))?;
            println!("{release}");
        }
        _ => {
            return Err(concat!(
                "usage: lx04-ota pubkey SEED | ",
                "sign SEED TAG SERIAL ARCHIVE MANIFEST SIGNATURE | ",
                "verify PUBKEY INSTALLED_SERIAL MANIFEST SIGNATURE ARCHIVE | ",
                "fetch PUBKEY INSTALLED_SERIAL TAG NEW_DIRECTORY | ",
                "stage PUBKEY INSTALLED_SERIAL DOWNLOAD_DIRECTORY INCOMING_DIRECTORY | health"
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
