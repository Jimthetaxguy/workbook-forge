//! Package ZIP read/write and path/bytes publish helpers.
use super::{
    MAX_CENTRAL_DIRECTORY, MAX_COMPRESSED, MAX_ENTRIES, MAX_PACKAGE, MAX_XML, Result, TEMP_ID,
    XlsxError, check_xml_part, err,
};
use std::collections::BTreeMap;
use std::fs::{self, OpenOptions};
use std::io::{Cursor, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::Ordering;
use zip::{ZipArchive, ZipWriter, write::SimpleFileOptions};

#[derive(Clone)]
pub(super) struct Package {
    pub(super) parts: BTreeMap<String, Vec<u8>>,
}
impl Package {
    pub(super) fn read(path: &Path) -> Result<Self> {
        Self::from_bytes(&Self::read_bytes(path)?)
    }
    /// The package bytes behind `path`, after the extension and size checks,
    /// so a caller can fingerprint exactly what it decodes.
    pub(super) fn read_bytes(path: &Path) -> Result<Vec<u8>> {
        if path
            .extension()
            .and_then(|s| s.to_str())
            .is_none_or(|s| !s.eq_ignore_ascii_case("xlsx"))
        {
            return Err(err("only .xlsx packages are supported"));
        }
        if fs::metadata(path)?.len() > MAX_COMPRESSED as u64 {
            return Err(err("compressed package exceeds 130 MiB"));
        }
        Ok(fs::read(path)?)
    }
    pub(super) fn from_bytes(bytes: &[u8]) -> Result<Self> {
        if bytes.len() > MAX_COMPRESSED {
            return Err(err("compressed package exceeds 130 MiB"));
        }
        let offset = (bytes.len().saturating_sub(65557)..bytes.len().saturating_sub(21))
            .rev()
            .find(|i| bytes.get(*i..*i + 4) == Some(b"PK\x05\x06"))
            .ok_or_else(|| err("ZIP end record missing"))?;
        let u16at = |i| u16::from_le_bytes([bytes[offset + i], bytes[offset + i + 1]]);
        let u32at = |i| u32::from_le_bytes(bytes[offset + i..offset + i + 4].try_into().unwrap());
        // `>` matches Python: a directory of exactly 32 MiB is still accepted.
        if u32at(12) as usize > MAX_CENTRAL_DIRECTORY {
            return Err(err("ZIP directory exceeds size limit"));
        }
        if u16at(4) != 0
            || u16at(6) != 0
            || u16at(8) != u16at(10)
            || usize::from(u16at(10)) > MAX_ENTRIES
            || u32at(16) == u32::MAX
        {
            return Err(err("ZIP directory exceeds bounded single-volume profile"));
        }
        if offset + 22 + usize::from(u16at(20)) != bytes.len() {
            return Err(err("invalid ZIP trailing data"));
        }
        let mut cursor = u32at(16) as usize;
        let directory_end = cursor
            .checked_add(u32at(12) as usize)
            .ok_or_else(|| err("invalid ZIP directory bounds"))?;
        if directory_end != offset {
            return Err(err("unsupported ZIP directory layout"));
        }
        let mut records = 0;
        while cursor < directory_end {
            if cursor + 46 > directory_end || bytes.get(cursor..cursor + 4) != Some(b"PK\x01\x02") {
                return Err(err("invalid ZIP directory record"));
            }
            let len16 =
                |at| u16::from_le_bytes([bytes[cursor + at], bytes[cursor + at + 1]]) as usize;
            cursor += 46 + len16(28) + len16(30) + len16(32);
            records += 1;
            if records > MAX_ENTRIES || cursor > directory_end {
                return Err(err("ZIP directory work limit"));
            }
        }
        if records != u16at(10) as usize {
            return Err(err("ZIP directory count mismatch"));
        }
        let mut archive = ZipArchive::new(Cursor::new(bytes)).map_err(|e| err(e.to_string()))?;
        if archive.len() > MAX_ENTRIES {
            return Err(err("too many ZIP parts"));
        }
        let mut parts = BTreeMap::new();
        let mut total = 0;
        for index in 0..archive.len() {
            let mut member = archive.by_index(index).map_err(|e| err(e.to_string()))?;
            let name = member.name().to_string();
            if name.starts_with('/')
                || name.contains('\\')
                || name.split('/').any(|p| matches!(p, ".." | "." | ""))
                || member.encrypted()
            {
                return Err(err("unsafe, encrypted, or directory ZIP entry"));
            }
            let is_xml = name.to_ascii_lowercase().ends_with(".xml")
                || name.to_ascii_lowercase().ends_with(".rels");
            let limit = if is_xml { MAX_XML } else { MAX_PACKAGE };
            if member.size() > limit as u64 || total as u64 + member.size() > MAX_PACKAGE as u64 {
                return Err(err("uncompressed package size limit"));
            }
            let mut data = Vec::new();
            member
                .by_ref()
                .take(limit as u64 + 1)
                .read_to_end(&mut data)?;
            if data.len() > limit || data.len() as u64 != member.size() {
                return Err(err("invalid ZIP part size"));
            }
            total += data.len();
            if total > MAX_PACKAGE {
                return Err(err("uncompressed package size limit"));
            }
            if is_xml {
                check_xml_part(&data)?;
            }
            if name.to_ascii_lowercase().contains("vbaproject") {
                return Err(err("VBA content is forbidden"));
            }
            if parts.insert(name, data).is_some() {
                return Err(err("duplicate ZIP part"));
            }
        }
        Ok(Self { parts })
    }
    pub(super) fn get(&self, part: &str) -> Result<&[u8]> {
        self.parts
            .get(part)
            .map(Vec::as_slice)
            .ok_or_else(|| err(format!("missing package part: {part}")))
    }
    pub(super) fn encode(&self) -> Result<Vec<u8>> {
        if self.parts.len() > MAX_ENTRIES
            || self.parts.values().map(Vec::len).sum::<usize>() > MAX_PACKAGE
        {
            return Err(err("output package limit"));
        }
        let mut writer = ZipWriter::new(Cursor::new(Vec::new()));
        for (name, data) in &self.parts {
            if (name.to_ascii_lowercase().ends_with(".xml")
                || name.to_ascii_lowercase().ends_with(".rels"))
                && data.len() > MAX_XML
            {
                return Err(err("XML output limit"));
            }
            writer
                .start_file(
                    name,
                    SimpleFileOptions::default()
                        .compression_method(zip::CompressionMethod::Deflated),
                )
                .map_err(|e| err(e.to_string()))?;
            writer.write_all(data)?;
        }
        let bytes = writer
            .finish()
            .map_err(|e| err(e.to_string()))?
            .into_inner();
        if bytes.len() > MAX_COMPRESSED {
            return Err(err("compressed output limit"));
        }
        Ok(bytes)
    }
}
/// Hard-link `staged` to `target`, which must not exist yet.
///
/// `fs::hard_link` is the atomic half of every writer's exists check. When
/// another writer won the race the refusal is the shared `output_exists`
/// message, never the OS text, and never a path.
pub fn link_new(staged: &Path, target: &Path) -> Result<()> {
    fs::hard_link(staged, target).map_err(|e| {
        if e.kind() == std::io::ErrorKind::AlreadyExists {
            err("output path already exists")
        } else {
            XlsxError::from(e)
        }
    })
}

pub(super) fn publish(package: &Package, path: &Path) -> Result<PathBuf> {
    if path
        .extension()
        .and_then(|s| s.to_str())
        .is_none_or(|s| !s.eq_ignore_ascii_case("xlsx"))
    {
        return Err(err("output must end in .xlsx"));
    }
    if path.exists() {
        return Err(err("output path already exists"));
    }
    let bytes = encode_checked(package)?;
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)?;
    let temporary = parent.join(format!(
        ".workbook-forge-{}-{}.tmp",
        std::process::id(),
        TEMP_ID.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temporary)?;
    let result = (|| {
        file.write_all(&bytes)?;
        file.sync_all()?;
        link_new(&temporary, path)?;
        Ok(path.to_path_buf())
    })();
    drop(file);
    let _ = fs::remove_file(temporary);
    result
}

pub(super) fn encode_checked(package: &Package) -> Result<Vec<u8>> {
    let bytes = package.encode()?;
    Package::from_bytes(&bytes)?;
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// ZIP end-of-central-directory record (APPNOTE 4.3.16) with no comment.
    /// Only the central-directory size field is set; the directory bytes are
    /// not included, so the check does not need a multi-megabyte archive.
    fn end_of_central_directory(directory_size: u32) -> Vec<u8> {
        let mut record = vec![0u8; 22];
        record[..4].copy_from_slice(b"PK\x05\x06");
        record[12..16].copy_from_slice(&directory_size.to_le_bytes());
        record
    }

    #[test]
    fn central_directory_over_32_mib_is_a_package_limit() {
        // One byte over Python's MAX_CENTRAL_DIRECTORY_BYTES (32 MiB), and
        // still under the 256 MiB XML part cap.
        const LIMIT: u32 = 32 * 1024 * 1024;
        let over_limit = LIMIT + 1;

        let error = match Package::from_bytes(&end_of_central_directory(over_limit)) {
            Err(error) => error,
            Ok(_) => panic!("a central directory of {over_limit} bytes was accepted"),
        };
        assert_eq!(
            error.code(),
            "package_limit",
            "a central directory of {over_limit} bytes must be refused as package_limit, got {error}"
        );

        // Exactly 32 MiB stays inside the cap (`>`, matching Python). The
        // crafted record then fails a later layout check, which is not a
        // size-limit refusal.
        let at_limit = match Package::from_bytes(&end_of_central_directory(LIMIT)) {
            Err(error) => error,
            Ok(_) => panic!("a central directory of exactly 32 MiB was accepted"),
        };
        assert!(
            !at_limit
                .to_string()
                .to_ascii_lowercase()
                .contains("size limit"),
            "exactly 32 MiB is inside the directory cap, got {at_limit}"
        );
    }
}
