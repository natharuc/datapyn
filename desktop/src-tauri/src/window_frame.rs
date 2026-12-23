//! On Windows the main window has no native title bar: the page paints it in the header.
//! What belongs to the system stays with the system. This transparent child window covers the
//! minimize, maximize and close buttons and answers the hit test for them, which is what opens
//! the snap layouts of Windows 11. The buttons also keep working while the page is busy.

use serde::{Deserialize, Serialize};
use tauri::{ipc::Channel, WebviewWindow};

/// Tells the page that the title bar is its own. Without it the native one is in place.
#[cfg(windows)]
pub const PAGE_SCRIPT: &str = "Object.defineProperty(window,'__DATAPYN_TITLE_BAR__',{value:true});";

#[derive(Clone, Copy, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum TitleBarButton {
    Minimize,
    Maximize,
    Close,
}

/// What the page needs to paint the buttons.
#[derive(Clone, Copy, Debug, PartialEq, Serialize)]
pub struct TitleBarState {
    hovered: Option<TitleBarButton>,
    pressed: bool,
    maximized: bool,
    active: bool,
}

/// Where the page painted the buttons, in physical pixels from the top right corner.
#[derive(Clone, Copy, Debug, Default, PartialEq, Deserialize)]
pub struct TitleBarArea {
    right: i32,
    top: i32,
    width: i32,
    height: i32,
}

#[tauri::command]
pub fn title_bar_controls(
    window: WebviewWindow,
    area: TitleBarArea,
    page: Channel<TitleBarState>,
) -> Result<(), String> {
    crate::require_local_window(&window, &["main"])?;
    #[cfg(windows)]
    native::connect(&window, area, page)?;
    #[cfg(not(windows))]
    let _ = (area, page);
    Ok(())
}

/// Assistive technology presses the painted button instead of the child window.
#[tauri::command]
pub fn title_bar_press(window: WebviewWindow, button: TitleBarButton) -> Result<(), String> {
    crate::require_local_window(&window, &["main"])?;
    #[cfg(windows)]
    native::press(&window, button)?;
    #[cfg(not(windows))]
    let _ = button;
    Ok(())
}

#[cfg(windows)]
pub use native::{attach, paint};

