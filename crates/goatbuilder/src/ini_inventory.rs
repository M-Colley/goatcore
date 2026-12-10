//! The text-in part of goatbuilder's Ansible INI inventory readers (targets.rs
//! reads the files and re-exports these): section headers, the groups an
//! inventory names, `[<group>:vars]` values, host lines and Ansible's host
//! patterns with ranges. The inventory is the operator's, in their
//! repository.

/// An INI section header's group and kind (`""`, `"vars"`, `"children"`).
pub fn ini_section(line: &str) -> Option<(String, String)> {
    let head = line.split(['#', ';']).next().unwrap_or_default().trim();
    let h = head.strip_prefix('[')?.strip_suffix(']')?;
    let (g, kind) = h.split_once(':').unwrap_or((h, ""));
    Some((g.trim().to_string(), kind.trim().to_string()))
}

/// Every `[<group>:vars]` section of the inventory `texts` that sets `key`,
/// as (group, value as written, file); a templated value is kept as written.
pub fn ini_group_values(texts: &[(String, String)], key: &str) -> Vec<(String, String, String)> {
    let mut out = Vec::new();
    for (i, text) in texts {
        let mut group: Option<String> = None;
        for line in text.lines().map(str::trim) {
            if line.starts_with('[') {
                group = ini_section(line)
                    .filter(|(_, k)| k == "vars")
                    .map(|(g, _)| g);
                continue;
            }
            let Some(g) = &group else { continue };
            if let Some((k, v)) = line.split_once('=') {
                if k.trim() == key {
                    let v = v.trim().trim_matches(['"', '\'']).trim().to_string();
                    out.push((g.clone(), v, i.clone()));
                }
            }
        }
    }
    out
}

/// Every group the inventory `texts` name: in a section header (`[g]`,
/// `[g:children]`, `[g:vars]`) or as a child under `[g:children]`.
pub fn ini_groups(texts: &[(String, String)]) -> std::collections::BTreeSet<String> {
    let mut out = std::collections::BTreeSet::new();
    for (_, text) in texts {
        let mut children = false;
        for line in text.lines().map(str::trim) {
            if let Some((g, kind)) = ini_section(line) {
                children = kind == "children";
                out.insert(g);
                continue;
            }
            let word = line
                .split(['#', ';'])
                .next()
                .unwrap_or_default()
                .split_whitespace()
                .next()
                .unwrap_or_default();
            if children && !word.is_empty() {
                out.insert(word.to_string());
            }
        }
    }
    out
}

/// Whether an inventory host pattern names `node`: an optional `:port` after
/// the name, and Ansible's ranges `[a:b]` and `[a:b:step]`, numeric (a leading
/// zero fixes the width) or of single letters.
pub fn host_pattern_covers(pattern: &str, node: &str) -> bool {
    let close = pattern.rfind(']').map_or(0, |c| c + 1);
    let name = match pattern[close..].rfind(':') {
        Some(c)
            if !pattern[close + c + 1..].is_empty()
                && pattern[close + c + 1..].bytes().all(|b| b.is_ascii_digit()) =>
        {
            &pattern[..close + c]
        }
        _ => pattern,
    };
    covers(name, node)
}

fn covers(pat: &str, node: &str) -> bool {
    let Some(open) = pat.find('[') else {
        return pat == node;
    };
    let Some(close) = pat[open..].find(']').map(|c| open + c) else {
        return pat == node;
    };
    let (prefix, inner, tail) = (&pat[..open], &pat[open + 1..close], &pat[close + 1..]);
    let Some(rest) = node.strip_prefix(prefix) else {
        return false;
    };
    let parts: Vec<&str> = inner.split(':').collect();
    if !(2..=3).contains(&parts.len()) {
        return pat == node;
    }
    // An empty start is 0, as Ansible reads `[:5]`.
    let (b, e) = (if parts[0].is_empty() { "0" } else { parts[0] }, parts[1]);
    let Ok(step) = parts.get(2).map_or(Ok(1), |s| s.parse::<u64>()) else {
        return false;
    };
    if step == 0 {
        return false;
    }
    let digits = |s: &str| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit());
    if digits(b) && digits(e) {
        let width = (b.len() > 1 && b.starts_with('0')).then_some(b.len());
        let (Ok(lo), Ok(hi)) = (b.parse::<u64>(), e.parse::<u64>()) else {
            return false;
        };
        let run = rest.bytes().take_while(u8::is_ascii_digit).count();
        return (1..=run).any(|k| {
            let cand = &rest[..k];
            let shaped = match width {
                Some(w) => cand.len() == w,
                None => cand == "0" || !cand.starts_with('0'),
            };
            shaped
                && cand
                    .parse::<u64>()
                    .is_ok_and(|v| v >= lo && v <= hi && (v - lo).is_multiple_of(step))
                && covers(tail, &rest[k..])
        });
    }
    const LETTERS: &str = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ";
    let (Some(lo), Some(hi)) = (
        LETTERS.find(b).filter(|_| b.len() == 1),
        LETTERS.find(e).filter(|_| e.len() == 1),
    ) else {
        return pat == node;
    };
    let Some(c) = rest.chars().next().filter(char::is_ascii_alphabetic) else {
        return false;
    };
    let at = LETTERS.find(c).unwrap_or(usize::MAX);
    at >= lo && at <= hi && ((at - lo) as u64).is_multiple_of(step) && covers(tail, &rest[1..])
}

/// `key` on each host line whose pattern names `node` in the inventory
/// `texts`, as (value as written, file).
pub fn ini_host_values(texts: &[(String, String)], node: &str, key: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for (i, text) in texts {
        let mut hosts = true;
        for line in text.lines() {
            let t = line.trim();
            if let Some((_, kind)) = ini_section(t) {
                hosts = kind.is_empty();
                continue;
            }
            let mut words = t.split_whitespace();
            if !hosts || !words.next().is_some_and(|p| host_pattern_covers(p, node)) {
                continue;
            }
            if let Some(v) = words
                .take_while(|w| !w.starts_with(['#', ';']))
                .find_map(|w| w.strip_prefix(key)?.strip_prefix('='))
            {
                out.push((v.trim_matches(['"', '\'']).to_string(), i.clone()));
            }
        }
    }
    out
}

/// `key` in an inventory's `[<group>:vars]` section; the last one wins.
pub fn in_ini_vars(text: &str, group: &str, key: &str) -> Option<String> {
    let head = format!("[{group}:vars]");
    let mut inside = false;
    let mut value = None;
    for line in text.lines().map(str::trim) {
        if line.starts_with('[') {
            // A section header may carry a comment after it.
            inside = line.split(['#', ';']).next().unwrap_or_default().trim() == head;
            continue;
        }
        if !inside {
            continue;
        }
        if let Some((k, v)) = line.split_once('=') {
            if k.trim() == key {
                let v = v
                    .split([' ', '\t'])
                    .find(|w| !w.is_empty())
                    .unwrap_or_default();
                value = Some(v.trim_matches(['"', '\'']).to_string());
            }
        }
    }
    value
}
