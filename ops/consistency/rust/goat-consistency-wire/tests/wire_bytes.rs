// SPDX-License-Identifier: Apache-2.0
//! The messages the rollup meter sends have the bytes Google's protobuf makes
//! for them (proto/events/golden/event-wire.tsv), so nodes on different
//! versions read each other during a rollout.

use goat_consistency_wire::{ConsistencyReportV1, EnvHealthV1};
use prost::Message;

fn holds<M: Message + Default>(case: &str) {
    let want = include_str!("../../../../../proto/events/golden/event-wire.tsv")
        .lines()
        .find(|l| l.split('\t').next() == Some(case))
        .unwrap_or_else(|| panic!("no case {case:?} in event-wire.tsv"))
        .split('\t')
        .nth(2)
        .unwrap();
    let bytes: Vec<u8> = (0..want.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&want[i..i + 2], 16).unwrap())
        .collect();
    let got = M::decode(bytes.as_slice()).unwrap().encode_to_vec();
    assert_eq!(got, bytes, "{case}");
}

#[test]
fn sent_messages_keep_the_golden_wire_bytes() {
    holds::<ConsistencyReportV1>("ConsistencyReportV1");
    holds::<ConsistencyReportV1>("ConsistencyReportV1, empty rows");
    holds::<EnvHealthV1>("EnvHealthV1/consistency");
}
