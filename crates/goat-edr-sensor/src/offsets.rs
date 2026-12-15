//! The kernel offsets the kernel half reads, resolved on this host: struct
//! members from BTF, the exec tracepoint's file name field from its
//! `format` file, and `inet_csk_accept`'s return value index from its
//! prototype.

use anyhow::{Context, Result};

use goat_edr_sensor_common::{Offsets, ABSENT};

use crate::btf::Btf;

/// The tracepoint `format` file of `sched_process_exec`, under tracefs.
pub const EXEC_FORMAT: [&str; 2] = [
    "/sys/kernel/tracing/events/sched/sched_process_exec/format",
    "/sys/kernel/debug/tracing/events/sched/sched_process_exec/format",
];

/// Members the sensor cannot run without. The IPv6 members are optional:
/// a kernel built without IPv6 lacks them and its events carry IPv4 only.
const REQUIRED: &[(&str, &str)] = &[
    ("task_struct", "real_parent"),
    ("task_struct", "tgid"),
    ("sock_common", "skc_family"),
    ("sock_common", "skc_daddr"),
    ("sock_common", "skc_rcv_saddr"),
    ("sock_common", "skc_dport"),
    ("sock_common", "skc_num"),
    ("file", "f_inode"),
    ("file", "f_flags"),
    ("inode", "i_ino"),
    ("inode", "i_sb"),
    ("super_block", "s_dev"),
];

/// Every offset from BTF; the exec file name field is left [`ABSENT`] for
/// [`exec_filename_loc`] to fill. Errs naming the first required member or
/// function this kernel lacks.
pub fn from_btf(btf: &Btf) -> Result<Offsets> {
    let get = |s: &str, m: &str| -> Result<u32> {
        btf.member_offset(s, m)
            .with_context(|| format!("this kernel's BTF has no {s}.{m}"))
    };
    for (s, m) in REQUIRED {
        get(s, m)?;
    }
    let opt = |s: &str, m: &str| btf.member_offset(s, m).unwrap_or(ABSENT);
    let accept = btf
        .func_params("inet_csk_accept")
        .context("this kernel's BTF has no function inet_csk_accept")?;
    Ok(Offsets {
        task_real_parent: get("task_struct", "real_parent")?,
        task_tgid: get("task_struct", "tgid")?,
        skc_family: get("sock_common", "skc_family")?,
        skc_daddr: get("sock_common", "skc_daddr")?,
        skc_rcv_saddr: get("sock_common", "skc_rcv_saddr")?,
        skc_dport: get("sock_common", "skc_dport")?,
        skc_num: get("sock_common", "skc_num")?,
        skc_v6_daddr: opt("sock_common", "skc_v6_daddr"),
        skc_v6_rcv_saddr: opt("sock_common", "skc_v6_rcv_saddr"),
        file_inode: get("file", "f_inode")?,
        file_flags: get("file", "f_flags")?,
        inode_ino: get("inode", "i_ino")?,
        inode_sb: get("inode", "i_sb")?,
        sb_dev: get("super_block", "s_dev")?,
        exec_filename_loc: ABSENT,
        accept_ret_index: accept,
        task_signal: opt("task_struct", "signal"),
        signal_live: opt("signal_struct", "live"),
        task_self_exec_id: opt("task_struct", "self_exec_id"),
    })
}

/// The offset of `sched_process_exec`'s `__data_loc char[] filename` field,
/// from the tracepoint's `format` text, e.g.
/// `field:__data_loc char[] filename;<TAB>offset:8;<TAB>size:4;<TAB>signed:0;`
/// (the separators are tabs).
pub fn exec_filename_loc(format: &str) -> Option<u32> {
    format.lines().find_map(|line| {
        let mut parts = line.trim().split(';').map(str::trim);
        let field = parts.next()?.strip_prefix("field:")?;
        if !field.starts_with("__data_loc") || field.rsplit(' ').next()? != "filename" {
            return None;
        }
        parts.find_map(|p| p.strip_prefix("offset:")?.parse().ok())
    })
}

