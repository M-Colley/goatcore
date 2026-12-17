//! goat-edr: the goat layer on an endpoint (docs/design/endpoint-detection.md).
//!
//! Built: the event schema, one adapter per sensor (Falco, auditd, osquery
//! and goat's own kernel sensor, goat-edr-sensor) and the file writer. The identity resolver and the rule engine are designed
//! and not built: events carry `workload.identity_source: none` and the
//! container id where the sensor gives it.

pub mod adapter;
pub mod auditd;
pub mod clock;
pub mod config;
pub mod event;
pub mod exercise;
pub mod exercise_plan;
pub mod falco;
pub mod goat_sensor;
pub mod metrics;
pub mod osquery;
pub mod tail;

use adapter::Adapter;
use event::SensorName;

/// The event schema, `goat.edr.event/v1`, as JSON Schema draft 7.
pub const SCHEMA: &str = include_str!("../schema/goat.edr.event-v1.schema.json");

/// The adapter for a sensor.
pub fn adapter_for(name: SensorName) -> Box<dyn Adapter> {
    match name {
        SensorName::Falco => Box::new(falco::Falco),
        SensorName::Auditd => Box::new(auditd::Auditd::default()),
        SensorName::Osquery => Box::new(osquery::Osquery),
        SensorName::GoatSensor => Box::new(goat_sensor::GoatSensor::default()),
    }
}
