//! The types goat-edr-sensor's two halves share: the record the kernel half
//! submits to the ring buffer, the value of `SPIFFE_BY_CGROUP`, the key of
//! `WATCHED_INODES` and the struct of kernel offsets user space resolves from
//! BTF (docs/design/endpoint-detection.md, The SPIFFE-tagging component).
//!
//! Every type is `#[repr(C)]` with explicit padding, so the kernel half
//! (`bpfel-unknown-none`) and the user-space half (x86_64, aarch64) agree on
//! each byte. The layout tests at the bottom pin sizes and offsets.
//!
//! Licensed MIT OR GPL-2.0-only: the kernel half links it, and an eBPF
//! program that calls a GPL-only helper must carry a GPL-compatible license
//! (ADR 1338, Consequences).

#![no_std]

/// The longest SPIFFE ID the map holds, in bytes. A longer one is refused
/// when user space writes the map, and counted.
pub const SPIFFE_ID_MAX: usize = 254;

/// Entries in `SPIFFE_BY_CGROUP`. A full map is counted and alarms.
pub const SPIFFE_MAP_ENTRIES: u32 = 16_384;

/// Entries in `WATCHED_INODES`.
pub const WATCHED_MAP_ENTRIES: u32 = 4_096;

/// Bytes kept of an exec's file name or a process's command line.
pub const PATH_MAX_KEPT: usize = 256;

/// Bytes of the task's command name (`TASK_COMM_LEN`).
pub const COMM_LEN: usize = 16;

/// Ring buffer size in bytes; a power of two and a multiple of the page size.
pub const RING_BYTES: u32 = 1 << 22;

/// Directory the maps are pinned under.
pub const PIN_DIR: &str = "/sys/fs/bpf/goat";

/// An offset user space could not resolve on this kernel: the kernel half
/// leaves the field it would read empty.
pub const ABSENT: u32 = u32::MAX;

/// The value of `SPIFFE_BY_CGROUP`: a length and the ID's bytes.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct SpiffeId {
    pub len: u16,
    pub bytes: [u8; SPIFFE_ID_MAX],
}

impl SpiffeId {
    /// The map value for `id`, or `None` when it is empty or longer than
    /// [`SPIFFE_ID_MAX`].
    pub fn new(id: &str) -> Option<Self> {
        let b = id.as_bytes();
        if b.is_empty() || b.len() > SPIFFE_ID_MAX {
            return None;
        }
        let mut bytes = [0u8; SPIFFE_ID_MAX];
        bytes[..b.len()].copy_from_slice(b);
        Some(SpiffeId {
            len: b.len() as u16,
            bytes,
        })
    }

    /// The ID's bytes, or an empty slice when the length is zero or out of range.
    pub fn as_bytes(&self) -> &[u8] {
        let n = self.len as usize;
        if n > SPIFFE_ID_MAX {
            return &[];
        }
        &self.bytes[..n]
    }
}

/// The key of `WATCHED_INODES`: a file by its device and inode, as the
/// kernel numbers them (`super_block.s_dev`, `inode.i_ino`).
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct InodeKey {
    pub dev: u32,
    pub _pad: u32,
    pub ino: u64,
}

/// The kernel's `dev_t` for a device user space knows by major and minor:
/// `MKDEV(major, minor)`, 12 bits of major above 20 bits of minor.
pub const fn kernel_dev(major: u32, minor: u32) -> u32 {
    (major << 20) | (minor & 0xF_FFFF)
}

/// What the kernel half saw.
#[repr(u32)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    Exec = 1,
    Exit = 2,
    Connect = 3,
    Accept = 4,
    Open = 5,
}

impl Kind {
    pub fn from_u32(v: u32) -> Option<Kind> {
        Some(match v {
            1 => Kind::Exec,
            2 => Kind::Exit,
            3 => Kind::Connect,
            4 => Kind::Accept,
            5 => Kind::Open,
            _ => return None,
        })
    }

    /// The index of the kind's area in `DROPS`.
    pub fn area(self) -> Area {
        match self {
            Kind::Exec | Kind::Exit => Area::Process,
            Kind::Connect | Kind::Accept => Area::Network,
            Kind::Open => Area::File,
        }
    }
}

/// An area, as an index of the per-CPU drop counter `DROPS`.
#[repr(u32)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Area {
    Process = 0,
    Network = 1,
    File = 2,
}

/// The areas, in `DROPS` index order.
pub const AREAS: [Area; 3] = [Area::Process, Area::Network, Area::File];

impl Area {
    pub const fn name(self) -> &'static str {
        match self {
            Area::Process => "process",
            Area::Network => "network",
            Area::File => "file",
        }
    }
}

/// `AF_INET` and `AF_INET6`, as `sock_common.skc_family` holds them.
pub const AF_INET: u16 = 2;
pub const AF_INET6: u16 = 10;

