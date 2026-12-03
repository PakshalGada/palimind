// Palimind — Tauri 2 Main Process
//
// Responsibilities:
//  1. Spawn the FastAPI / Uvicorn backend as a child process
//  2. Poll the backend until it's ready
//  3. Open the main WebView window pointing at http://127.0.0.1:<port>/ui
//  4. Register global shortcuts (platform-aware):
//       Ctrl/Cmd/Super+Shift+Space  → toggle main window (PaliSpace)
//       Ctrl/Cmd/Super+Shift+A      → quick ask
//  5. Clean up the backend on app exit

use std::fs::File;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager,
};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, ShortcutState};

mod computer_use;

// ── Python backend process holder ────────────────────────────────────────────

struct BackendProcess(Option<Child>);

impl Drop for BackendProcess {
    fn drop(&mut self) {
        if let Some(mut child) = self.0.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

// ── Python interpreter discovery ─────────────────────────────────────────────

fn find_python(project_root: &Path) -> String {
    let candidates = [
        project_root.join(".venv").join("bin").join("python"),
        project_root.join("venv").join("bin").join("python"),
        project_root
            .join(".venv")
            .join("Scripts")
            .join("python.exe"),
        project_root.join("venv").join("Scripts").join("python.exe"),
    ];
    let mut fallbacks: Vec<String> = candidates
        .iter()
        .filter(|p| p.exists())
        .map(|p| p.to_string_lossy().into_owned())
        .collect();
    // System interpreters — verified below for backend dependencies
    fallbacks.push("python3".to_string());
    fallbacks.push("python".to_string());

    for py in &fallbacks {
        let ok = Command::new(py)
            .args(["-c", "import fastapi, uvicorn"])
            .stdin(Stdio::null())
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false);
        if ok {
            return py.clone();
        }
        // Direct probe failed — retry through a login shell so the user's
        // profile (mise/rbenv-style version managers, venv activation, …)
        // is applied even when launched from a desktop entry.
        let ok_login = Command::new("sh")
            .args([
                "-lc",
                &format!("command -v {py} >/dev/null && {py} -c \"import fastapi, uvicorn\""),
            ])
            .stdin(Stdio::null())
            .output()
            .map(|o| o.status.success())
            .unwrap_or(false);
        if ok_login {
            return format!("sh|-lc|{}", py);
        }
        eprintln!(
            "[Palimind] Python '{}' missing backend deps, trying next…",
            py
        );
    }
    eprintln!("[Palimind] No Python with fastapi/uvicorn found — using 'python3' anyway.");
    "python3".to_string()
}

// ── Bundled backend discovery ────────────────────────────────────────────────

/// Locate the PyInstaller backend shipped in the app's resource directory.
/// Tauri's resource layout differs slightly per platform and bundle type, so
/// probe the known shapes instead of hard-coding one path.
fn find_bundled_backend(exe_dir: &Path) -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("PALIMIND_BUNDLED_BACKEND") {
        if !explicit.trim().is_empty() {
            return Some(PathBuf::from(explicit));
        }
    }

    let mut roots = vec![
        exe_dir.join("resources").join("backend"),
        exe_dir.join("backend"),
    ];
    if let Some(parent) = exe_dir.parent() {
        roots.push(
            parent
                .join("lib")
                .join("palimind")
                .join("resources")
                .join("backend"),
        );
        roots.push(
            parent
                .join("lib")
                .join("Palimind")
                .join("resources")
                .join("backend"),
        );
        roots.push(
            parent
                .join("lib")
                .join("com.palimind.app")
                .join("resources")
                .join("backend"),
        );
        roots.push(parent.join("lib").join("palimind").join("backend"));
        roots.push(parent.join("lib").join("com.palimind.app").join("backend"));
        roots.push(parent.join("resources").join("backend"));
        roots.push(parent.join("Resources").join("resources").join("backend"));
        roots.push(parent.join("Resources").join("backend"));
    }

    for root in roots {
        for name in ["palimind-server", "palimind-server.exe"] {
            let direct = root.join(name);
            if direct.is_file() {
                return Some(direct);
            }
            let nested = root.join("palimind-server").join(name);
            if nested.is_file() {
                return Some(nested);
            }
        }
    }
    None
}

