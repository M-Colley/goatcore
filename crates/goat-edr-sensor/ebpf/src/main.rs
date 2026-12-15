//! The kernel half of goat-edr-sensor (docs/design/endpoint-detection.md,
//! The SPIFFE-tagging component). Written from the kernel's BPF
//! documentation and Aya's; no code is taken from another sensor.
//!
//! Every attachment is a tracing attachment: none can block or change a call.
//! On each hooked event the program reads the current cgroup id, looks it up
//! in `SPIFFE_BY_CGROUP`, and submits a `Record` carrying the SPIFFE ID to
//! `EVENTS`. A full ring buffer increments `DROPS` for the event's area.
//!
//! Kernel struct members are read at offsets user space resolved from BTF
//! (`OFFSETS`): Aya's Rust programs get no CO-RE field relocations.

#![no_std]
#![no_main]

use core::ffi::c_void;
use core::mem::size_of;

use aya_ebpf::{
    helpers::{
        bpf_get_current_comm, bpf_get_current_pid_tgid, bpf_get_current_uid_gid,
        bpf_probe_read_kernel, gen,
    },
    macros::{fentry, fexit, map, tracepoint},
    maps::{Array, HashMap, PerCpuArray, RingBuf},
    programs::{FEntryContext, FExitContext, TracePointContext},
    EbpfContext,
};
use goat_edr_sensor_common::{
    Area, InodeKey, Kind, Offsets, Record, SpiffeId, ABSENT, AF_INET, AF_INET6, PATH_MAX_KEPT,
    RING_BYTES, SPIFFE_MAP_ENTRIES, WATCHED_MAP_ENTRIES,
};

/// GPL-compatible, as programs calling GPL-only helpers must be (ADR 1338).
#[no_mangle]
#[link_section = "license"]
pub static LICENSE: [u8; 13] = *b"Dual MIT/GPL\0";

#[map]
static EVENTS: RingBuf = RingBuf::with_byte_size(RING_BYTES, 0);

/// cgroup v2 id -> SPIFFE ID. Pinned under /sys/fs/bpf/goat/; only user space writes it.
#[map]
static SPIFFE_BY_CGROUP: HashMap<u64, SpiffeId> = HashMap::pinned(SPIFFE_MAP_ENTRIES, 0);

/// The files whose opens are reported, by device and inode.
#[map]
static WATCHED_INODES: HashMap<InodeKey, u8> = HashMap::with_max_entries(WATCHED_MAP_ENTRIES, 0);

#[map]
static OFFSETS: Array<Offsets> = Array::with_max_entries(1, 0);

/// Records lost to a full ring buffer, per CPU, indexed by `Area`.
#[map]
static DROPS: PerCpuArray<u64> = PerCpuArray::with_max_entries(3, 0);

/// Reads a `T` at `base + off` from kernel memory; `None` for an absent
/// offset, a null base or a fault.
#[inline(always)]
fn read<T>(base: *const u8, off: u32) -> Option<T> {
    if off == ABSENT || base.is_null() {
        return None;
    }
    // SAFETY: bpf_probe_read_kernel faults safely on a bad address.
    unsafe { bpf_probe_read_kernel(base.wrapping_add(off as usize) as *const T).ok() }
}

#[inline(always)]
fn dropped(area: Area) {
    if let Some(p) = DROPS.get_ptr_mut(area as u32) {
        // SAFETY: a per-CPU slot, written only by this CPU.
        unsafe { *p += 1 };
    }
}

/// What the event-specific part of a record holds; filled before the ring
/// buffer is reserved, so that a reserved record is always submitted.
#[derive(Clone, Copy)]
struct Detail {
    flags: u32,
    family: u16,
    local_port: u16,
    remote_port: u16,
    inode: InodeKey,
    local_addr: [u8; 16],
    remote_addr: [u8; 16],
}

const NO_DETAIL: Detail = Detail {
    flags: 0,
    family: 0,
    local_port: 0,
    remote_port: 0,
    inode: InodeKey {
        dev: 0,
        _pad: 0,
        ino: 0,
    },
    local_addr: [0; 16],
    remote_addr: [0; 16],
};

