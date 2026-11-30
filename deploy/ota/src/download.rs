use reqwest::{blocking::Client, redirect::Policy, Url};
use sha2::{Digest, Sha256};
use std::{
    fs::{self, File},
    io::{self, Read},
    path::{Path, PathBuf},
    time::Duration,
};

const MAX_ARCHIVE_BYTES: u64 = 128 * 1024 * 1024;
const ARCHIVE: &str = "lx04-mate.tar.gz";

fn release_asset_host(url: &Url) -> bool {
    url.scheme() == "https"
        && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && matches!(url.host_str(), Some("release-assets.githubusercontent.com"))
}

fn client() -> Result<Client, String> {
    Client::builder()
        .https_only(true)
        .no_proxy()
        .referer(false)
        .connect_timeout(Duration::from_secs(10))
        .timeout(Duration::from_secs(180))
        .redirect(Policy::custom(|hop| {
            if hop.previous().len() == 1 && release_asset_host(hop.url()) {
                hop.follow()
            } else {
                hop.error("unexpected release asset redirect")
            }
        }))
        .build()
        .map_err(|error| error.without_url().to_string())
}

fn response(client: &Client, url: &str, name: &str) -> Result<impl Read, String> {
    let response = client
        .get(url)
        .send()
        .and_then(|response| response.error_for_status())
        .map_err(|error| format!("{name} download failed: {}", error.without_url()))?;
    if response.status() != reqwest::StatusCode::OK {
        return Err(format!(
            "{name} returned unexpected HTTP {}",
            response.status()
        ));
    }
    Ok(response)
}

fn metadata(client: &Client, base: &str, name: &str, limit: u64) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    response(client, &format!("{base}/{name}"), name)?
        .take(limit + 1)
        .read_to_end(&mut bytes)
        .map_err(|error| format!("{name} read failed: {error}"))?;
    if bytes.len() as u64 > limit {
        return Err(format!("{name} exceeds its size limit"));
    }
    Ok(bytes)
}

pub(super) fn fetch(
    key: &str,
    floor: &str,
    tag: &str,
    directory: &Path,
) -> Result<PathBuf, String> {
    super::validate_tag(tag)?;
    let client = client()?;
    let base = format!("{}/{tag}", super::RELEASES);
    let bytes = metadata(&client, &base, "manifest.json", super::MAX_MANIFEST_BYTES)?;
    let signature = metadata(&client, &base, "manifest.sig", 130)?;
    let manifest = super::verified_manifest(key, floor, &bytes, &signature)?;
    if manifest.tag != tag || manifest.size > MAX_ARCHIVE_BYTES {
        return Err("manifest tag mismatch or archive exceeds its size limit".into());
    }
    let url = manifest.url()?;
    let mut body = response(&client, &url, ARCHIVE)?.take(manifest.size + 1);
    fs::create_dir(directory)
        .map_err(|error| format!("could not create staging directory: {error}"))?;
    let partial = directory.join("archive.partial");
    let result = (|| {
        let mut file = File::create_new(&partial).map_err(|e| e.to_string())?;
        let mut hash = Sha256::new();
        struct HashingWriter<'a> {
            file: &'a mut File,
            hash: &'a mut Sha256,
        }
        impl io::Write for HashingWriter<'_> {
            fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
                let size = self.file.write(bytes)?;
                self.hash.update(&bytes[..size]);
                Ok(size)
            }
            fn flush(&mut self) -> io::Result<()> {
                self.file.flush()
            }
        }
        let size = io::copy(
            &mut body,
            &mut HashingWriter {
                file: &mut file,
                hash: &mut hash,
            },
        )
        .map_err(|e| format!("archive transfer failed: {e}"))?;
        if size != manifest.size || hex::encode(hash.finalize()) != manifest.sha256 {
            return Err("archive size or SHA-256 mismatch".into());
        }
        file.sync_all().map_err(|e| e.to_string())?;
        drop(file);
        fs::write(directory.join("manifest.json"), &bytes).map_err(|e| e.to_string())?;
        fs::write(directory.join("manifest.sig"), &signature).map_err(|e| e.to_string())?;
        let final_path = directory.join(ARCHIVE);
        fs::rename(&partial, &final_path).map_err(|e| e.to_string())?;
        Ok(final_path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&partial);
        let _ = fs::remove_file(directory.join("manifest.json"));
        let _ = fs::remove_file(directory.join("manifest.sig"));
        let _ = fs::remove_dir(directory);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_https_release_cdn_can_receive_a_redirect() {
        assert!(release_asset_host(
            &Url::parse("https://release-assets.githubusercontent.com/example?token=test").unwrap()
        ));
        for address in [
            "http://release-assets.githubusercontent.com/example",
            "https://release-assets.githubusercontent.com.example.net/example",
            "https://release-assets.githubusercontent.com:8443/example",
            "https://user@release-assets.githubusercontent.com/example",
            "https://github.com/other/repo/releases/download/v1/a.tar.gz",
        ] {
            assert!(
                !release_asset_host(&Url::parse(address).unwrap()),
                "{address}"
            );
        }
    }
}