// ── Backend health-check polling ─────────────────────────────────────────────

fn wait_for_backend(url: &str, max_attempts: u32) -> bool {
    for _ in 0..max_attempts {
        if let Ok(resp) = ureq::get(url).call() {
            let status = resp.status();
            if status < 500 {
                return true;
            }
        }
        thread::sleep(Duration::from_millis(250));
    }
    false
}

// ── App entry-point ──────────────────────────────────────────────────────────

fn main() {
    // Work around a WebKitGTK/NVIDIA crash on hybrid-GPU systems: the web
    // process aborts while unloading libEGL_nvidia (with Mesa's libgallium in
    // the stack), which takes the window down ~2s after launch. Disabling the
    // GL-compositing and dmabuf paths keeps the webview on the safe path.
    std::env::set_var("WEBKIT_DISABLE_COMPOSITING_MODE", "1");
    std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");

    // The launcher (`pm ui --port`) passes the chosen backend port. Keep the
    // health poll and spawned backend in sync with it instead of hard-coding
    // 8000 (which made `pm ui --port` unusable).
    let api_port = std::env::var("PALIMIND_API_PORT")
        .ok()
        .and_then(|value| value.parse::<u16>().ok())
        .or_else(|| {
            std::env::var("PALIMIND_API_URL").ok().and_then(|url| {
                url.rsplit(':')
                    .next()
                    .and_then(|port| port.trim_end_matches('/').parse::<u16>().ok())
            })
        })
        .unwrap_or(8000);
    let api_base = format!("http://127.0.0.1:{api_port}");

    // Determine project root (the repo checkout that contains packages/backend)
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|p| p.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from("."));

    // Walk up until we find the backend package to locate actual project root
    let mut root = exe_dir.clone();
    for _ in 0..8 {
        if root
            .join("packages")
            .join("backend")
            .join("palimind")
            .exists()
        {
            break;
        }
        if let Some(parent) = root.parent() {
            root = parent.to_path_buf();
        }
    }
    let project_root = root;
    // The Python package lives in packages/backend; running `python -m` from
    // there puts `palimind` on sys.path without requiring an install.
    // Packaged builds can point at a bundled backend with
    // PALIMIND_BACKEND_ROOT instead of a repo checkout.
    let mut backend_root = project_root.join("packages").join("backend");
    if !backend_root.join("palimind").exists() {
        if let Ok(explicit) = std::env::var("PALIMIND_BACKEND_ROOT") {
            if !explicit.trim().is_empty() {
                backend_root = PathBuf::from(explicit);
            }
        }
    }
    if !backend_root.join("palimind").exists() {
        eprintln!(
            "[Palimind] Backend package not found at {}. Set PALIMIND_BACKEND_ROOT \
             to the packages/backend directory (or install the backend into the \
             active Python environment).",
            backend_root.display()
        );
    }

    // Check if FastAPI is already running (e.g. started by beforeDevCommand)
    let server_already_up = ureq::get(&format!("{api_base}/health"))
        .call()
        .map(|r| r.status() < 500)
        .unwrap_or(false);

    let backend_process = if server_already_up {
        eprintln!("[Palimind] Backend already running, skipping spawn.");
        Arc::new(Mutex::new(BackendProcess(None)))
    } else {
        // Redirect stdout/stderr to a log file so backend crashes are
        // diagnosable; stdin from /dev/null so the child never gets EIO.
        let devnull_in = File::open("/dev/null")
            .ok()
            .map(Stdio::from)
            .unwrap_or_else(Stdio::null);
        let log_path = std::env::temp_dir().join("palimind-backend.log");
        let log_file = File::create(&log_path).ok();
        let log_out = log_file
            .as_ref()
            .and_then(|f| f.try_clone().ok())
            .map(Stdio::from)
            .unwrap_or_else(Stdio::null);
        let log_err = log_file.map(Stdio::from).unwrap_or_else(Stdio::null);
        eprintln!("[Palimind] Backend log: {}", log_path.display());

        let bundled_backend = find_bundled_backend(&exe_dir);
        let (mut backend_cmd, backend_dir) = if let Some(binary) = bundled_backend.as_ref() {
            eprintln!("[Palimind] Using bundled backend: {}", binary.display());
            let dir = binary
                .parent()
                .map(Path::to_path_buf)
                .unwrap_or_else(|| project_root.clone());
            let mut cmd = Command::new(binary);
            cmd.args(["--port", &api_port.to_string()]);
            cmd.env("PALIMIND_UI_DIR", dir.join("ui"));
            (cmd, dir)
        } else {
            let python_cmd = find_python(&project_root);
            eprintln!("[Palimind] Using Python: {}", python_cmd);
            eprintln!("[Palimind] Project root: {}", project_root.display());
            let cmd = if python_cmd.starts_with("sh|-lc|") {
                // Login-shell resolution marker: "sh|-lc|<python>"
                let inner = python_cmd.trim_start_matches("sh|-lc|");
                let mut cmd = Command::new("sh");
                cmd.args([
                    "-lc",
                    &format!("exec {} -m palimind.api_server --port {}", inner, api_port),
                ]);
                cmd
            } else {
                let mut cmd = Command::new(&python_cmd);
                cmd.args(["-m", "palimind.api_server", "--port", &api_port.to_string()]);
                cmd
            };
            (cmd, backend_root.clone())
        };
        let backend_child = backend_cmd
            .current_dir(&backend_dir)
            .env("PYTHONPATH", &backend_dir)
            // Must be in place before Python's first malloc: glibc otherwise
            // creates up to 8 arenas per core (64 MB each, never returned to
            // the OS) for this server's many threads.
            .env("MALLOC_ARENA_MAX", "4")
            .stdin(devnull_in)
            .stdout(log_out)
            .stderr(log_err)
            .spawn();

        // Wait for the server to be ready (up to ~30 s)
        eprintln!("[Palimind] Waiting for FastAPI backend on {}…", api_base);
        let ready = wait_for_backend(&format!("{api_base}/health"), 120);
        if ready {
            eprintln!("[Palimind] Backend is ready.");
        } else {
            eprintln!("[Palimind] Backend did not respond in time — continuing anyway.");
        }

        Arc::new(Mutex::new(BackendProcess(backend_child.ok())))
    };

    let backend_for_exit = Arc::clone(&backend_process);
    let backend_for_run = Arc::clone(&backend_process);

    // Platform-aware accelerator helper
    let is_mac = cfg!(target_os = "macos");
    let is_linux = cfg!(target_os = "linux");
    let space_hotkey = if is_mac {
        "Command+Shift+Space"
    } else if is_linux {
        "Super+Shift+Space"
    } else {
        "Ctrl+Shift+Space"
    };
    // Computer-use surfaces. The Stop accelerator is deliberately distinct
    // from the main-window toggle; it releases held input and cancels the run.
    let popup_hotkey = if is_mac {
        "Command+Shift+C"
    } else {
        "Super+Shift+C"
    };
    let ask_hotkey = if is_mac {
        "Command+Shift+A"
    } else if is_linux {
        "Super+Shift+A"
    } else {
        "Ctrl+Shift+A"
    };
    let stop_hotkey = if is_mac {
        "Command+Shift+Escape"
    } else {
        "Ctrl+Shift+Escape"
    };
    let api_base_for_hotkey = api_base.clone();

    let app = tauri::Builder::default()
        .manage(computer_use::ApiBase(api_base.clone()))
        .manage(backend_for_run)
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .setup(move |app| {
            let handle: AppHandle = app.handle().clone();

            // ── Microphone (Linux / WebKitGTK) ───────────────────────────
            // WebKitGTK disables media streams by default and denies every
            // permission request, which makes `getUserMedia` fail so the
            // in-app voice input can never record. Enable media capture and
            // grant permission requests for this window.
            #[cfg(target_os = "linux")]
            if let Some(win) = app.get_webview_window("main") {
                use webkit2gtk::{PermissionRequestExt, SettingsExt, WebViewExt};
                let _ = win.with_webview(|webview| {
                    let wv = webview.inner();
                    if let Some(settings) = wv.settings() {
                        settings.set_enable_media_stream(true);
                        settings.set_enable_mediasource(true);
                    }
                    wv.connect_permission_request(|_wv, req| {
                        req.allow();
                        true
                    });
                });
            }

            // ── Global shortcuts ─────────────────────────────────────────
            // Unregister any stale shortcuts from a previously crashed instance
            let _ = app.global_shortcut().unregister_all();

            let popup_base = api_base_for_hotkey.clone();
            let shortcut_result = app.global_shortcut().on_shortcuts(
                [space_hotkey, popup_hotkey, stop_hotkey, ask_hotkey],
                move |app, shortcut, event| {
                    if event.state() != ShortcutState::Pressed {
                        return;
                    }
                    match shortcut.key {
                        Code::Escape => computer_use::hotkey_stop(app),
                        Code::KeyC => {
                            let _ = computer_use::open_popup(app, &popup_base);
                        }
                        Code::Space => {
                            if let Some(win) = app.get_webview_window("main") {
                                if win.is_visible().unwrap_or(false) {
                                    let _ = win.hide();
                                } else {
                                    let _ = win.show();
                                    let _ = win.set_focus();
                                }
                            }
                        }
                        Code::KeyA => {
                            if let Some(win) = app.get_webview_window("main") {
                                let _ = win.show();
                                let _ = win.set_focus();
                            }
                            let _ = app.emit("palimind:quick-ask", ());
                        }
                        _ => {}
                    }
                },
            );
            if let Err(e) = shortcut_result {
                eprintln!("[Palimind] Global shortcut registration failed (non-fatal): {e}");
            }

            // ── Tray icon menu (works on all platforms including Wayland) ──
            let tray_h = handle.clone();
            let tray_base = api_base_for_hotkey.clone();
            let open_item = MenuItem::with_id(app, "open", "Open Palimind", true, None::<&str>)?;
            let ask_item = MenuItem::with_id(app, "ask", "Quick ask", true, None::<&str>)?;
            // Desktop control is a Linux-only product surface. Keep the tray
            // entries visible but disabled elsewhere so the menu shape stays
            // predictable without offering a command that cannot work.
            let desktop_control = cfg!(target_os = "linux");
            let computer_item = MenuItem::with_id(
                app,
                "computer",
                "Computer Use",
                desktop_control,
                None::<&str>,
            )?;
            let stop_item = MenuItem::with_id(
                app,
                "stop-desktop",
                "Stop desktop control",
                desktop_control,
                None::<&str>,
            )?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &open_item,
                    &ask_item,
                    &computer_item,
                    &stop_item,
                    &quit_item,
                ],
            )?;

            TrayIconBuilder::new()
                .menu(&menu)
                .on_menu_event(move |app, event| match event.id().as_ref() {
                    "open" => {
                        if let Some(win) = tray_h.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                    "ask" => {
                        if let Some(win) = tray_h.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                        let _ = tray_h.emit("palimind:quick-ask", ());
                    }
                    "computer" => {
                        let _ = computer_use::open_popup(app, &tray_base);
                    }
                    "stop-desktop" => {
                        computer_use::stop_desktop_control(app, &tray_base);
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            computer_use::open_computer_use,
            computer_use::hide_computer_use,
            computer_use::show_region_overlay,
            computer_use::hide_region_overlay,
            computer_use::focus_main_window,
            computer_use::stop_computer_use,
            computer_use::show_ghost_cursor,
            computer_use::hide_ghost_cursor,
        ])
        .on_window_event(move |window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if window.label() == "main" {
                    // The previous `drop(guard)` only released the mutex; it
                    // never killed the child, so the backend could outlive the
                    // window. Take the process and stop it.
                    if let Ok(mut guard) = backend_for_exit.lock() {
                        if let Some(mut child) = guard.0.take() {
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building Palimind");

    app.run(move |app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            // Some exit paths (tray Quit, OS shutdown) never destroy the main
            // window, so clean up the backend here as well instead of relying
            // on destructors during process teardown.
            if let Some(state) = app_handle.try_state::<Arc<Mutex<BackendProcess>>>() {
                if let Ok(mut guard) = state.lock() {
                    if let Some(mut child) = guard.0.take() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        }
    });
}
