//! What every adapter shares: the trait, and the context that stamps an event
//! with its id, sensor and host and counts what could not be translated.

use serde_json::{Map, Value};

use crate::clock::{self, Ids};
use crate::event::{self, Area, Event, Host, Kind, Sensor, SensorName, Severity, Workload};

/// The adapter's version, in every event's `sensor.adapter`. Raised when a
/// mapping changes what an adapter emits for the same record, and with every
/// action added to the schema: `sensor.adapter` names the action set an event
/// was written against (docs/design/endpoint-detection.md, Rules for the schema).
pub const ADAPTER_VERSION: &str = "2";

/// One sensor's adapter: reads the sensor's records one line at a time.
pub trait Adapter {
    /// The events one line of the sensor's file yields. A line may yield
    /// nothing yet (a record of a multi-record event) or several events.
    fn translate_line(&mut self, line: &str, ctx: &mut Ctx) -> Vec<Event>;

    /// Events held back waiting for more lines, given up on now.
    fn flush(&mut self, _ctx: &mut Ctx) -> Vec<Event> {
        Vec::new()
    }

    /// A line already written into an event by an earlier run, not handed to
    /// `translate_line` again: it still counts as read, as held records age
    /// by lines read. May give up held events, as a line read does.
    fn skip_line(&mut self, _ctx: &mut Ctx) -> Vec<Event> {
        Vec::new()
    }

    /// The lines already read that are held back, not yet in any event, in
    /// ascending order. A line is numbered by how many lines were handed to
    /// `translate_line` or `skip_line` before it.
    fn held(&self) -> Vec<u64> {
        Vec::new()
    }
}

/// Per sensor: the fixed parts of its events, and its counters.
pub struct Ctx {
    pub sensor: Sensor,
    pub host: Host,
    pub ids: Ids,
    /// Records kept as `kind: untranslated` since start.
    pub untranslated: u64,
}

impl Ctx {
    pub fn new(name: SensorName, version: &str, host: Host) -> Self {
        Ctx {
            sensor: Sensor {
                name,
                version: version.to_string(),
                adapter: ADAPTER_VERSION.to_string(),
            },
            host,
            ids: Ids::new(),
            untranslated: 0,
        }
    }

    /// A translated event of `area`/`action` at `time`, other fields empty.
    pub fn event(&mut self, time: String, area: Area, action: &'static str) -> Event {
        let mut e = self.base(time, Kind::Event);
        e.area = Some(area);
        e.action = Some(action);
        e
    }

    /// A record the adapter could not read, kept in `raw` and counted.
    pub fn untranslated(&mut self, time: Option<String>, raw: Value) -> Event {
        self.untranslated += 1;
        let time = time.unwrap_or_else(|| {
            let (s, ns) = clock::now();
            clock::rfc3339(s, ns)
        });
        let raw = match raw {
            Value::Object(_) => raw,
            other => {
                let mut m = Map::new();
                m.insert("record".into(), other);
                Value::Object(m)
            }
        };
        let mut e = self.base(time, Kind::Untranslated);
        e.raw = Some(event::bounded_raw(raw));
        e
    }

    /// A line that is not a record at all.
    pub fn untranslated_line(&mut self, line: &str) -> Event {
        let mut m = Map::new();
        m.insert("line".into(), Value::from(line));
        self.untranslated(None, Value::Object(m))
    }

    fn base(&mut self, time: String, kind: Kind) -> Event {
        Event {
            schema: event::SCHEMA_ID,
            id: self.ids.new_id(),
            time,
            kind,
            area: None,
            action: None,
            severity: None::<Severity>,
            sensor: self.sensor.clone(),
            host: self.host.clone(),
            workload: Workload::default(),
            process: None,
            file: None,
            network: None,
            state: None,
            audit: None,
            raw: None,
        }
    }
}
