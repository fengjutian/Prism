use std::{
    io::{self, Write},
    path::Path,
};

pub fn atomic_write(path: &Path, data: &[u8]) -> io::Result<()> {
    let parent = path.parent().ok_or(io::ErrorKind::InvalidInput)?;
    if let Ok(meta) = path.symlink_metadata() {
        if !meta.is_file() || meta.permissions().readonly() {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
    }
    let mut temp = tempfile::NamedTempFile::new_in(parent)?;
    temp.write_all(data)?;
    temp.as_file().sync_all()?;
    temp.persist(path).map_err(|e| e.error)?;
    Ok(())
}
#[test]
fn replaces_only_regular_files() {
    let dir = tempfile::tempdir().unwrap();
    let target = dir.path().join("report.docx");
    atomic_write(&target, b"old").unwrap();
    atomic_write(&target, b"new").unwrap();
    assert_eq!(std::fs::read(&target).unwrap(), b"new");
    assert!(atomic_write(dir.path(), b"bad").is_err());
    assert_eq!(dir.path().read_dir().unwrap().count(), 1);
}