/// Reserves, fills and submits one record. `exec_name` is the address of
/// the exec tracepoint's file name, when there is one.
#[inline(always)]
fn emit(kind: Kind, o: &Offsets, d: &Detail, exec_name: *const u8) {
    let pid_tgid = bpf_get_current_pid_tgid();
    // SAFETY: helpers without arguments, callable from any tracing program.
    let (cgroup_id, boot_ns, task) = unsafe {
        (
            gen::bpf_get_current_cgroup_id(),
            gen::bpf_ktime_get_boot_ns(),
            gen::bpf_get_current_task() as *const u8,
        )
    };
    let ppid = read::<*const u8>(task, o.task_real_parent)
        .and_then(|parent| read::<u32>(parent, o.task_tgid))
        .unwrap_or(0);
    let comm = bpf_get_current_comm().unwrap_or([0; 16]);
    // SAFETY: the element stays this cgroup's for the whole copy below.
    // User space never replaces an entry (it inserts with BPF_NOEXIST), and
    // deletes one only after the cgroup's directory is removed, which the
    // kernel allows only once no task is in it; the current task is still
    // in its cgroup here, even in sched_process_exit (cgroup_exit runs
    // later in do_exit). So no write can free or reuse the element mid-copy.
    let spiffe = unsafe { SPIFFE_BY_CGROUP.get(&cgroup_id) };

    let Some(mut entry) = EVENTS.reserve::<Record>(0) else {
        dropped(kind.area());
        return;
    };
    let r = entry.as_mut_ptr();
    // SAFETY: r points at a reserved Record in the ring buffer; every field
    // is written before submit.
    unsafe {
        (*r).kind = kind as u32;
        (*r).uid = bpf_get_current_uid_gid() as u32;
        (*r).boot_ns = boot_ns;
        (*r).cgroup_id = cgroup_id;
        (*r).pid = (pid_tgid >> 32) as u32;
        (*r).ppid = ppid;
        (*r).flags = d.flags;
        (*r).family = d.family;
        (*r)._pad = 0;
        (*r).local_port = d.local_port;
        (*r).remote_port = d.remote_port;
        (*r).exec_id = read::<u32>(task, o.task_self_exec_id).unwrap_or(0);
        (*r).inode = d.inode;
        (*r).local_addr = d.local_addr;
        (*r).remote_addr = d.remote_addr;
        (*r).comm = comm;
        match spiffe {
            Some(v) => {
                gen::bpf_probe_read_kernel(
                    &mut (*r).spiffe as *mut SpiffeId as *mut c_void,
                    size_of::<SpiffeId>() as u32,
                    v as *const SpiffeId as *const c_void,
                );
            }
            None => (*r).spiffe.len = 0,
        }
        (*r).path[0] = 0;
        if !exec_name.is_null() {
            gen::bpf_probe_read_kernel_str(
                &mut (*r).path as *mut [u8; PATH_MAX_KEPT] as *mut c_void,
                PATH_MAX_KEPT as u32,
                exec_name as *const c_void,
            );
        }
    }
    entry.submit(0);
}

#[tracepoint]
pub fn exec(ctx: TracePointContext) -> u32 {
    let Some(o) = OFFSETS.get(0) else { return 0 };
    let mut name: *const u8 = core::ptr::null();
    if o.exec_filename_loc != ABSENT {
        // SAFETY: read_at reads the tracepoint record with bpf_probe_read.
        if let Ok(loc) = unsafe { ctx.read_at::<u32>(o.exec_filename_loc as usize) } {
            // A __data_loc field: the low 16 bits are the string's offset in the record.
            name = (ctx.as_ptr() as *const u8).wrapping_add((loc & 0xFFFF) as usize);
        }
    }
    emit(Kind::Exec, o, &NO_DETAIL, name);
    0
}

/// Whether the exiting thread ends its process. do_exit decrements
/// `signal->live` before this tracepoint, so the last thread out reads 0,
/// even when the leader called pthread_exit earlier. Threads that exit
/// together can each read 0; the adapter names the first such exit and
/// leaves the rest untranslated. Without the offsets, the leader's exit
/// stands for the process.
#[inline(always)]
fn group_dead(o: &Offsets) -> bool {
    // SAFETY: a helper without arguments.
    let task = unsafe { gen::bpf_get_current_task() } as *const u8;
    match read::<*const u8>(task, o.task_signal).and_then(|s| read::<i32>(s, o.signal_live)) {
        Some(live) => live == 0,
        None => {
            let pid_tgid = bpf_get_current_pid_tgid();
            pid_tgid as u32 == (pid_tgid >> 32) as u32
        }
    }
}

