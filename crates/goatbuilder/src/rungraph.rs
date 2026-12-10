//! The run's graph as a terminal drawing (docs/design/goatbuilder-run-graph.md,
//! "The drawing at the start of a run"): the main line a vertical spine of
//! nodes, each leg its own lane that forks off the spine where it starts and
//! merges back where it joins, and the steps that run side by side as one row
//! of nodes between a fork and a join. `standup`, `teardown` and `join-node`
//! build their rows; this module lays them out. ops/goatbuilder/standup-dag.py
//! carries a port of it for the scripts avenue, and the standup parity gate
//! compares the two drawings byte for byte.

use std::sync::OnceLock;

/// The widest line the drawing prints. A person's page prints the drawing
/// flush left, so it fits a 100-column terminal.
pub const WIDTH: usize = 100;

/// The characters the drawing is made of (`--graph-charset`).
#[derive(Copy, Clone, Debug, Default, PartialEq, Eq, clap::ValueEnum)]
pub enum Charset {
    /// Box-drawing characters when the locale is UTF-8, and ASCII when it is
    /// not, when NO_COLOR is set or when TERM is dumb.
    #[default]
    Auto,
    /// Box-drawing characters: ● │ ├ ─ ╮ ┬ ╯ ┴ ┼.
    Unicode,
    /// ASCII only: * | - . ' +.
    Ascii,
}

static CHARSET: OnceLock<Charset> = OnceLock::new();

/// The run's `--graph-charset`, set once from the command line.
pub fn set_charset(c: Charset) {
    let _ = CHARSET.set(c);
}

/// The charset the drawing uses: the flag's, or for `auto` the environment's.
pub fn charset() -> Charset {
    match CHARSET.get().copied().unwrap_or_default() {
        Charset::Auto => auto_charset(&|k| std::env::var(k).ok()),
        c => c,
    }
}

/// `auto` resolved from the environment: ASCII when NO_COLOR is set (and not
/// empty), when TERM is `dumb`, or when the locale (LC_ALL, else LC_CTYPE,
/// else LANG) does not name UTF-8; box drawing otherwise.
pub fn auto_charset(env: &dyn Fn(&str) -> Option<String>) -> Charset {
    if env("NO_COLOR").is_some_and(|v| !v.is_empty()) || env("TERM").as_deref() == Some("dumb") {
        return Charset::Ascii;
    }
    let locale = ["LC_ALL", "LC_CTYPE", "LANG"]
        .iter()
        .find_map(|k| env(k).filter(|v| !v.is_empty()))
        .unwrap_or_default()
        .to_lowercase();
    if locale.contains("utf-8") || locale.contains("utf8") {
        Charset::Unicode
    } else {
        Charset::Ascii
    }
}

/// One row of the drawing, top to bottom.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Row {
    /// A node on the spine: a phase in the main stages, a step in the detailed view.
    Node(String),
    /// A heading on the spine with no node of its own: a phase over its steps.
    Head(String),
    /// A leg leaves the spine: its lane opens, its node drawn in it.
    Fork { leg: String, text: String },
    /// Legs merge back into the spine, their lanes closed.
    Join { legs: Vec<String>, text: String },
    /// Steps that run at the same time, one lane each: the spine forks into
    /// as many lanes as there are steps (the fork's line carries `head`), each
    /// step's node is drawn in its own lane with its name, and the lanes join
    /// back into the spine. A wave of one step is one node on the spine, its
    /// name after `head`.
    Wave { head: String, steps: Vec<String> },
    /// A line under the row before it (a reason, a remark): the lanes pass by.
    Note(String),
}

struct Glyphs {
    node: char,
    lane: char,
    tee: char,
    across: char,
    fork_end: char,
    fork_mid: char,
    join_end: char,
    join_mid: char,
    cross: char,
}