/// One record in the ring buffer. The kernel half writes every field it
/// reads; `path` is a NUL-terminated string for `Exec`, empty otherwise.
#[repr(C)]
#[derive(Clone, Copy)]
pub struct Record {
    /// A [`Kind`].
    pub kind: u32,
    /// The process's real user id.
    pub uid: u32,
    /// `bpf_ktime_get_boot_ns()` when the hook ran.
    pub boot_ns: u64,
    /// `bpf_get_current_cgroup_id()`: the cgroup v2 id, equal to the inode
    /// number of the cgroup's directory under /sys/fs/cgroup.
    pub cgroup_id: u64,
    /// The thread group id (the process id user space sees).
    pub pid: u32,
    /// The parent's thread group id, 0 when it could not be read.
    pub ppid: u32,
    /// `Open`: the file's `f_flags`.
    pub flags: u32,
    /// `Connect`, `Accept`: `AF_INET` or `AF_INET6`.
    pub family: u16,
    pub _pad: u16,
    /// `Connect`, `Accept`: the local and remote ports, host byte order.
    pub local_port: u16,
    pub remote_port: u16,
    /// The low 32 bits of the task's `self_exec_id`, which each exec
    /// increments: an `Exit` whose value differs from its process's last
    /// `Exec` record followed an exec whose record was lost. 0 when unread.
    pub exec_id: u32,
    /// `Open`: the inode the watched-inodes map matched.
    pub inode: InodeKey,
    /// `Connect`, `Accept`: addresses; IPv4 in the first four bytes.
    pub local_addr: [u8; 16],
    pub remote_addr: [u8; 16],
    pub comm: [u8; COMM_LEN],
    /// The SPIFFE ID from `SPIFFE_BY_CGROUP`; length 0 when the cgroup has no entry.
    pub spiffe: SpiffeId,
    /// `Exec`: the file name the tracepoint gives.
    pub path: [u8; PATH_MAX_KEPT],
}

/// Byte offsets into kernel structs, resolved by user space from the
/// kernel's BTF and written into the single entry of `OFFSETS`: Aya's Rust
/// programs get no CO-RE field relocations. [`ABSENT`] marks an offset this
/// kernel does not have.
#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct Offsets {
    /// `task_struct.real_parent`, `task_struct.tgid`.
    pub task_real_parent: u32,
    pub task_tgid: u32,
    /// `sock_common` members; `struct sock` begins with `__sk_common`.
    pub skc_family: u32,
    pub skc_daddr: u32,
    pub skc_rcv_saddr: u32,
    pub skc_dport: u32,
    pub skc_num: u32,
    pub skc_v6_daddr: u32,
    pub skc_v6_rcv_saddr: u32,
    /// `file.f_inode`, `file.f_flags`, `inode.i_ino`, `inode.i_sb`, `super_block.s_dev`.
    pub file_inode: u32,
    pub file_flags: u32,
    pub inode_ino: u32,
    pub inode_sb: u32,
    pub sb_dev: u32,
    /// The `filename` `__data_loc` field of `sched_process_exec`'s record,
    /// from the tracepoint's `format` file.
    pub exec_filename_loc: u32,
    /// `inet_csk_accept`'s parameter count, which changed in 6.10: the index
    /// of its return value among an fexit program's arguments. User space
    /// picks the accept program by it; the programs do not read it.
    pub accept_ret_index: u32,
    /// `task_struct.signal` and `signal_struct.live` (an `atomic_t`, its
    /// counter first): the exit program reports a process when its last
    /// thread exits, as `live` reaches 0. [`ABSENT`] falls back to the
    /// thread group leader's exit.
    pub task_signal: u32,
    pub signal_live: u32,
    /// `task_struct.self_exec_id`, for [`Record::exec_id`].
    pub task_self_exec_id: u32,
}

// SAFETY: each type is #[repr(C)], plain old data, with every byte a named
// field, so any bit pattern of its size is a valid value.
#[cfg(feature = "user")]
mod pod {
    unsafe impl aya::Pod for super::SpiffeId {}
    unsafe impl aya::Pod for super::InodeKey {}
    unsafe impl aya::Pod for super::Offsets {}
}

#[cfg(test)]
mod tests {
    use super::*;
    use core::mem::{offset_of, size_of};

    #[test]
    fn layouts_are_the_same_on_every_target() {
        assert_eq!(size_of::<SpiffeId>(), 256);
        assert_eq!(size_of::<InodeKey>(), 16);
        assert_eq!(size_of::<Offsets>(), 19 * 4);
        assert_eq!(offset_of!(Record, boot_ns), 8);
        assert_eq!(offset_of!(Record, cgroup_id), 16);
        assert_eq!(offset_of!(Record, local_port), 40);
        assert_eq!(offset_of!(Record, exec_id), 44);
        assert_eq!(offset_of!(Record, inode), 48);
        assert_eq!(offset_of!(Record, local_addr), 64);
        assert_eq!(offset_of!(Record, comm), 96);
        assert_eq!(offset_of!(Record, spiffe), 112);
        assert_eq!(offset_of!(Record, path), 368);
        // No byte of padding the compiler chose: every byte is a named field.
        assert_eq!(size_of::<Record>(), 624);
    }

    #[test]
    fn a_spiffe_id_longer_than_the_map_holds_is_refused() {
        assert!(SpiffeId::new("").is_none());
        let max = [b'a'; SPIFFE_ID_MAX];
        let max = core::str::from_utf8(&max).unwrap();
        assert_eq!(SpiffeId::new(max).unwrap().as_bytes().len(), SPIFFE_ID_MAX);
        let over = [b'a'; SPIFFE_ID_MAX + 1];
        assert!(SpiffeId::new(core::str::from_utf8(&over).unwrap()).is_none());
        let id = SpiffeId::new("spiffe://zagros.example/portal").unwrap();
        assert_eq!(id.as_bytes(), b"spiffe://zagros.example/portal");
    }

    #[test]
    fn kernel_dev_is_mkdev() {
        assert_eq!(kernel_dev(8, 1), (8 << 20) | 1);
        assert_eq!(kernel_dev(259, 0x12345), (259 << 20) | 0x12345);
    }

    #[test]
    fn every_kind_has_an_area_and_round_trips() {
        for k in [
            Kind::Exec,
            Kind::Exit,
            Kind::Connect,
            Kind::Accept,
            Kind::Open,
        ] {
            assert_eq!(Kind::from_u32(k as u32), Some(k));
            assert!(AREAS.contains(&k.area()));
        }
        assert_eq!(Kind::from_u32(0), None);
        assert_eq!(Kind::from_u32(6), None);
    }
}