/// [`exec_filename_loc`] from the first tracefs mount that has the file.
pub fn read_exec_filename_loc() -> Result<u32> {
    for p in EXEC_FORMAT {
        if let Ok(text) = std::fs::read_to_string(p) {
            return exec_filename_loc(&text)
                .with_context(|| format!("{p} has no __data_loc filename field"));
        }
    }
    anyhow::bail!(
        "tracefs is not mounted: neither {} nor {} can be read",
        EXEC_FORMAT[0],
        EXEC_FORMAT[1]
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::btf::build::Builder;

    const FORMAT: &str = "name: sched_process_exec
ID: 312
format:
\tfield:unsigned short common_type;\toffset:0;\tsize:2;\tsigned:0;
\tfield:unsigned char common_flags;\toffset:2;\tsize:1;\tsigned:0;
\tfield:unsigned char common_preempt_count;\toffset:3;\tsize:1;\tsigned:0;
\tfield:int common_pid;\toffset:4;\tsize:4;\tsigned:1;

\tfield:__data_loc char[] filename;\toffset:8;\tsize:4;\tsigned:0;
\tfield:pid_t pid;\toffset:12;\tsize:4;\tsigned:1;
\tfield:pid_t old_pid;\toffset:16;\tsize:4;\tsigned:1;
";

    #[test]
    fn the_exec_file_name_field_is_found_in_the_format_text() {
        assert_eq!(exec_filename_loc(FORMAT), Some(8));
        assert_eq!(
            exec_filename_loc(&FORMAT.replace("filename", "fname")),
            None
        );
    }

    fn kernel(with_v6: bool, accept_params: usize) -> Btf {
        let mut b = Builder::new();
        let u32t = b.int("unsigned int", 4);
        let mut sk = vec![
            ("skc_daddr", u32t, 0),
            ("skc_rcv_saddr", u32t, 32),
            ("skc_dport", u32t, 96),
            ("skc_num", u32t, 112),
            ("skc_family", u32t, 128),
        ];
        if with_v6 {
            sk.push(("skc_v6_daddr", u32t, 56 * 8));
            sk.push(("skc_v6_rcv_saddr", u32t, 72 * 8));
        }
        b.composite(false, "sock_common", 136, &sk);
        b.composite(
            false,
            "task_struct",
            4096,
            &[
                ("real_parent", u32t, 2440 * 8),
                ("tgid", u32t, 2400 * 8),
                ("signal", u32t, 3000 * 8),
                ("self_exec_id", u32t, 3100 * 8),
            ],
        );
        b.composite(false, "signal_struct", 1024, &[("live", u32t, 4 * 8)]);
        b.composite(
            false,
            "file",
            256,
            &[("f_flags", u32t, 64), ("f_inode", u32t, 32 * 8)],
        );
        b.composite(
            false,
            "inode",
            600,
            &[("i_sb", u32t, 40 * 8), ("i_ino", u32t, 64 * 8)],
        );
        b.composite(false, "super_block", 1000, &[("s_dev", u32t, 16 * 8)]);
        b.func("inet_csk_accept", &vec![u32t; accept_params]);
        Btf::parse(&b.finish()).unwrap()
    }

    #[test]
    fn offsets_resolve_and_the_accept_return_index_follows_the_prototype() {
        let o = from_btf(&kernel(true, 2)).unwrap();
        assert_eq!(o.task_tgid, 2400);
        assert_eq!(o.task_real_parent, 2440);
        assert_eq!(o.skc_family, 16);
        assert_eq!(o.skc_v6_daddr, 56);
        assert_eq!(o.inode_ino, 64);
        assert_eq!(o.sb_dev, 16);
        assert_eq!(o.accept_ret_index, 2);
        assert_eq!(o.exec_filename_loc, ABSENT);
        assert_eq!((o.task_signal, o.signal_live), (3000, 4));
        assert_eq!(o.task_self_exec_id, 3100);
        // Before 6.10: inet_csk_accept(sk, flags, err, kern).
        assert_eq!(from_btf(&kernel(true, 4)).unwrap().accept_ret_index, 4);
    }

    #[test]
    fn a_kernel_without_ipv6_members_runs_with_ipv4_only() {
        let o = from_btf(&kernel(false, 2)).unwrap();
        assert_eq!(o.skc_v6_daddr, ABSENT);
        assert_eq!(o.skc_v6_rcv_saddr, ABSENT);
    }

    #[test]
    fn a_kernel_missing_a_required_member_is_refused_by_name() {
        let mut b = Builder::new();
        let u32t = b.int("unsigned int", 4);
        b.composite(false, "task_struct", 4096, &[("tgid", u32t, 0)]);
        let e = from_btf(&Btf::parse(&b.finish()).unwrap())
            .unwrap_err()
            .to_string();
        assert!(e.contains("task_struct.real_parent"), "{e}");
    }
}