const UNICODE: Glyphs = Glyphs {
    node: '\u{25cf}',
    lane: '\u{2502}',
    tee: '\u{251c}',
    across: '\u{2500}',
    fork_end: '\u{256e}',
    fork_mid: '\u{252c}',
    join_end: '\u{256f}',
    join_mid: '\u{2534}',
    cross: '\u{253c}',
};
const ASCII: Glyphs = Glyphs {
    node: '*',
    lane: '|',
    tee: '|',
    across: '-',
    fork_end: '.',
    fork_mid: '.',
    join_end: '\'',
    join_mid: '\'',
    cross: '+',
};

/// A label as the charset prints it: in ASCII, the punctuation that has an
/// ASCII spelling takes it.
pub fn text_for(s: &str, cs: Charset) -> String {
    if cs != Charset::Ascii {
        return s.to_string();
    }
    s.replace(['\u{2014}', '\u{2013}'], "-")
        .replace('\u{2225}', "||")
        .replace('\u{2026}', "...")
        .replace('\u{2192}', "->")
        .replace('\u{b7}', "-")
}

/// The words of `text` laid in lines: the first at most `first` columns, the
/// rest at most `rest`. A line breaks only at a space, so no word is ever cut;
/// a word longer than a whole line has a line of its own.
pub fn wrap(text: &str, first: usize, rest: usize) -> Vec<String> {
    let mut out = Vec::new();
    let mut left = text.to_string();
    let mut room = first;
    while left.chars().count() > room {
        let chars: Vec<char> = left.chars().collect();
        let lead = chars.iter().take_while(|c| **c == ' ').count();
        let fits = (lead..=room.min(chars.len() - 1))
            .rev()
            .find(|&i| chars[i] == ' ');
        let at = match fits {
            Some(i) if i > lead => i,
            _ => match (room + 1..chars.len()).find(|&i| chars[i] == ' ') {
                Some(i) => i,
                None => break,
            },
        };
        out.push(
            chars[..at]
                .iter()
                .collect::<String>()
                .trim_end()
                .to_string(),
        );
        left = chars[at..]
            .iter()
            .collect::<String>()
            .trim_start()
            .to_string();
        room = rest;
    }
    out.push(left);
    out
}

/// A row's continuation lines start two columns past where its name starts:
/// past its own indent, and at least past the phase number's column.
fn hang(text: &str) -> usize {
    text.chars().take_while(|c| *c == ' ').count().max(4) + 2
}

