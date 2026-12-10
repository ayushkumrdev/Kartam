//! UI Automation: find controls by name, id or role in the foreground window, click them,
//! and read the window's text. Exact, fast, free, and the same tree screen readers use.
//! When nothing matches, the server falls back to the vision model.

use std::{
    mem::ManuallyDrop,
    time::{Duration, Instant},
};

use windows::{
    core::BSTR,
    Win32::{
        System::{
            Com::{CoCreateInstance, CoInitializeEx, CLSCTX_INPROC_SERVER, COINIT_MULTITHREADED},
            Variant::{VariantClear, VARIANT, VT_BSTR, VT_I4},
        },
        UI::{Accessibility::*, WindowsAndMessaging::GetForegroundWindow},
    },
};

use super::win::click_at;
use crate::protocol::{Outcome, Target};

const MAX_READ_CHARS: i32 = 6000;

/// A VARIANT that frees itself.
struct Var(VARIANT);

impl Var {
    fn str(s: &str) -> Self {
        let mut v = VARIANT::default();
        unsafe {
            let inner = &mut *v.Anonymous.Anonymous;
            inner.vt = VT_BSTR;
            inner.Anonymous.bstrVal = ManuallyDrop::new(BSTR::from(s));
        }
        Var(v)
    }
    fn i32(n: i32) -> Self {
        let mut v = VARIANT::default();
        unsafe {
            let inner = &mut *v.Anonymous.Anonymous;
            inner.vt = VT_I4;
            inner.Anonymous.lVal = n;
        }
        Var(v)
    }
}

impl Drop for Var {
    fn drop(&mut self) {
        unsafe {
            let _ = VariantClear(&mut self.0);
        }
    }
}

fn automation() -> windows::core::Result<IUIAutomation> {
    unsafe {
        // Idempotent per thread; S_FALSE when already initialised is fine.
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)
    }
}

/// True when the keyboard focus is in a password field, or one whose name says it wants a
/// code (OTP, PIN, CVV). Kartam never types into those.
pub fn focused_is_secret() -> bool {
    let Ok(uia) = automation() else { return false };
    unsafe {
        let Ok(el) = uia.GetFocusedElement() else { return false };
        if el.CurrentIsPassword().map(|b| b.as_bool()).unwrap_or(false) {
            return true;
        }
        let name = el.CurrentName().map(|b| b.to_string()).unwrap_or_default();
        crate::safety::looks_secret(&name)
    }
}

fn control_type(role: &str) -> Option<UIA_CONTROLTYPE_ID> {
    Some(match role.to_ascii_lowercase().as_str() {
        "button" => UIA_ButtonControlTypeId,
        "hyperlink" | "link" => UIA_HyperlinkControlTypeId,
        "edit" | "textbox" | "input" => UIA_EditControlTypeId,
        "tab" | "tabitem" => UIA_TabItemControlTypeId,
        "menuitem" | "menu_item" => UIA_MenuItemControlTypeId,
        "checkbox" => UIA_CheckBoxControlTypeId,
        "radio" | "radiobutton" => UIA_RadioButtonControlTypeId,
        "listitem" | "list_item" => UIA_ListItemControlTypeId,
        "combobox" => UIA_ComboBoxControlTypeId,
        "text" => UIA_TextControlTypeId,
        "image" => UIA_ImageControlTypeId,
        _ => return None,
    })
}

/// All elements in the foreground window matching the target, in reading (tree) order.
fn find_all(
    uia: &IUIAutomation,
    t: &Target,
) -> windows::core::Result<Vec<IUIAutomationElement>> {
    unsafe {
        let root = uia.ElementFromHandle(GetForegroundWindow())?;
        let cond: IUIAutomationCondition = if let Some(id) = &t.automation_id {
            uia.CreatePropertyCondition(UIA_AutomationIdPropertyId, &Var::str(id).0)?
        } else if let Some(ct) = t.role.as_deref().and_then(control_type) {
            uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &Var::i32(ct.0).0)?
        } else {
            uia.ControlViewCondition()?
        };
        let arr = root.FindAll(TreeScope_Descendants, &cond)?;
        let want_name = t.name.as_deref().map(str::to_lowercase);
        let want_part = t.name_contains.as_deref().map(str::to_lowercase);
        let want_type = t.role.as_deref().and_then(control_type);

        let mut exact = Vec::new();
        let mut partial = Vec::new();
        for i in 0..arr.Length()? {
            let el = arr.GetElement(i)?;
            if el.CurrentIsOffscreen().map(|b| b.as_bool()).unwrap_or(false) {
                continue;
            }
            if let Some(ct) = want_type {
                if el.CurrentControlType().ok() != Some(ct) {
                    continue;
                }
            }
            let name = el.CurrentName().map(|b| b.to_string().to_lowercase()).unwrap_or_default();
            match (&want_name, &want_part) {
                (Some(n), _) if &name == n => exact.push(el),
                (Some(n), _) if name.contains(n.as_str()) => partial.push(el),
                (None, Some(p)) if &name == p => exact.push(el),
                (None, Some(p)) if name.contains(p.as_str()) => partial.push(el),
                (None, None) => exact.push(el),
                _ => {}
            }
        }
        // Exact name matches first, so "Send" beats "Send later".
        exact.extend(partial);
        Ok(exact)
    }
}

