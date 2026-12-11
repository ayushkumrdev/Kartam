//! Command matcher on the laptop. Runs the server's own rules (`data/rules.json`, generated
//! from `server/kartam_server/matcher.py`), so both sides always agree on what a command means.

use std::{collections::BTreeMap, sync::OnceLock};

use regex::Regex;
use serde::Deserialize;
use unicode_normalization::UnicodeNormalization;

const RULES_JSON: &str = include_str!("../../../../server/kartam_server/data/rules.json");

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Match {
    pub intent: String,
    pub slots: BTreeMap<String, String>,
    pub rule: String,
}

#[derive(Deserialize)]
struct RuleSpec {
    intent: String,
    pattern: String,
}

#[derive(Deserialize)]
struct Grammar {
    filler_pattern: String,
    not_a_query_pattern: String,
    planner_first_pattern: String,
    deictic_slot_pattern: String,
    rules: Vec<RuleSpec>,
}

struct Compiled {
    punct: Regex,
    spaces: Regex,
    fillers: Regex,
    not_a_query: Regex,
    /// Two commands in one sentence: the planner gets the whole of it.
    planner_first: Regex,
    /// A name that points at the screen ("this file", "wo wala"): the planner looks.
    deictic: Regex,
    rules: Vec<(String, Regex)>,
}

fn compiled() -> &'static Compiled {
    static C: OnceLock<Compiled> = OnceLock::new();
    C.get_or_init(|| {
        let g: Grammar = serde_json::from_str(RULES_JSON).expect("rules.json is valid");
        let rx = |p: &str| Regex::new(p).unwrap_or_else(|e| panic!("bad pattern {p:?}: {e}"));
        Compiled {
            // Same as matcher.py: keep letters, digits, Devanagari marks and url characters.
            punct: rx(r"[^\w\s\x{0900}-\x{097F}%.\-:/]"),
            spaces: rx(r"\s+"),
            fillers: rx(&g.filler_pattern),
            not_a_query: rx(&g.not_a_query_pattern),
            planner_first: rx(&g.planner_first_pattern),
            deictic: rx(&g.deictic_slot_pattern),
            rules: g
                .rules
                .iter()
                .map(|r| (r.intent.clone(), rx(&format!("^(?:{})$", r.pattern))))
                .collect(),
        }
    })
}

/// Compile every rule now, so the first command doesn't pay for it.
pub fn warm_up() {
    let _ = compiled();
}

pub fn normalize(text: &str) -> String {
    let c = compiled();
    let t: String = text.nfc().collect::<String>().to_lowercase().replace('।', " ");
    let t = t.replace(['\'', '\u{2019}'], "");
    let t = c.punct.replace_all(&t, " ");
    let t = c.spaces.replace_all(&t, " ");
    let mut t = t.trim().trim_end_matches('.').to_string();
    loop {
        let next = c.fillers.replace_all(&t, "").trim().to_string();
        if next == t {
            return t;
        }
        t = next;
    }
}

/// The first rule that matches the whole command, or None.
pub fn match_command(text: &str) -> Option<Match> {
    let c = compiled();
    let norm = normalize(text);
    if norm.is_empty() || c.planner_first.is_match(&norm) {
        return None;
    }
    for (i, (intent, rx)) in c.rules.iter().enumerate() {
        let Some(caps) = rx.captures(&norm) else { continue };
        let mut slots = BTreeMap::new();
        for name in rx.capture_names().flatten() {
            if let Some(m) = caps.name(name) {
                let v = m.as_str().trim();
                if !v.is_empty() {
                    slots.insert(name.to_string(), v.to_string());
                }
            }
        }
        if let Some(t2) = slots.remove("t2") {
            slots.insert("t".into(), t2);
        }
        let rule = format!("rule{i}");
        if slots.get("q").is_some_and(|q| c.not_a_query.is_match(q)) {
            return Some(Match { intent: "media_play_pause".into(), slots: BTreeMap::new(), rule });
        }
        let points_at_screen = |k: &str| slots.get(k).is_some_and(|v| c.deictic.is_match(v));
        if ["app", "q", "target"].into_iter().any(points_at_screen) {
            return None;
        }
        return Some(Match { intent: intent.clone(), slots, rule });
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    const CASES: &str = include_str!("../../../../server/tests/matcher_cases.json");

    #[test]
    fn same_answers_as_the_server() {
        let cases: Value = serde_json::from_str(CASES).unwrap();
        let mut failures = Vec::new();
        for case in cases["cases"].as_array().unwrap() {
            let text = case["text"].as_str().unwrap();
            let want = case["intent"].as_str().unwrap();
            match match_command(text) {
                None => failures.push(format!("{text:?}: no match")),
                Some(m) => {
                    if m.intent != want {
                        failures.push(format!("{text:?}: {} ({}) != {want}", m.intent, m.rule));
                    }
                    for (k, v) in case["slots"].as_object().unwrap() {
                        if m.slots.get(k).map(String::as_str) != v.as_str() {
                            failures.push(format!("{text:?}: slot {k} = {:?}", m.slots.get(k)));
                        }
                    }
                }
            }
        }
        assert!(failures.is_empty(), "{}", failures.join("\n"));
    }

    #[test]
    fn strips_fillers_and_punctuation() {
        assert_eq!(normalize("  Hey Kartam, PLEASE open Chrome!! "), "open chrome");
        assert_eq!(normalize("व्हाट्सएप खोलो।"), "व्हाट्सएप खोलो");
    }

    #[test]
    fn is_fast() {
        warm_up();
        let t = std::time::Instant::now();
        for _ in 0..100 {
            let _ = match_command("download my electricity bill and save it to documents");
        }
        // Worst case (no rule matches) must stay far below a network round trip.
        assert!(t.elapsed().as_millis() < 500, "{:?} for 100 misses", t.elapsed());
    }
}