#[cfg(windows)]
mod native {
    use super::{TitleBarArea, TitleBarButton, TitleBarState};
    use std::{
        ptr::{null, null_mut},
        sync::{Mutex, MutexGuard, PoisonError},
    };
    use tauri::{ipc::Channel, WebviewWindow};
    use windows_sys::{
        w,
        Win32::{
            Foundation::{HWND, LPARAM, LRESULT, RECT, WPARAM},
            Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR},
            System::LibraryLoader::GetModuleHandleW,
            UI::{
                Input::KeyboardAndMouse::{
                    TrackMouseEvent, TME_LEAVE, TME_NONCLIENT, TRACKMOUSEEVENT,
                },
                Shell::{DefSubclassProc, RemoveWindowSubclass, SetWindowSubclass},
                WindowsAndMessaging::{
                    CreateWindowExW, DefWindowProcW, EnableMenuItem, FindWindowExW, GetClientRect,
                    GetForegroundWindow, GetParent, GetSystemMenu, GetWindowPlacement,
                    GetWindowRect, IsIconic, IsZoomed, PostMessageW, RegisterClassExW,
                    SetWindowPos, TrackPopupMenu, HTCLOSE, HTMAXBUTTON, HTMINBUTTON, MF_ENABLED,
                    MF_GRAYED, MINMAXINFO, SC_CLOSE, SC_MAXIMIZE, SC_MINIMIZE, SC_MOVE, SC_RESTORE,
                    SC_SIZE, SIZE_MAXIMIZED, SIZE_MINIMIZED, SWP_FRAMECHANGED, SWP_HIDEWINDOW,
                    SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOOWNERZORDER, SWP_NOSIZE, SWP_NOZORDER,
                    SWP_SHOWWINDOW, TPM_RETURNCMD, TPM_RIGHTBUTTON, WINDOWPLACEMENT,
                    WM_GETMINMAXINFO, WM_MOVE, WM_NCACTIVATE, WM_NCDESTROY, WM_NCHITTEST,
                    WM_NCLBUTTONDBLCLK, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCMOUSELEAVE,
                    WM_NCMOUSEMOVE, WM_NCRBUTTONDBLCLK, WM_NCRBUTTONDOWN, WM_NCRBUTTONUP, WM_SIZE,
                    WM_SYSCOMMAND, WNDCLASSEXW, WS_CHILD, WS_CLIPSIBLINGS,
                },
            },
        },
    };

    const CLASS: windows_sys::core::PCWSTR = w!("DATAPYN_TITLE_BAR_CONTROLS");
    // Tauri creates it for windows without a native title bar.
    const RESIZE_BORDER: windows_sys::core::PCWSTR = w!("TAURI_DRAG_RESIZE_BORDERS");
    const FRAME: usize = 0x4454_5059;
    // COLORREF stores blue, green and red: this is #3369ff, the brand of theme.css.
    const BRAND: u32 = 0x00ff_6933;
    const ON_BRAND: u32 = 0x00ff_ffff;

    struct TitleBar {
        // The handle as an address: a raw pointer cannot be shared between threads.
        controls: isize,
        area: TitleBarArea,
        state: TitleBarState,
        page: Option<Channel<TitleBarState>>,
    }

    /// There is one main window per process.
    static TITLE_BAR: Mutex<TitleBar> = Mutex::new(TitleBar {
        controls: 0,
        area: TitleBarArea {
            right: 0,
            top: 0,
            width: 0,
            height: 0,
        },
        state: TitleBarState {
            hovered: None,
            pressed: false,
            maximized: false,
            active: false,
        },
        page: None,
    });

    fn title_bar() -> MutexGuard<'static, TitleBar> {
        TITLE_BAR.lock().unwrap_or_else(PoisonError::into_inner)
    }

    impl TitleBarButton {
        /// The three buttons divide the area equally, in the order Windows uses.
        pub(super) fn at(x: i32, width: i32) -> Self {
            match x.saturating_mul(3) / width.max(1) {
                i32::MIN..=0 => Self::Minimize,
                1 => Self::Maximize,
                _ => Self::Close,
            }
        }

        pub(super) fn hit_test(self) -> u32 {
            match self {
                Self::Minimize => HTMINBUTTON,
                Self::Maximize => HTMAXBUTTON,
                Self::Close => HTCLOSE,
            }
        }

        pub(super) fn from_hit_test(value: usize) -> Option<Self> {
            [Self::Minimize, Self::Maximize, Self::Close]
                .into_iter()
                .find(|button| button.hit_test() as usize == value)
        }
    }

    /// Hides the native title bar behind the page. Runs once, on the thread of the window.
    pub fn attach(window: &WebviewWindow) -> Result<(), String> {
        let frame = window.hwnd().map_err(|error| error.to_string())?.0;
        // SAFETY: the window belongs to this thread and outlives its child and its subclass.
        unsafe {
            let instance = GetModuleHandleW(null());
            RegisterClassExW(&WNDCLASSEXW {
                cbSize: size_of::<WNDCLASSEXW>() as u32,
                lpfnWndProc: Some(controls_proc),
                hInstance: instance,
                lpszClassName: CLASS,
                ..Default::default()
            });
            // Never painted: the buttons of the page show through.
            let controls = CreateWindowExW(
                0,
                CLASS,
                null(),
                WS_CHILD | WS_CLIPSIBLINGS,
                0,
                0,
                0,
                0,
                frame,
                null_mut(),
                instance,
                null(),
            );
            if controls.is_null() || SetWindowSubclass(frame, Some(frame_proc), FRAME, 0) == 0 {
                return Err(std::io::Error::last_os_error().to_string());
            }
            title_bar().controls = controls as isize;
            // A hidden window keeps the measures of the native title bar it was created with:
            // restoring the saved size would add its height again on every start.
            SetWindowPos(
                frame,
                null_mut(),
                0,
                0,
                0,
                0,
                SWP_FRAMECHANGED | SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER,
            );
        }
        Ok(())
    }

    pub fn connect(
        window: &WebviewWindow,
        area: TitleBarArea,
        page: Channel<TitleBarState>,
    ) -> Result<(), String> {
        let frame = window.hwnd().map_err(|error| error.to_string())?.0;
        {
            let mut bar = title_bar();
            bar.area = area;
            bar.page = Some(page);
            // SAFETY: both calls only read the state of a window of this process.
            bar.state.maximized = unsafe { IsZoomed(frame) } != 0;
            bar.state.active = unsafe { GetForegroundWindow() } == frame;
        }
        let frame = frame as isize;
        window
            .run_on_main_thread(move || place(frame as HWND))
            .map_err(|error| error.to_string())?;
        tauri::async_runtime::spawn(async { deliver() });
        Ok(())
    }

    pub fn press(window: &WebviewWindow, button: TitleBarButton) -> Result<(), String> {
        run(window.hwnd().map_err(|error| error.to_string())?.0, button);
        Ok(())
    }

    /// Floating panels keep the native title bar, in the color of the brand. Windows 10 ignores it.
    pub fn paint(window: &WebviewWindow) {
        let Ok(frame) = window.hwnd() else { return };
        for (attribute, color) in [(DWMWA_CAPTION_COLOR, BRAND), (DWMWA_TEXT_COLOR, ON_BRAND)] {
            // SAFETY: the attribute takes a COLORREF, which outlives the call.
            unsafe {
                DwmSetWindowAttribute(
                    frame.0,
                    attribute as u32,
                    std::ptr::from_ref(&color).cast(),
                    size_of::<u32>() as u32,
                );
            }
        }
    }

    /// The same commands of the native buttons, so closing still asks about unsaved analyses.
    fn run(frame: HWND, button: TitleBarButton) {
        // SAFETY: a posted message holds no reference to this call.
        unsafe {
            let command = match button {
                TitleBarButton::Minimize => SC_MINIMIZE,
                TitleBarButton::Maximize if IsZoomed(frame) != 0 => SC_RESTORE,
                TitleBarButton::Maximize => SC_MAXIMIZE,
                TitleBarButton::Close => SC_CLOSE,
            };
            PostMessageW(frame, WM_SYSCOMMAND, command as WPARAM, 0);
        }
    }

    /// The menu of the window, as on the rest of the title bar.
    unsafe fn open_menu(frame: HWND, point: LPARAM) {
        let menu = GetSystemMenu(frame, 0);
        let maximized = IsZoomed(frame) != 0;
        for (command, enabled) in [
            (SC_RESTORE, maximized),
            (SC_MOVE, !maximized),
            (SC_SIZE, !maximized),
            (SC_MAXIMIZE, !maximized),
        ] {
            EnableMenuItem(menu, command, if enabled { MF_ENABLED } else { MF_GRAYED });
        }
        let command = TrackPopupMenu(
            menu,
            TPM_RETURNCMD | TPM_RIGHTBUTTON,
            horizontal(point),
            vertical(point),
            0,
            frame,
            null(),
        );
        if command != 0 {
            PostMessageW(frame, WM_SYSCOMMAND, command as WPARAM, 0);
        }
    }

    // Screen coordinates are signed: monitors on the left or above are negative.
    fn horizontal(point: LPARAM) -> i32 {
        i32::from(point as u16 as i16)
    }

    fn vertical(point: LPARAM) -> i32 {
        i32::from((point >> 16) as u16 as i16)
    }

    /// Keeps the child window over the painted buttons: above the web view, below the border
    /// that resizes the window from the top.
    fn place(frame: HWND) {
        let (controls, area) = {
            let bar = title_bar();
            (bar.controls as HWND, bar.area)
        };
        if controls.is_null() {
            return;
        }
        // SAFETY: both windows belong to this thread.
        unsafe {
            let mut client = RECT::default();
            GetClientRect(frame, &mut client);
            let border = FindWindowExW(frame, null_mut(), RESIZE_BORDER, null());
            let visible = if area.width > 0 {
                SWP_SHOWWINDOW
            } else {
                SWP_HIDEWINDOW
            };
            SetWindowPos(
                controls,
                // Without the border this is a null handle: the top of the order.
                border,
                client.right - area.right - area.width,
                area.top,
                area.width,
                area.height,
                visible | SWP_NOACTIVATE | SWP_NOOWNERZORDER,
            );
        }
    }

    fn update(change: impl FnOnce(&mut TitleBarState)) {
        let changed = {
            let mut bar = title_bar();
            let before = bar.state;
            change(&mut bar.state);
            bar.state != before
        };
        if changed {
            tauri::async_runtime::spawn(async { deliver() });
        }
    }

    /// Reads and sends under the lock, so the last message always carries the latest state.
    /// Never on the thread of the window: its procedures take the same lock.
    fn deliver() {
        let bar = title_bar();
        if let Some(page) = &bar.page {
            let _ = page.send(bar.state);
        }
    }

    unsafe extern "system" fn controls_proc(
        controls: HWND,
        message: u32,
        wparam: WPARAM,
        lparam: LPARAM,
    ) -> LRESULT {
        match message {
            WM_NCHITTEST => {
                let mut area = RECT::default();
                GetWindowRect(controls, &mut area);
                let x = horizontal(lparam) - area.left;
                return TitleBarButton::at(x, area.right - area.left).hit_test() as LRESULT;
            }
            WM_NCMOUSEMOVE => {
                let hovered = TitleBarButton::from_hit_test(wparam);
                update(|state| {
                    state.pressed &= state.hovered == hovered;
                    state.hovered = hovered;
                });
                TrackMouseEvent(&mut TRACKMOUSEEVENT {
                    cbSize: size_of::<TRACKMOUSEEVENT>() as u32,
                    dwFlags: TME_LEAVE | TME_NONCLIENT,
                    hwndTrack: controls,
                    dwHoverTime: 0,
                });
            }
            WM_NCMOUSELEAVE => update(|state| {
                state.hovered = None;
                state.pressed = false;
            }),
            // The default procedure would track the button with the metrics of a native title bar.
            WM_NCLBUTTONDOWN | WM_NCLBUTTONDBLCLK => {
                update(|state| {
                    state.hovered = TitleBarButton::from_hit_test(wparam);
                    state.pressed = state.hovered.is_some();
                });
                return 0;
            }
            WM_NCLBUTTONUP => {
                let released = TitleBarButton::from_hit_test(wparam);
                let mut pressed = false;
                update(|state| {
                    pressed = state.pressed && state.hovered == released;
                    state.pressed = false;
                });
                if let Some(button) = released.filter(|_| pressed) {
                    run(GetParent(controls), button);
                }
                return 0;
            }
            WM_NCRBUTTONDOWN | WM_NCRBUTTONDBLCLK => return 0,
            WM_NCRBUTTONUP => {
                open_menu(GetParent(controls), lparam);
                return 0;
            }
            _ => {}
        }
        DefWindowProcW(controls, message, wparam, lparam)
    }

    unsafe extern "system" fn frame_proc(
        frame: HWND,
        message: u32,
        wparam: WPARAM,
        lparam: LPARAM,
        id: usize,
        _data: usize,
    ) -> LRESULT {
        // First the host: it also raises its resize border over the web view.
        let result = DefSubclassProc(frame, message, wparam, lparam);
        match message {
            WM_SIZE if wparam != SIZE_MINIMIZED as WPARAM => {
                place(frame);
                update(|state| state.maximized = wparam == SIZE_MAXIMIZED as WPARAM);
            }
            // Windows restores a maximized window to the bounds of the last time they were read.
            // The host reads them on a resize only: without this, the saved position would be
            // lost when the application starts maximized.
            WM_MOVE if IsZoomed(frame) == 0 => {
                let mut placement = WINDOWPLACEMENT {
                    length: size_of::<WINDOWPLACEMENT>() as u32,
                    ..Default::default()
                };
                GetWindowPlacement(frame, &mut placement);
            }
            // The host counts the invisible borders of the window as content, which would end up
            // smaller than the minimum of the configuration.
            WM_GETMINMAXINFO if IsZoomed(frame) == 0 && IsIconic(frame) == 0 => {
                let (mut outer, mut client) = (RECT::default(), RECT::default());
                GetWindowRect(frame, &mut outer);
                GetClientRect(frame, &mut client);
                let minimum = &mut (*(lparam as *mut MINMAXINFO)).ptMinTrackSize;
                minimum.x += outer.right - outer.left - client.right;
                minimum.y += outer.bottom - outer.top - client.bottom;
            }
            WM_NCACTIVATE => update(|state| state.active = wparam != 0),
            WM_NCDESTROY => {
                RemoveWindowSubclass(frame, Some(frame_proc), id);
            }
            _ => {}
        }
        result
    }
}

