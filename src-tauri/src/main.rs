#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::{
    io::{BufRead, BufReader},
    process::{Child, Command, Stdio},
    sync::{mpsc, Mutex},
    time::Duration,
};
use tauri::{Manager, State};

#[derive(Clone, Deserialize, Serialize)]
struct Session {
    url: String,
    token: String,
}

struct Engine {
    child: Mutex<Option<Child>>,
    session: Result<Session, String>,
}

struct DesktopEngine(Mutex<Engine>);

impl Engine {
    fn start() -> Self {
        let directory = match data_directory(std::env::args_os().skip(1)) {
            Ok(path) => path,
            Err(message) => return Self::failed(message),
        };
        Self::start_in(directory)
    }

    fn start_in(directory: Option<std::path::PathBuf>) -> Self {
        let mut executable = match std::env::current_exe() {
            Ok(path) => path.with_file_name("inkrealm-engine.exe"),
            Err(_) => return Self::failed("无法定位引擎目录"),
        };
        if cfg!(debug_assertions) {
            executable = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe");
        }
        let mut command = Command::new(executable);
        if let Ok(path) = std::env::current_exe() {
            let temp = path.with_file_name("UserData").join("Temp");
            if std::fs::create_dir_all(&temp).is_err() {
                return Self::failed("软件文件夹无法写入，请将整个文件夹移到你可写入的位置");
            }
            command.env("TEMP", &temp).env("TMP", &temp);
        }
        if let Some(path) = directory {
            command.arg("--data-dir").arg(path);
        }
        command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(_) => return Self::failed("本地引擎未能启动，请检查安装完整性"),
        };
        let stdout = child.stdout.take().expect("piped stdout");
        let (sender, receiver) = mpsc::channel();
        std::thread::spawn(move || {
            let mut line = String::new();
            let result = BufReader::new(stdout)
                .read_line(&mut line)
                .map_err(|_| "无法读取启动状态".to_string())
                .and_then(|_| {
                    serde_json::from_str::<Session>(&line).map_err(|_| "引擎握手无效".to_string())
                });
            let _ = sender.send(result);
        });
        let session = receiver
            .recv_timeout(Duration::from_secs(30))
            .unwrap_or(Err("本地引擎启动超时，请重启应用".to_string()))
            .and_then(|session| {
                let port = session
                    .url
                    .strip_prefix("http://127.0.0.1:")
                    .and_then(|s| s.parse::<u16>().ok());
                if port.is_some_and(|p| p > 0) && session.token.len() >= 32 {
                    Ok(session)
                } else {
                    Err("引擎会话地址无效".to_string())
                }
            });
        Self {
            child: Mutex::new(Some(child)),
            session,
        }
    }

    fn failed(message: &str) -> Self {
        Self {
            child: Mutex::new(None),
            session: Err(message.to_string()),
        }
    }

    fn stop(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut child) = guard.take() {
                // Closing the pipe stops Python even when the shell itself is killed.
                drop(child.stdin.take());
                for _ in 0..30 {
                    if matches!(child.try_wait(), Ok(Some(_))) {
                        return;
                    }
                    std::thread::sleep(Duration::from_millis(100));
                }
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

fn data_directory(
    mut args: impl Iterator<Item = std::ffi::OsString>,
) -> Result<Option<std::path::PathBuf>, &'static str> {
    let Some(flag) = args.next() else {
        return Ok(None);
    };
    if flag != "--data-dir" {
        return Err("不支持的启动参数，请使用 --data-dir 加完整工作区路径");
    }
    let path = args
        .next()
        .map(std::path::PathBuf::from)
        .ok_or("缺少工作区路径")?;
    if !path.is_absolute() || args.next().is_some() {
        return Err("工作区需要完整绝对路径，且只能指定一次");
    }
    if !path.join("formal-library/library.sqlite3").is_file() && !path.join("vault.json").is_file()
    {
        return Err("指定目录没有已恢复的正式资料库");
    }
    if [
        "WORKSPACE_RESTORE_INCOMPLETE",
        "WORKSPACE_BACKUP_INCOMPLETE",
        "WORKSPACE_COMPLETE",
    ]
    .iter()
    .any(|marker| path.join(marker).exists())
    {
        return Err("指定目录是备份包或尚未完成恢复，不能打开");
    }
    Ok(Some(path))
}

#[cfg(test)]
mod tests {
    use super::data_directory;
    use std::{
        ffi::OsString,
        fs,
        time::{SystemTime, UNIX_EPOCH},
    };

