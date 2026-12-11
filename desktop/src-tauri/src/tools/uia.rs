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
        Foundation::POINT,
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
    // Only a description ("the gear icon"): nothing in the tree to match it against, and
    // without this every element would match. Not found, so the server can look instead.
    if t.name.is_none() && t.name_contains.is_none() && t.role.is_none() && t.automation_id.is_none() {
        return Err("not_found".into());
    }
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

/// The control types a person can click or type into.
const CLICKABLE: [UIA_CONTROLTYPE_ID; 12] = [
    UIA_ButtonControlTypeId,
    UIA_HyperlinkControlTypeId,
    UIA_EditControlTypeId,
    UIA_TabItemControlTypeId,
    UIA_MenuItemControlTypeId,
    UIA_CheckBoxControlTypeId,
    UIA_RadioButtonControlTypeId,
    UIA_ListItemControlTypeId,
    UIA_ComboBoxControlTypeId,
    UIA_TreeItemControlTypeId,
    UIA_SplitButtonControlTypeId,
    UIA_DataItemControlTypeId,
];

#[allow(non_upper_case_globals)] // Windows names its constants in CamelCase
fn role_name(ct: UIA_CONTROLTYPE_ID) -> &'static str {
    match ct {
        UIA_ButtonControlTypeId | UIA_SplitButtonControlTypeId => "button",
        UIA_HyperlinkControlTypeId => "link",
        UIA_EditControlTypeId => "textbox",
        UIA_TabItemControlTypeId => "tab",
        UIA_MenuItemControlTypeId => "menuitem",
        UIA_CheckBoxControlTypeId => "checkbox",
        UIA_RadioButtonControlTypeId => "radio",
        UIA_ListItemControlTypeId | UIA_DataItemControlTypeId => "listitem",
        UIA_ComboBoxControlTypeId => "combobox",
        UIA_TreeItemControlTypeId => "treeitem",
        _ => "item",
    }
}

/// Everything clickable that is visible in the foreground window, in reading order. One
/// cross-process call (a cache request), so it stays fast even on big web pages.
#[allow(non_upper_case_globals)]
pub fn list_elements(max: usize) -> Vec<super::Element> {
    let run = || -> windows::core::Result<Vec<super::Element>> {
        let uia = automation()?;
        unsafe {
            let root = uia.ElementFromHandle(GetForegroundWindow())?;
            let mut cond: IUIAutomationCondition = uia.CreatePropertyCondition(
                UIA_ControlTypePropertyId,
                &Var::i32(CLICKABLE[0].0).0,
            )?;
            for ct in &CLICKABLE[1..] {
                let c = uia.CreatePropertyCondition(UIA_ControlTypePropertyId, &Var::i32(ct.0).0)?;
                cond = uia.CreateOrCondition(&cond, &c)?;
            }
            let req = uia.CreateCacheRequest()?;
            for p in [
                UIA_NamePropertyId,
                UIA_ControlTypePropertyId,
                UIA_BoundingRectanglePropertyId,
                UIA_IsOffscreenPropertyId,
                UIA_IsEnabledPropertyId,
            ] {
                req.AddProperty(p)?;
            }
            let arr = root.FindAllBuildCache(TreeScope_Descendants, &cond, &req)?;
            let mut out = Vec::new();
            for i in 0..arr.Length()? {
                if out.len() >= max {
                    break;
                }
                let el = arr.GetElement(i)?;
                if el.CachedIsOffscreen().map(|b| b.as_bool()).unwrap_or(true)
                    || !el.CachedIsEnabled().map(|b| b.as_bool()).unwrap_or(true)
                {
                    continue;
                }
                let Ok(r) = el.CachedBoundingRectangle() else { continue };
                if r.right - r.left < 2 || r.bottom - r.top < 2 {
                    continue;
                }
                let ct = el.CachedControlType()?;
                let name: String = el
                    .CachedName()
                    .map(|b| b.to_string())
                    .unwrap_or_default()
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
                    .chars()
                    .take(80)
                    .collect();
                // A nameless button tells nobody anything; a nameless text box still matters.
                if name.is_empty() && !matches!(ct, UIA_EditControlTypeId | UIA_ComboBoxControlTypeId) {
                    continue;
                }
                out.push(super::Element {
                    name,
                    role: role_name(ct).to_string(),
                    rect: (r.left, r.top, r.right, r.bottom),
                });
            }
            Ok(out)
        }
    };
    run().unwrap_or_else(|e| {
        log::warn!("couldn't list the screen: {e}");
        Vec::new()
    })
}

