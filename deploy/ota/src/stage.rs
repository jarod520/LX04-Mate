use flate2::read::GzDecoder;
use std::{
    fs::{self, File},
    io::{self, Read, Seek},
    path::Path,
};

const MAX_ARCHIVE: u64 = 128 * 1024 * 1024;
const MAX_ENTRIES: usize = 1024;
const REQUIRED: &[&str] = &[
    "hm-core",
    "hm-core.bin",
    "lx04-mate-gateway",
    "lx04-mate-gateway.bin",
    "silero_vad.onnx",
    "web/index.html",
    "kws/hm-kws",
    "kws/run.sh",
    "kws/kw.txt",
    "kws/libonnxruntime.so",
    "kws/libsherpa-onnx-c-api.so",
    "kws/model/tokens.txt",
    "kws/model/encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx",
    "kws/model/decoder-epoch-13-avg-2-chunk-16-left-64.onnx",
    "kws/model/joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx",
];

fn io_error(error: io::Error) -> String {
    error.to_string()
}

fn unpack(file: File, destination: &Path) -> Result<(), String> {
    let mut tar = tar::Archive::new(GzDecoder::new(file));
    let mut bytes_left = MAX_ARCHIVE;
    // Raw iteration rejects PAX/GNU extension records before tar can allocate
    // buffers from their declared lengths or reinterpret the member paths.
    for (index, entry) in tar.entries().map_err(io_error)?.raw(true).enumerate() {
        if index >= MAX_ENTRIES {
            return Err("release has too many archive entries".into());
        }
        let mut entry = entry.map_err(io_error)?;
        let raw_name = entry.path_bytes().into_owned();
        let name = std::str::from_utf8(&raw_name).map_err(|_| "invalid archive name encoding")?;
        let name = name.strip_suffix('/').unwrap_or(name);
        if name.len() > 240
            || name.split('/').any(|part| {
                part.is_empty()
                    || part == "."
                    || part == ".."
                    || !part
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
            })
        {
            return Err("invalid release archive path".into());
        }
        let kind = entry.header().entry_type();
        let root = name.split('/').next().unwrap();
        if !matches!(root, "web" | "kws")
            && (name.contains('/')
                || !REQUIRED.contains(&root)
                    && !matches!(
                        root,
                        "lx04-power-key"
                            | "gateway-playback-gain"
                            | "gateway-aec-gain"
                            | "gateway-dual-kws"
                            | "soft-reference.f32"
                            | "lx04-vpm-worker"
                    ))
        {
            return Err("archive member is outside the LX04 release layout".into());
        }
        let path = destination.join(name);
        if kind.is_dir() && entry.size() == 0 && matches!(root, "web" | "kws") {
            fs::create_dir_all(path).map_err(io_error)?;
        } else if kind.is_file() && !matches!(name, "web" | "kws") {
            bytes_left = bytes_left
                .checked_sub(entry.size())
                .ok_or("expanded release exceeds its size limit")?;
            fs::create_dir_all(path.parent().unwrap()).map_err(io_error)?;
            let mut output = File::create_new(&path).map_err(io_error)?;
            let count = io::copy(&mut entry, &mut output).map_err(io_error)?;
            if count != entry.size() {
                return Err("truncated archive member".into());
            }
            #[cfg(unix)]
            if matches!(
                name,
                "hm-core"
                    | "hm-core.bin"
                    | "lx04-mate-gateway"
                    | "lx04-mate-gateway.bin"
                    | "kws/run.sh"
                    | "kws/hm-kws"
                    | "lx04-power-key"
                    | "lx04-vpm-worker"
            ) {
                use std::os::unix::fs::PermissionsExt;
                output
                    .set_permissions(fs::Permissions::from_mode(0o700))
                    .map_err(io_error)?;
            }
        } else {
            return Err("unsupported release archive member type".into());
        }
    }
    // Tar stops at its first zero block. Read the remaining padding to
    // validate the gzip trailer and keep padding itself bounded.
    let mut padding = Vec::new();
    tar.into_inner()
        .take(65_537)
        .read_to_end(&mut padding)
        .map_err(io_error)?;
    if padding.len() > 65_536 || padding.iter().any(|&byte| byte != 0) {
        return Err("invalid archive padding".into());
    }
    for name in REQUIRED {
        if !fs::metadata(destination.join(name)).is_ok_and(|m| m.is_file() && m.len() > 0) {
            return Err(format!("missing release file: {name}"));
        }
    }
    let dual = destination.join("gateway-dual-kws").is_file();
    let spatial = fs::metadata(destination.join("soft-reference.f32")).ok();
    if dual && spatial.is_some() {
        return Err("choose either gateway-dual-kws or soft-reference.f32".into());
    }
    if spatial.as_ref().is_some_and(|m| m.len() != 2064) {
        return Err("soft-reference.f32 must be a 2064-byte file".into());
    }
    if let Ok(marker) = fs::metadata(destination.join("kws/parallel-first-pass")) {
        if !marker.is_file() || spatial.is_none() {
            return Err("parallel KWS requires a marker file and soft-reference.f32".into());
        }
    }
    if dual || spatial.is_some() {
        for name in ["gateway-aec-gain", "lx04-vpm-worker"] {
            if !fs::metadata(destination.join(name)).is_ok_and(|m| m.is_file() && m.len() > 0) {
                return Err(format!("dual KWS requires release file: {name}"));
            }
        }
    }
    Ok(())
}

