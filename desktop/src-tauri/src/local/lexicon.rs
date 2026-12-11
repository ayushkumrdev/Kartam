//! Words Kartam knows without a model. Compiled in from the server's `data/lexicon.json`,
//! so the laptop and the server always understand the same words.

use std::{collections::HashMap, sync::OnceLock};

use serde::Deserialize;

const LEXICON_JSON: &str = include_str!("../../../../server/kartam_server/data/lexicon.json");

#[derive(Debug, Deserialize)]
pub struct App {
    pub key: String,
    pub display: String,
    pub aliases: Vec<String>,
    /// Exe, URI or shell name the desktop can start.
    pub launch: Option<String>,
    /// If set, the "app" is a website: open it in the browser.
    pub url: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct Lexicon {
    pub apps: Vec<App>,
    pub numbers: HashMap<String, i64>,
    /// "hindi", "अंग्रेज़ी", "tamil" → language code.
    pub languages: HashMap<String, String>,
    pub phrases: HashMap<String, HashMap<String, String>>,
}

pub fn lexicon() -> &'static Lexicon {
    static LEX: OnceLock<Lexicon> = OnceLock::new();
    LEX.get_or_init(|| serde_json::from_str(LEXICON_JSON).expect("lexicon.json is valid"))
}

pub fn find_app(spoken: &str) -> Option<&'static App> {
    let s = spoken.trim();
    let s = s.strip_prefix("the ").unwrap_or(s);
    let s = s.strip_suffix(" app").unwrap_or(s).trim();
    lexicon().apps.iter().find(|a| a.aliases.iter().any(|al| al == s))
}

/// "20", "20%", "२०", "bees", "बीस" → 20. Unknown words give `default`.
pub fn parse_number(word: Option<&str>, default: i64) -> i64 {
    let Some(word) = word.filter(|w| !w.is_empty()) else { return default };
    let w = word.trim();
    let w = w.strip_suffix('%').unwrap_or(w);
    let w = w.strip_suffix(" percent").unwrap_or(w);
    let w = w.strip_suffix(" प्रतिशत").unwrap_or(w);
    let digits: Option<String> = w
        .chars()
        .map(|c| match c {
            '0'..='9' => Some(c),
            '०'..='९' => char::from_digit(c as u32 - '०' as u32, 10),
            _ => None,
        })
        .collect();
    if let Some(d) = digits.filter(|d| !d.is_empty()) {
        if let Ok(n) = d.parse() {
            return n;
        }
    }
    lexicon().numbers.get(w).copied().unwrap_or(default)
}

/// A short spoken reply in the user's language, English if there is no translation.
pub fn phrase(key: &str, lang: &str, vars: &[(&str, &str)]) -> String {
    let table = &lexicon().phrases[key];
    let mut s = table.get(lang).or_else(|| table.get("en")).cloned().unwrap_or_default();
    for (k, v) in vars {
        s = s.replace(&format!("{{{k}}}"), v);
    }
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers() {
        assert_eq!(parse_number(Some("२०"), 0), 20);
        assert_eq!(parse_number(Some("20%"), 0), 20);
        assert_eq!(parse_number(Some("bees"), 0), 20);
        assert_eq!(parse_number(Some("lots"), 7), 7);
        assert_eq!(parse_number(None, 7), 7);
    }

    #[test]
    fn apps_and_phrases() {
        assert_eq!(find_app("व्हाट्सएप").unwrap().launch.as_deref(), Some("whatsapp:"));
        assert_eq!(find_app("the notepad app").unwrap().key, "notepad");
        assert_eq!(phrase("opening", "en", &[("app", "Chrome")]), "Opening Chrome");
        assert_eq!(phrase("done", "fr", &[]), "Done");
    }
}
