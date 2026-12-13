//! osquery: the results log of `osqueryd` (`/var/log/osquery/osqueryd.results.log`).
//!
//! A differential result line (`{"name", "columns", "action": "added"|"removed",
//! "unixTime"}`) becomes one `state`/`changed` event; a batched line
//! (`"diffResults": {"added": [...], "removed": [...]}`) becomes one event per
//! row. A snapshot line, and anything else, is untranslated.

use serde_json::{Map, Value};

use crate::adapter::{Adapter, Ctx};
use crate::clock;
use crate::event::{Area, Change, Event, State};

#[derive(Debug, Default)]
pub struct Osquery;

fn time_of(rec: &Map<String, Value>) -> Option<String> {
    let secs = match rec.get("unixTime")? {
        Value::Number(n) => n.as_i64()?,
        Value::String(s) => s.parse().ok()?,
        _ => return None,
    };
    Some(clock::rfc3339(secs, 0))
}

fn change_of(action: &str) -> Option<Change> {
    match action {
        "added" => Some(Change::Added),
        "removed" => Some(Change::Removed),
        _ => None,
    }
}

fn state_event(
    ctx: &mut Ctx,
    time: &str,
    table: &str,
    change: Change,
    row: &Value,
) -> Option<Event> {
    let row = row.as_object()?.clone();
    let mut e = ctx.event(time.to_string(), Area::State, "changed");
    e.state = Some(State {
        table: table.to_string(),
        change,
        row,
    });
    Some(e)
}

fn translate(rec: &Map<String, Value>, ctx: &mut Ctx) -> Option<Vec<Event>> {
    let table = rec.get("name")?.as_str()?;
    let time = time_of(rec)?;
    if let Some(Value::Object(diff)) = rec.get("diffResults") {
        let mut out = Vec::new();
        for (action, rows) in diff {
            let change = change_of(action)?;
            for row in rows.as_array()? {
                out.push(state_event(ctx, &time, table, change, row)?);
            }
        }
        return Some(out);
    }
    let change = change_of(rec.get("action")?.as_str()?)?;
    Some(vec![state_event(
        ctx,
        &time,
        table,
        change,
        rec.get("columns")?,
    )?])
}

impl Adapter for Osquery {
    fn translate_line(&mut self, line: &str, ctx: &mut Ctx) -> Vec<Event> {
        let rec = match serde_json::from_str::<Value>(line) {
            Ok(Value::Object(m)) => m,
            _ => return vec![ctx.untranslated_line(line)],
        };
        if let Some(events) = translate(&rec, ctx) {
            return events;
        }
        let time = time_of(&rec);
        vec![ctx.untranslated(time, Value::Object(rec))]
    }
}