#[tracepoint]
pub fn exit(_ctx: TracePointContext) -> u32 {
    let Some(o) = OFFSETS.get(0) else { return 0 };
    // A thread's exit is not the process's.
    if !group_dead(o) {
        return 0;
    }
    emit(Kind::Exit, o, &NO_DETAIL, core::ptr::null());
    0
}

#[fentry(function = "security_file_open")]
pub fn file_open(ctx: FEntryContext) -> u32 {
    let Some(o) = OFFSETS.get(0) else { return 0 };
    // SAFETY: security_file_open(struct file *file).
    let file: *const u8 = unsafe { ctx.arg(0) };
    let Some(inode) = read::<*const u8>(file, o.file_inode) else {
        return 0;
    };
    let Some(ino) = read::<u64>(inode, o.inode_ino) else {
        return 0;
    };
    let Some(sb) = read::<*const u8>(inode, o.inode_sb) else {
        return 0;
    };
    let Some(dev) = read::<u32>(sb, o.sb_dev) else {
        return 0;
    };
    let key = InodeKey { dev, _pad: 0, ino };
    // SAFETY: a lookup only.
    if unsafe { WATCHED_INODES.get(&key) }.is_none() {
        return 0;
    }
    let mut d = NO_DETAIL;
    d.inode = key;
    d.flags = read::<u32>(file, o.file_flags).unwrap_or(0);
    emit(Kind::Open, o, &d, core::ptr::null());
    0
}

/// The record of a connected or accepted socket: both ends, from `sock_common`.
#[inline(always)]
fn socket(kind: Kind, sk: *const u8, o: &Offsets) {
    let Some(family) = read::<u16>(sk, o.skc_family) else {
        return;
    };
    let mut d = NO_DETAIL;
    d.family = family;
    d.local_port = read::<u16>(sk, o.skc_num).unwrap_or(0);
    d.remote_port = u16::from_be(read::<u16>(sk, o.skc_dport).unwrap_or(0));
    if family == AF_INET {
        let l = read::<[u8; 4]>(sk, o.skc_rcv_saddr).unwrap_or([0; 4]);
        let r = read::<[u8; 4]>(sk, o.skc_daddr).unwrap_or([0; 4]);
        d.local_addr = [l[0], l[1], l[2], l[3], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
        d.remote_addr = [r[0], r[1], r[2], r[3], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
    } else if family == AF_INET6 {
        d.local_addr = read::<[u8; 16]>(sk, o.skc_v6_rcv_saddr).unwrap_or([0; 16]);
        d.remote_addr = read::<[u8; 16]>(sk, o.skc_v6_daddr).unwrap_or([0; 16]);
    } else {
        return;
    }
    emit(kind, o, &d, core::ptr::null());
}

#[fexit(function = "tcp_connect")]
pub fn connect(ctx: FExitContext) -> u32 {
    // SAFETY: int tcp_connect(struct sock *sk): the return value follows the argument.
    let (sk, ret): (*const u8, i32) = unsafe { (ctx.arg(0), ctx.arg(1)) };
    if ret != 0 {
        return 0;
    }
    let Some(o) = OFFSETS.get(0) else { return 0 };
    socket(Kind::Connect, sk, o);
    0
}

fn accepted(sk: *const u8) -> u32 {
    if sk.is_null() {
        return 0;
    }
    let Some(o) = OFFSETS.get(0) else { return 0 };
    socket(Kind::Accept, sk, o);
    0
}

// The return value (the new socket) follows the parameters, whose count
// changed in 6.10, and a tracing program reads its context only at constant
// offsets. So there is one program per prototype; user space loads the one
// that matches the running kernel's BTF and leaves the other unloaded.

/// `struct sock *inet_csk_accept(struct sock *sk, struct proto_accept_arg *arg)`, 6.10 and later.
#[fexit(function = "inet_csk_accept")]
pub fn accept2(ctx: FExitContext) -> u32 {
    // SAFETY: two parameters, so the return value is argument 2.
    accepted(unsafe { ctx.arg(2) })
}

/// `struct sock *inet_csk_accept(struct sock *sk, int flags, int *err, bool kern)`, before 6.10.
#[fexit(function = "inet_csk_accept")]
pub fn accept4(ctx: FExitContext) -> u32 {
    // SAFETY: four parameters, so the return value is argument 4.
    accepted(unsafe { ctx.arg(4) })
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    loop {}
}
