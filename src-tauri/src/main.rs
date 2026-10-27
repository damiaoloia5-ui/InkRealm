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

impl Engine {
    fn start() -> Self {
        let mut executable = match std::env::current_exe() {
            Ok(path) => path.with_file_name("inkrealm-engine.exe"),
            Err(_) => return Self::failed("无法定位引擎目录"),
        };
        if cfg!(debug_assertions) {
            executable = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe");
        }
        let mut command = Command::new(executable);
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

#[tauri::command]
fn engine_session(window: tauri::Window, engine: State<'_, Engine>) -> Result<Session, String> {
    if window.label() != "main" {
        return Err("不允许的窗口".to_string());
    }
    engine.session.clone()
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
            app.manage(Engine::start());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![engine_session])
        .build(tauri::generate_context!())
        .expect("InkRealm desktop initialization failed");
    app.run(|app, event| {
        if let tauri::RunEvent::Exit = event {
            app.state::<Engine>().stop();
        }
    });
}