pub(super) fn stage(
    key: &str,
    floor: &str,
    source: &Path,
    incoming: &Path,
) -> Result<String, String> {
    let metadata = source.join("manifest.json");
    let signature = source.join("manifest.sig");
    let manifest = super::verified_manifest(
        key,
        floor,
        &super::read_small(
            metadata.to_str().ok_or("invalid metadata path")?,
            super::MAX_MANIFEST_BYTES,
        )?,
        &super::read_small(signature.to_str().ok_or("invalid signature path")?, 130)?,
    )?;
    let mut file = File::open(source.join("lx04-mate.tar.gz")).map_err(io_error)?;
    if manifest.size > MAX_ARCHIVE || file.metadata().map_err(io_error)?.len() != manifest.size {
        return Err("archive exceeds its size limit or has the wrong size".into());
    }
    let (count, digest) = super::archive_hash(&mut file).map_err(io_error)?;
    if count != manifest.size || digest != manifest.sha256 {
        return Err("archive size or SHA-256 mismatch".into());
    }
    file.rewind().map_err(io_error)?;
    let name = format!("ota-{}", manifest.serial);
    let output = incoming.join(&name);
    let temporary = incoming.join(format!(".{name}.partial"));
    fs::create_dir(&temporary).map_err(io_error)?;
    let result = (|| {
        if output.symlink_metadata().is_ok() {
            return Err("release staging directory already exists".into());
        }
        unpack(file, &temporary)?;
        fs::rename(&temporary, output).map_err(io_error)?;
        Ok(name)
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(temporary);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use flate2::{write::GzEncoder, Compression};
    use std::{
        io::Cursor,
        path::PathBuf,
        time::{SystemTime, UNIX_EPOCH},
    };

    struct Scratch(PathBuf);

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn release_validates_optional_wake_profiles() {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let root =
            std::env::temp_dir().join(format!("lx04-ota-test-{}-{stamp}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let _scratch = Scratch(root.clone());
        let worker_name = "lx04-vpm-worker";
        let worker_bytes = b"worker fixture";

        let profile = [0_u8; 2064];
        let short_profile = [0_u8; 2063];
        for (label, worker, dual, aec, spatial, expected_error) in [
            ("legacy", false, false, false, None, None),
            ("vpm", true, false, true, None, None),
            ("dual", true, true, true, None, None),
            (
                "dual_no_worker",
                false,
                true,
                true,
                None,
                Some("dual KWS requires release file: lx04-vpm-worker"),
            ),
            (
                "dual_no_aec",
                true,
                true,
                false,
                None,
                Some("dual KWS requires release file: gateway-aec-gain"),
            ),
            ("spatial", true, false, true, Some(profile.as_slice()), None),
            ("parallel", true, false, true, Some(profile.as_slice()), None),
            (
                "parallel_no_spatial",
                true,
                false,
                true,
                None,
                Some("parallel KWS requires a marker file and soft-reference.f32"),
            ),
            (
                "spatial_no_worker",
                false,
                false,
                true,
                Some(profile.as_slice()),
                Some("dual KWS requires release file: lx04-vpm-worker"),
            ),
            (
                "spatial_no_aec",
                true,
                false,
                false,
                Some(profile.as_slice()),
                Some("dual KWS requires release file: gateway-aec-gain"),
            ),
            (
                "spatial_short",
                true,
                false,
                true,
                Some(short_profile.as_slice()),
                Some("soft-reference.f32 must be a 2064-byte file"),
            ),
            (
                "both",
                true,
                true,
                true,
                Some(profile.as_slice()),
                Some("choose either gateway-dual-kws or soft-reference.f32"),
            ),
        ] {
            let output = root.join(label);
            fs::create_dir(&output).unwrap();
            let source = root.join(format!("{label}.tar.gz"));
            let encoder = GzEncoder::new(File::create(&source).unwrap(), Compression::fast());
            let mut archive = tar::Builder::new(encoder);
            let worker_entry = worker.then_some((worker_name, worker_bytes.as_slice()));
            let entries = REQUIRED.iter().map(|name| (*name, b"required".as_slice()));
            let flags = [
                dual.then_some(("gateway-dual-kws", b"".as_slice())),
                aec.then_some(("gateway-aec-gain", b"32\n".as_slice())),
                spatial.map(|data| ("soft-reference.f32", data)),
                label.starts_with("parallel").then_some(("kws/parallel-first-pass", b"".as_slice())),
            ];
            for (name, content) in entries
                .chain(worker_entry)
                .chain(flags.into_iter().flatten())
            {
                let mut header = tar::Header::new_ustar();
                header.set_size(content.len() as u64);
                header.set_entry_type(tar::EntryType::Regular);
                header.set_mode(0o600);
                archive
                    .append_data(&mut header, name, Cursor::new(content))
                    .unwrap();
            }
            archive.into_inner().unwrap().finish().unwrap();
            let result = unpack(File::open(source).unwrap(), &output);
            if let Some(expected_error) = expected_error {
                assert_eq!(result.unwrap_err(), expected_error, "{label}");
                continue;
            }
            result.unwrap();
            assert_eq!(output.join("gateway-dual-kws").is_file(), dual);
            let spatial_path = output.join("soft-reference.f32");
            if let Some(data) = spatial {
                assert_eq!(fs::read(spatial_path).unwrap(), data);
            } else {
                assert!(!spatial_path.exists());
            }

            let path = output.join(worker_name);
            if worker {
                assert_eq!(fs::read(&path).unwrap(), worker_bytes);
                #[cfg(unix)]
                {
                    use std::os::unix::fs::PermissionsExt;
                    assert_eq!(
                        fs::metadata(path).unwrap().permissions().mode() & 0o777,
                        0o700
                    );
                }
            } else {
                assert!(!path.exists());
            }
        }
    }
}