/// The drawing: `title`, then `rows` laid out as lanes in `cs`. The spine is
/// column 0; a row of side-by-side nodes takes the columns right of it; each
/// leg's lane sits right of the widest such row, so no fork ever crosses a
/// wave. A leg takes the lowest free lane; a fork or a join that passes an
/// open lane crosses it with ┼ (+), never with a join's ┴. The text column is
/// the same on every row.
pub fn render(title: &str, rows: &[Row], cs: Charset) -> Vec<String> {
    let g = if cs == Charset::Ascii {
        &ASCII
    } else {
        &UNICODE
    };
    let base = rows
        .iter()
        .map(|r| {
            if let Row::Wave { steps, .. } = r {
                steps.len()
            } else {
                1
            }
        })
        .max()
        .unwrap_or(1)
        .max(1);
    let mut lanes: Vec<Option<String>> = Vec::new();
    let mut most = 0;
    for r in rows {
        match r {
            Row::Fork { leg, .. } => {
                open(&mut lanes, leg);
            }
            Row::Join { legs, .. } => close(&mut lanes, legs),
            _ => {}
        }
        most = most.max(lanes.len());
    }
    let cols = 2 * (base + most) - 1;
    let lane_col = |j: usize| 2 * (base + j);
    let text_col = cols + 2;
    let mut lanes: Vec<Option<String>> = Vec::new();
    let mut out = vec![text_for(title, cs)];
    let pass = |lanes: &[Option<String>], spine: bool| -> Vec<char> {
        let mut cells = vec![' '; cols];
        if spine {
            cells[0] = g.lane;
        }
        for (j, l) in lanes.iter().enumerate() {
            if l.is_some() {
                cells[lane_col(j)] = g.lane;
            }
        }
        cells
    };
    let line = |cells: &[char], text: &str| -> String {
        let mut s: String = cells.iter().collect();
        if !text.is_empty() {
            s = format!("{s:<text_col$}{text}");
        }
        s.trim_end().to_string()
    };
    // A row's text as lines: each of its own lines ("\n") wrapped, the
    // continuations indented by `hang`.
    let lay = |t: &str| -> Vec<String> {
        let mut lines = Vec::new();
        for piece in t.split('\n') {
            let h = hang(piece);
            let parts = wrap(
                piece,
                WIDTH.saturating_sub(text_col).max(20),
                WIDTH.saturating_sub(text_col + h).max(20),
            );
            let (first, rest) = parts.split_first().expect("wrap gives a line");
            lines.push(first.clone());
            lines.extend(rest.iter().map(|p| format!("{}{p}", " ".repeat(h))));
        }
        lines
    };
    for (i, r) in rows.iter().enumerate() {
        let last = i + 1 == rows.len();
        let (cells, text, more): (Vec<char>, &str, Vec<char>) = match r {
            Row::Node(t) => {
                let mut c = pass(&lanes, true);
                c[0] = g.node;
                (c, t, pass(&lanes, !last))
            }
            Row::Wave { head, steps } if steps.len() <= 1 => {
                let mut c = pass(&lanes, true);
                c[0] = g.node;
                let t = format!(
                    "{head} {}",
                    steps.first().map(|s| s.trim()).unwrap_or_default()
                );
                let parts = lay(&text_for(&t, cs));
                out.push(line(&c, &parts[0]));
                let more = pass(&lanes, !last);
                for p in &parts[1..] {
                    out.push(line(&more, p));
                }
                continue;
            }
            // A heading at the very top has no spine above it.
            Row::Head(t) | Row::Note(t) => (pass(&lanes, i > 0), t, pass(&lanes, true)),
            Row::Fork { leg, text } => {
                let mut c = pass(&lanes, true);
                let at = lane_col(open(&mut lanes, leg));
                c[0] = g.tee;
                for cell in &mut c[1..at] {
                    *cell = if *cell == g.lane { g.cross } else { g.across };
                }
                c[at] = g.node;
                (c, text, pass(&lanes, true))
            }
            Row::Join { legs, text } => {
                let joining: Vec<usize> = lanes
                    .iter()
                    .enumerate()
                    .filter(|(_, l)| l.as_ref().is_some_and(|l| legs.contains(l)))
                    .map(|(j, _)| lane_col(j))
                    .collect();
                let mut c = pass(&lanes, true);
                if let Some(&end) = joining.iter().max() {
                    c[0] = g.tee;
                    for (x, cell) in c.iter_mut().enumerate().take(end).skip(1) {
                        *cell = if joining.contains(&x) {
                            g.join_mid
                        } else if *cell == g.lane {
                            g.cross
                        } else {
                            g.across
                        };
                    }
                    c[end] = g.join_end;
                }
                close(&mut lanes, legs);
                (c, text, pass(&lanes, !last))
            }
            Row::Wave { head, steps } => {
                let n = steps.len();
                let end = 2 * (n - 1);
                let mut fork = pass(&lanes, true);
                fork[0] = g.tee;
                let mut join = fork.clone();
                for x in 1..end {
                    let mid = x % 2 == 0;
                    fork[x] = if mid { g.fork_mid } else { g.across };
                    join[x] = if mid { g.join_mid } else { g.across };
                }
                fork[end] = g.fork_end;
                join[end] = g.join_end;
                let parts = lay(&text_for(head, cs));
                out.push(line(&fork, &parts[0]));
                let mut open_lanes = pass(&lanes, true);
                for k in 0..n {
                    open_lanes[2 * k] = g.lane;
                }
                for p in &parts[1..] {
                    out.push(line(&open_lanes, p));
                }
                // Each step on its own lane: every lane of the wave stays open
                // from the fork to the join, so the steps are seen side by side.
                for (k, step) in steps.iter().enumerate() {
                    let mut c = open_lanes.clone();
                    c[2 * k] = g.node;
                    let parts = lay(&text_for(step, cs));
                    out.push(line(&c, &parts[0]));
                    for p in &parts[1..] {
                        out.push(line(&open_lanes, p));
                    }
                }
                out.push(line(&join, ""));
                continue;
            }
        };
        let parts = lay(&text_for(text, cs));
        out.push(line(&cells, &parts[0]));
        for p in &parts[1..] {
            out.push(line(&more, p));
        }
    }
    out
}