#[cfg(all(test, windows))]
mod tests {
    use super::{TitleBarArea, TitleBarButton, TitleBarState};
    use TitleBarButton::{Close, Maximize, Minimize};

    #[test]
    fn the_area_is_divided_between_the_three_buttons() {
        let buttons = |width: i32, points: [i32; 6]| points.map(|x| TitleBarButton::at(x, width));
        let expected = [Minimize, Minimize, Maximize, Maximize, Close, Close];
        assert_eq!(buttons(138, [0, 45, 46, 91, 92, 137]), expected);
        // 150%: the page rounds 207 physical pixels.
        assert_eq!(buttons(207, [0, 68, 69, 137, 138, 206]), expected);
        // The pointer may leave the area before Windows says so.
        assert_eq!(TitleBarButton::at(-4, 138), Minimize);
        assert_eq!(TitleBarButton::at(300, 138), Close);
        assert_eq!(TitleBarButton::at(0, 0), Minimize);
    }

    #[test]
    fn windows_recognizes_each_button_by_its_native_code() {
        for button in [Minimize, Maximize, Close] {
            assert_eq!(
                TitleBarButton::from_hit_test(button.hit_test() as usize),
                Some(button)
            );
        }
        // HTCAPTION and HTCLIENT are not buttons.
        assert_eq!(TitleBarButton::from_hit_test(2), None);
        assert_eq!(TitleBarButton::from_hit_test(1), None);
    }

    #[test]
    fn the_page_and_the_host_speak_the_same_names() {
        let state = TitleBarState {
            hovered: Some(Maximize),
            pressed: false,
            maximized: true,
            active: true,
        };
        assert_eq!(
            serde_json::to_value(state).unwrap(),
            serde_json::json!({"hovered": "maximize", "pressed": false, "maximized": true, "active": true})
        );
        let area: TitleBarArea = serde_json::from_value(
            serde_json::json!({"right": 0, "top": 0, "width": 138, "height": 48}),
        )
        .unwrap();
        assert_eq!(
            area,
            TitleBarArea {
                right: 0,
                top: 0,
                width: 138,
                height: 48
            }
        );
        assert_eq!(
            serde_json::from_str::<TitleBarButton>("\"close\"").unwrap(),
            Close
        );
    }
}
