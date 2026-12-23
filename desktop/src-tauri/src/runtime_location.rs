//! Where the Python runtime and the `datapyn` command of this installation are.

use std::{
    path::{Path, PathBuf},
    process::Command,
};

/// The Python of the repository in development.
#[cfg(debug_assertions)]
pub fn runtime_command() -> Result<Command, String> {
    let repo = std::env::var_os("DATAPYN_REPO_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("../..")
                .to_path_buf()
        });
    let python = std::env::var_os("DATAPYN_RUNTIME_PYTHON")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            repo.join(if cfg!(windows) {
                ".venv/Scripts/python.exe"
            } else {
                ".venv/bin/python"
            })
        });
    if !python.is_file() {
        return Err(format!(
            "Python environment not found at {}. Run uv sync --dev in the repository.",
            python.display()
        ));
    }
    let mut command = Command::new(python);
    command.args(["-u", "-m", "datapyn_runtime"]);
    command.current_dir(&repo);
    let mut paths = vec![repo.join("source")];
    if let Some(existing) = std::env::var_os("PYTHONPATH") {
        paths.extend(std::env::split_paths(&existing));
    }
    command.env(
        "PYTHONPATH",
        std::env::join_paths(paths).map_err(|error| error.to_string())?,
    );
    command.env("PYTHONUTF8", "1");
    Ok(command)
}

#[cfg(not(debug_assertions))]
pub fn runtime_command() -> Result<Command, String> {
    let folder = installation().ok_or("Desktop executable directory unavailable")?;
    let runtime = bundled_runtime(&folder)
        .ok_or("Bundled Python runtime is missing. Build with the sidecar bundle configuration.")?;
    let mut command = Command::new(runtime);
    command.env_remove("PYTHONHOME").env_remove("PYTHONPATH");
    command.env("PYTHONUTF8", "1");
    Ok(command)
}

/// The folder of the desktop app. On Windows the command is one level below.
fn installation() -> Option<PathBuf> {
    let executable = std::env::current_exe().ok()?;
    // A link in the PATH must lead here. Windows needs no such thing, and its
    // canonical paths have a prefix that other programs do not accept.
    #[cfg(unix)]
    let executable = executable.canonicalize().unwrap_or(executable);
    let folder = executable.parent()?;
    if cfg!(windows) && folder.file_name().is_some_and(|name| name == "bin") {
        return folder.parent().map(Path::to_path_buf);
    }
    Some(folder.to_path_buf())
}

/// Windows has the runtime unpacked, because a single file would unpack itself
/// at every start. Each version has its own folder, so an update never touches
/// the files of a server that an agent left open.
#[cfg_attr(debug_assertions, allow(dead_code))]
fn bundled_runtime(folder: &Path) -> Option<PathBuf> {
    let name = format!("datapyn-runtime{}", std::env::consts::EXE_SUFFIX);
    let unpacked = folder
        .join("datapyn-runtime")
        .join(env!("CARGO_PKG_VERSION"));
    [unpacked.join(&name), folder.join(&name)]
        .into_iter()
        .find(|path| path.is_file())
}

/// How a terminal or an AI agent starts the command line of this installation.
#[allow(dead_code)]
pub fn command_line() -> Option<Vec<String>> {
    // The files inside an AppImage only exist while it runs.
    #[cfg(target_os = "linux")]
    if let Some(image) = std::env::var_os("APPIMAGE") {
        let unpacks = std::env::var_os("APPIMAGE_EXTRACT_AND_RUN").is_some();
        return Some(image_command(image.into_string().ok()?, unpacks));
    }
    bundled_command(&installation()?).map(|path| vec![path])
}

/// An AppImage started without FUSE unpacks itself into a folder that the app
/// shares with every command. A command that ends must leave it there.
#[cfg(any(target_os = "linux", test))]
fn image_command(image: String, unpacks: bool) -> Vec<String> {
    let mut command = Vec::new();
    if unpacks {
        command.extend(
            ["/usr/bin/env", "APPIMAGE_EXTRACT_AND_RUN=1", "NO_CLEANUP=1"].map(String::from),
        );
    }
    command.extend([image, "--cli".into()]);
    command
}

fn bundled_command(folder: &Path) -> Option<String> {
    let name = format!("datapyn{}", std::env::consts::EXE_SUFFIX);
    [folder.join("bin").join(&name), folder.join(&name)]
        .into_iter()
        .find(|path| path.is_file())
        .and_then(|path| path.into_os_string().into_string().ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_app_image_is_started_the_way_the_app_was() {
        let image = || String::from("/apps/DataPyn Tauri.AppImage");
        assert_eq!(image_command(image(), false), [image().as_str(), "--cli"]);
        assert_eq!(
            image_command(image(), true).join(" "),
            "/usr/bin/env APPIMAGE_EXTRACT_AND_RUN=1 NO_CLEANUP=1 /apps/DataPyn Tauri.AppImage --cli"
        );
    }

    #[test]
    fn finds_the_runtime_of_this_version_and_the_command() {
        let folder = tempfile::tempdir().unwrap();
        let file = |parts: &[&str]| {
            let name = format!("{}{}", parts[parts.len() - 1], std::env::consts::EXE_SUFFIX);
            let path = parts[..parts.len() - 1]
                .iter()
                .fold(folder.path().to_path_buf(), |path, part| path.join(part))
                .join(name);
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(&path, "").unwrap();
            path
        };
        let command = || bundled_command(folder.path()).map(PathBuf::from);
        assert_eq!((bundled_runtime(folder.path()), command()), (None, None));
        let (single, beside) = (file(&["datapyn-runtime"]), file(&["datapyn"]));
        assert_eq!(bundled_runtime(folder.path()), Some(single));
        assert_eq!(command(), Some(beside));
        // Only Windows has room for both: there the single file has a suffix.
        #[cfg(windows)]
        {
            let (other, version) = ("0.0.1", env!("CARGO_PKG_VERSION"));
            file(&["datapyn-runtime", other, "datapyn-runtime"]);
            let unpacked = file(&["datapyn-runtime", version, "datapyn-runtime"]);
            let command_folder = file(&["bin", "datapyn"]);
            assert_eq!(bundled_runtime(folder.path()), Some(unpacked));
            assert_eq!(command(), Some(command_folder));
        }
    }
}