/// Click element number `n` from the last list. Like a person: if the control at that spot is
/// the one we listed, use its own action (works even when it's half covered); otherwise a
/// real left click at its centre.
fn click_element(n: usize) -> Outcome {
    let Some(e) = super::element(n) else {
        return Outcome::fail("that number isn't on the screen any more; look again");
    };
    let (l, t, r, b) = e.rect;
    let (x, y) = ((l + r) / 2, (t + b) / 2);
    if let Ok(uia) = automation() {
        if let Ok(el) = unsafe { uia.ElementFromPoint(POINT { x, y }) } {
            let name = unsafe { el.CurrentName() }.map(|b| b.to_string()).unwrap_or_default();
            let same = name.split_whitespace().collect::<Vec<_>>().join(" ") == e.name;
            if same && !e.name.is_empty() && activate(&el) {
                return Outcome::ok();
            }
        }
    }
    if click_at(x, y) {
        Outcome::ok()
    } else {
        Outcome::fail("couldn't click there")
    }
}

/// "role name" of whatever is at this screen point, for the safety checks on a click by sight.
pub fn label_at(x: i32, y: i32) -> Option<String> {
    let uia = automation().ok()?;
    unsafe {
        let el = uia.ElementFromPoint(POINT { x, y }).ok()?;
        let name = el.CurrentName().map(|b| b.to_string()).unwrap_or_default();
        let role = el.CurrentControlType().map(role_name).unwrap_or("element");
        Some(format!("{role} {}", name.split_whitespace().collect::<Vec<_>>().join(" ")))
    }
}

pub fn click(t: &Target) -> Outcome {
    if let Some(n) = t.element {
        return click_element(n);
    }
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
/// The text the user has selected: in the focused control, or on the page (browsers keep the
/// selection on the document). Empty when nothing is selected.
fn selected_text() -> windows::core::Result<String> {
    let uia = automation()?;
    unsafe {
        let mut places = vec![uia.GetFocusedElement()?];
        let root = uia.ElementFromHandle(GetForegroundWindow())?;
        let doc_cond = uia.CreatePropertyCondition(
            UIA_ControlTypePropertyId,
            &Var::i32(UIA_DocumentControlTypeId.0).0,
        )?;
        if let Ok(doc) = root.FindFirst(TreeScope_Descendants, &doc_cond) {
            places.push(doc);
        }
        for el in places {
            let Ok(tp) = el.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId) else {
                continue;
            };
            let ranges = tp.GetSelection()?;
            let mut out = String::new();
            for i in 0..ranges.Length()? {
                out.push_str(&ranges.GetElement(i)?.GetText(MAX_READ_CHARS)?.to_string());
                out.push('\n');
            }
            if !out.trim().is_empty() {
                return Ok(out);
            }
        }
        Ok(String::new())
    }
}

/// `scope` "selection": only the selected text ("no_selection" when there is none, so the
/// server can tell the user to select something). Anything else: the whole window.
pub fn read_screen(scope: &str) -> Outcome {
    if scope == "selection" {
        return match selected_text() {
            Ok(s) if !s.trim().is_empty() => Outcome {
                ok: true,
                data: Some(serde_json::json!({ "text": s.trim() })),
                ..Default::default()
            },
            Ok(_) => Outcome::fail("no_selection"),
            Err(e) => Outcome::fail(format!("couldn't read the selection: {e}")),
        };
    }
    read_window()
}

fn read_window() -> Outcome {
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