/// The lane a leg opens: the lowest free one.
fn open(lanes: &mut Vec<Option<String>>, leg: &str) -> usize {
    match lanes.iter().position(Option::is_none) {
        Some(j) => {
            lanes[j] = Some(leg.to_string());
            j
        }
        None => {
            lanes.push(Some(leg.to_string()));
            lanes.len() - 1
        }
    }
}

/// The lanes of `legs` closed, and the free lanes at the right end dropped.
fn close(lanes: &mut Vec<Option<String>>, legs: &[String]) {
    for l in lanes.iter_mut() {
        if l.as_ref().is_some_and(|l| legs.contains(l)) {
            *l = None;
        }
    }
    while lanes.last().is_some_and(Option::is_none) {
        lanes.pop();
    }
}

/// A phase's name when nothing declares one: its first step's label without
/// its "[...] " tags, up to the first " (", "; ", ": " or " - " (a dash of
/// any length), the step's own name before its detail.
pub fn short_name(label: &str) -> String {
    let mut l = label;
    while l.starts_with('[') {
        match l.split_once("] ") {
            Some((_, rest)) => l = rest,
            None => break,
        }
    }
    let cut = [" (", "; ", ": ", " \u{2014} ", " \u{2013} ", " - "]
        .iter()
        .filter_map(|p| l.find(p))
        .filter(|&i| i > 0)
        .min();
    match cut {
        Some(i) => l[..i].to_string(),
        None => l.to_string(),
    }
}