    #[test]
    fn restored_workspace_requires_explicit_complete_directory() {
        assert!(data_directory(Vec::<OsString>::new().into_iter())
            .unwrap()
            .is_none());
        assert!(
            data_directory(["--data-dir", "relative"].map(OsString::from).into_iter()).is_err()
        );
        let root = std::env::temp_dir().join(format!(
            "inkrealm-restored-测试-{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(root.join("formal-library")).unwrap();
        fs::write(root.join("formal-library/library.sqlite3"), b"fixture").unwrap();
        let args = || [OsString::from("--data-dir"), root.clone().into_os_string()].into_iter();
        assert_eq!(data_directory(args()).unwrap(), Some(root.clone()));
        for marker in [
            "WORKSPACE_RESTORE_INCOMPLETE",
            "WORKSPACE_BACKUP_INCOMPLETE",
            "WORKSPACE_COMPLETE",
        ] {
            fs::write(root.join(marker), b"fixture").unwrap();
            assert!(data_directory(args()).is_err());
            fs::remove_file(root.join(marker)).unwrap();
        }
        fs::remove_file(root.join("formal-library/library.sqlite3")).unwrap();
        fs::remove_dir(root.join("formal-library")).unwrap();
        fs::remove_dir(root).unwrap();
    }
}

#[tauri::command]
fn engine_session(
    window: tauri::Window,
    engine: State<'_, DesktopEngine>,
) -> Result<Session, String> {
    if window.label() != "main" {
        return Err("不允许的窗口".to_string());
    }
    engine
        .0
        .lock()
        .map_err(|_| "暂时无法读取书房状态")?
        .session
        .clone()
}

fn portable_workspace(path: &std::path::Path) -> Result<std::path::PathBuf, String> {
    let base = std::env::current_exe()
        .map_err(|_| "无法定位软件文件夹")?
        .with_file_name("UserData")
        .canonicalize()
        .map_err(|_| "无法读取资料文件夹")?;
    let path = path.canonicalize().map_err(|_| "资料文件夹不存在")?;
    if !path.starts_with(&base) || !path.join("vault.json").is_file() {
        return Err("只能打开当前软件 UserData 文件夹里的加密书房".into());
    }
    data_directory(
        [
            std::ffi::OsString::from("--data-dir"),
            path.clone().into_os_string(),
        ]
        .into_iter(),
    )
    .map_err(str::to_string)?;
    if path.join("MIGRATION_INCOMPLETE").exists() {
        return Err("资料迁移尚未完成".into());
    }
    Ok(path)
}

#[tauri::command]
fn workspace_choices(window: tauri::Window) -> Result<Vec<String>, String> {
    if window.label() != "main" {
        return Err("不允许的窗口".into());
    }
    let base = std::env::current_exe()
        .map_err(|_| "无法定位软件文件夹")?
        .with_file_name("UserData");
    let mut paths = vec![base.join("workspace")];
    if let Ok(entries) = std::fs::read_dir(base.join("Restored")) {
        paths.extend(entries.filter_map(Result::ok).map(|entry| entry.path()));
    }
    Ok(paths
        .into_iter()
        .filter_map(|path| portable_workspace(&path).ok())
        .map(|path| path.to_string_lossy().into_owned())
        .collect())
}

#[tauri::command]
async fn open_workspace(
    window: tauri::Window,
    engine: State<'_, DesktopEngine>,
    path: String,
) -> Result<(), String> {
    if window.label() != "main" {
        return Err("不允许的窗口".into());
    }
    let path = portable_workspace(std::path::Path::new(&path))?;
    let mut guard = engine.0.lock().map_err(|_| "暂时无法切换书房")?;
    guard.stop();
    *guard = Engine::start_in(Some(path));
    guard.session.clone().map(|_| ())
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .setup(|app| {
            app.manage(DesktopEngine(Mutex::new(Engine::start())));
            let data = std::env::current_exe()?
                .with_file_name("UserData")
                .join("WebView");
            std::fs::create_dir_all(&data)?;
            tauri::WebviewWindowBuilder::from_config(app.handle(), &app.config().app.windows[0])?
                .data_directory(data)
                .incognito(true)
                .on_download(|_, _| false)
                .build()?;
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            engine_session,
            workspace_choices,
            open_workspace
        ])
        .build(tauri::generate_context!())
        .expect("InkRealm desktop initialization failed");
    app.run(|app, event| {
        if let tauri::RunEvent::Exit = event {
            if let Ok(engine) = app.state::<DesktopEngine>().0.lock() {
                engine.stop();
            }
        }
    });
}