fn find(t: &Target) -> Result<IUIAutomationElement, String> {
    let uia = automation().map_err(|e| format!("UI Automation unavailable: {e}"))?;
    let all = find_all(&uia, t).map_err(|e| format!("couldn't read the window: {e}"))?;
    all.into_iter().nth(t.index).ok_or_else(|| "not_found".to_string())
}

fn activate(el: &IUIAutomationElement) -> bool {
    unsafe {
        if let Ok(p) = el.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId) {
            if p.Invoke().is_ok() {
                return true;
            }
        }
        if let Ok(p) = el.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId) {
            if p.Toggle().is_ok() {
                return true;
            }
        }
        if let Ok(p) = el.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
            UIA_SelectionItemPatternId,
        ) {
            if p.Select().is_ok() {
                return true;
            }
        }
        // Last resort: a real mouse click at the centre of the control.
        if let Ok(r) = el.CurrentBoundingRectangle() {
            if r.right > r.left && r.bottom > r.top {
                return click_at((r.left + r.right) / 2, (r.top + r.bottom) / 2);
            }
        }
        false
    }
}

pub fn click(t: &Target) -> Outcome {
    match find(t) {
        Ok(el) if activate(&el) => Outcome::ok(),
        Ok(_) => Outcome::fail("found it but couldn't click it"),
        // "not_found" tells the server to try the vision model next.
        Err(e) => Outcome::fail(e),
    }
}

pub fn wait_for(t: &Target, timeout_ms: u64) -> Outcome {
    let deadline = Instant::now() + Duration::from_millis(timeout_ms.clamp(100, 20_000));
    loop {
        if find(t).is_ok() {
            return Outcome::ok();
        }
        if Instant::now() >= deadline {
            return Outcome::fail("not_found");
        }
        std::thread::sleep(Duration::from_millis(200));
    }
}

/// Text of the foreground window: the document's text if it has one (web pages, Word),
/// otherwise the names of its visible text controls.
pub fn read_screen() -> Outcome {
    let text = (|| -> windows::core::Result<String> {
        let uia = automation()?;
        unsafe {
            let root = uia.ElementFromHandle(GetForegroundWindow())?;
            let doc_cond = uia.CreatePropertyCondition(
                UIA_ControlTypePropertyId,
                &Var::i32(UIA_DocumentControlTypeId.0).0,
            )?;
            if let Ok(doc) = root.FindFirst(TreeScope_Descendants, &doc_cond) {
                if let Ok(tp) =
                    doc.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId)
                {
                    let s = tp.DocumentRange()?.GetText(MAX_READ_CHARS)?.to_string();
                    if !s.trim().is_empty() {
                        return Ok(s);
                    }
                }
            }
            let text_cond = uia.CreatePropertyCondition(
                UIA_ControlTypePropertyId,
                &Var::i32(UIA_TextControlTypeId.0).0,
            )?;
            let arr = root.FindAll(TreeScope_Descendants, &text_cond)?;
            let mut out = String::new();
            for i in 0..arr.Length()? {
                let el = arr.GetElement(i)?;
                let name = el.CurrentName()?.to_string();
                if !name.trim().is_empty() {
                    out.push_str(name.trim());
                    out.push('\n');
                }
                if out.len() > MAX_READ_CHARS as usize {
                    break;
                }
            }
            Ok(out)
        }
    })();
    match text {
        Ok(t) if !t.trim().is_empty() => Outcome {
            ok: true,
            data: Some(serde_json::json!({ "text": t.trim() })),
            ..Default::default()
        },
        Ok(_) => Outcome::fail("not_found"),
        Err(e) => Outcome::fail(format!("couldn't read the window: {e}")),
    }
}