/// " (k steps)" after a phase's name, or nothing for one step; `waves` more
/// when some of the steps run in waves.
pub fn count(k: usize, waves: usize) -> String {
    match (k, waves) {
        (1, _) => String::new(),
        (k, w) if w > 1 => format!(" ({k} steps, {w} in waves)"),
        (k, _) => format!(" ({k} steps)"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env<'a>(vars: &'a [(&'a str, &'a str)]) -> impl Fn(&str) -> Option<String> + 'a {
        move |k| {
            vars.iter()
                .find(|(n, _)| *n == k)
                .map(|(_, v)| v.to_string())
        }
    }

    #[test]
    fn auto_is_ascii_off_a_utf8_locale_and_under_no_color_or_a_dumb_terminal() {
        assert_eq!(
            auto_charset(&env(&[("LANG", "en_US.UTF-8")])),
            Charset::Unicode
        );
        assert_eq!(
            auto_charset(&env(&[("LC_ALL", "C.utf8")])),
            Charset::Unicode
        );
        assert_eq!(
            auto_charset(&env(&[("LC_ALL", "C"), ("LANG", "en_US.UTF-8")])),
            Charset::Ascii,
            "LC_ALL wins"
        );
        assert_eq!(auto_charset(&env(&[])), Charset::Ascii);
        assert_eq!(
            auto_charset(&env(&[("LANG", "en_US.UTF-8"), ("NO_COLOR", "1")])),
            Charset::Ascii
        );
        assert_eq!(
            auto_charset(&env(&[("LANG", "en_US.UTF-8"), ("NO_COLOR", "")])),
            Charset::Unicode,
            "an empty NO_COLOR is unset"
        );
        assert_eq!(
            auto_charset(&env(&[("LANG", "en_US.UTF-8"), ("TERM", "dumb")])),
            Charset::Ascii
        );
    }

    #[test]
    fn a_line_breaks_only_between_words() {
        assert_eq!(
            wrap("one two three four", 9, 9),
            ["one two", "three", "four"]
        );
        assert_eq!(wrap("    lead kept", 20, 20), ["    lead kept"]);
        assert_eq!(
            wrap("a verylongwordthatdoesnotfit end", 8, 8),
            ["a", "verylongwordthatdoesnotfit", "end"]
        );
        for l in wrap("word ".repeat(40).trim_end(), 30, 20) {
            assert!(
                l.chars().count() <= 30 && !l.contains("wor ") && l.split(' ').all(|w| w == "word"),
                "{l}"
            );
        }
    }

    #[test]
    fn a_short_name_is_the_label_before_its_detail() {
        assert_eq!(
            short_name("[internet] mesh-enroll the hosts (a single-use key each)"),
            "mesh-enroll the hosts"
        );
        assert_eq!(
            short_name("the rest of site-bootstrap: wait for the netbird schema"),
            "the rest of site-bootstrap"
        );
        assert_eq!(short_name("zenoh router"), "zenoh router");
    }

    /// A leg forks into its own lane and merges back; a second leg open at the
    /// same time takes the next lane, and the first one's fork and join cross it.
    #[test]
    fn legs_fork_into_lanes_and_join_back() {
        let rows = vec![
            Row::Node(" 1  one".into()),
            Row::Fork {
                leg: "a".into(),
                text: "    a: leg a".into(),
            },
            Row::Fork {
                leg: "b".into(),
                text: "    b: leg b".into(),
            },
            Row::Node(" 2  two".into()),
            Row::Join {
                legs: vec!["a".into()],
                text: "    a joins before 3".into(),
            },
            Row::Node(" 3  three".into()),
            Row::Join {
                legs: vec!["b".into()],
                text: "    b joins before 4".into(),
            },
            Row::Node(" 4  four".into()),
        ];
        assert_eq!(
            render("t", &rows, Charset::Unicode),
            [
                "t",
                "●       1  one",
                "├─●        a: leg a",
                "├─┼─●      b: leg b",
                "● │ │   2  two",
                "├─╯ │      a joins before 3",
                "●   │   3  three",
                "├───╯      b joins before 4",
                "●       4  four"
            ]
        );
        assert_eq!(
            render("t", &rows, Charset::Ascii),
            [
                "t",
                "*       1  one",
                "|-*        a: leg a",
                "|-+-*      b: leg b",
                "* | |   2  two",
                "|-' |      a joins before 3",
                "*   |   3  three",
                "|---'      b joins before 4",
                "*       4  four"
            ]
        );
    }

    /// Steps that run at the same time take a lane each between a fork and a
    /// join, each step's node and name in its own lane; a leg's lane passes
    /// right of them; a long name wraps under its own column.
    #[test]
    fn a_wave_gives_each_step_its_own_lane() {
        let rows = vec![
            Row::Fork {
                leg: "a".into(),
                text: "    a: leg".into(),
            },
            Row::Wave {
                head: "    wave 1 of 2:".into(),
                steps: vec![
                    "      one".into(),
                    format!("      {}", "two ".repeat(30).trim_end()),
                    "      three".into(),
                ],
            },
            Row::Wave {
                head: "    wave 2 of 2:".into(),
                steps: vec!["      alone".into()],
            },
            Row::Join {
                legs: vec!["a".into()],
                text: "    a joins".into(),
            },
        ];
        let drawn = render("t", &rows, Charset::Unicode);
        assert_eq!(drawn[1], "├─────●      a: leg");
        assert_eq!(drawn[2], "├─┬─╮ │      wave 1 of 2:");
        assert_eq!(drawn[3], "● │ │ │        one");
        assert!(
            drawn[4].starts_with("│ ● │ │        two two"),
            "{}",
            drawn[4]
        );
        assert!(drawn[5].starts_with("│ │ │ │          two"), "{}", drawn[5]);
        assert_eq!(drawn[6], "│ │ ● │        three");
        assert_eq!(drawn[7], "├─┴─╯ │");
        assert_eq!(drawn[8], "●     │      wave 2 of 2: alone");
        assert_eq!(drawn[9], "├─────╯      a joins");
        assert!(
            drawn.iter().all(|l| l.chars().count() <= WIDTH),
            "{drawn:?}"
        );
    }
}
