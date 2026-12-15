//! A reader for the kernel's BTF (`/sys/kernel/btf/vmlinux`), enough to
//! resolve the byte offset of a struct member and the parameter count of a
//! kernel function. Written from the kernel's BTF format description
//! (Documentation/bpf/btf.rst): a header, a type section and a string
//! section, in the host's byte order.
//!
//! Aya's Rust programs get no CO-RE field relocations, so user space reads
//! the offsets here and hands them to the kernel half in `OFFSETS`.

use std::collections::HashMap;

use anyhow::{bail, ensure, Context, Result};

const MAGIC: u16 = 0xEB9F;

const KIND_INT: u32 = 1;
const KIND_PTR: u32 = 2;
const KIND_ARRAY: u32 = 3;
const KIND_STRUCT: u32 = 4;
const KIND_UNION: u32 = 5;
const KIND_ENUM: u32 = 6;
const KIND_FWD: u32 = 7;
const KIND_TYPEDEF: u32 = 8;
const KIND_VOLATILE: u32 = 9;
const KIND_CONST: u32 = 10;
const KIND_RESTRICT: u32 = 11;
const KIND_FUNC: u32 = 12;
const KIND_FUNC_PROTO: u32 = 13;
const KIND_VAR: u32 = 14;
const KIND_DATASEC: u32 = 15;
const KIND_FLOAT: u32 = 16;
const KIND_DECL_TAG: u32 = 17;
const KIND_TYPE_TAG: u32 = 18;
const KIND_ENUM64: u32 = 19;

/// A struct or union member: its name, its type and its offset in bits.
#[derive(Debug, Clone)]
struct Member {
    name: u32,
    ty: u32,
    bit_offset: u32,
}

#[derive(Debug, Clone)]
enum Type {
    /// A struct or union.
    Composite {
        members: Vec<Member>,
    },
    /// typedef, const, volatile, restrict, type tag: points at another type.
    Alias {
        ty: u32,
    },
    /// A function: its name's prototype.
    Func {
        proto: u32,
    },
    /// A function prototype: its parameter count.
    Proto {
        params: u32,
    },
    Other,
}

/// The parsed type section of one BTF blob.
pub struct Btf {
    strings: Vec<u8>,
    /// Indexed by type id; id 0 is `void`.
    types: Vec<Type>,
    /// Name offsets of each type, indexed like `types`.
    names: Vec<u32>,
    by_name: HashMap<String, Vec<u32>>,
}

fn u16_at(b: &[u8], at: usize) -> Result<u16> {
    let s = b.get(at..at + 2).context("BTF truncated")?;
    Ok(u16::from_ne_bytes([s[0], s[1]]))
}

fn u32_at(b: &[u8], at: usize) -> Result<u32> {
    let s = b.get(at..at + 4).context("BTF truncated")?;
    Ok(u32::from_ne_bytes([s[0], s[1], s[2], s[3]]))
}

impl Btf {
    /// Parses a BTF blob.
    pub fn parse(b: &[u8]) -> Result<Btf> {
        ensure!(u16_at(b, 0)? == MAGIC, "not BTF in this byte order (magic)");
        let hdr_len = u32_at(b, 4)? as usize;
        let type_off = u32_at(b, 8)? as usize;
        let type_len = u32_at(b, 12)? as usize;
        let str_off = u32_at(b, 16)? as usize;
        let str_len = u32_at(b, 20)? as usize;
        let ts = hdr_len + type_off;
        let ss = hdr_len + str_off;
        let tsec = b
            .get(ts..ts + type_len)
            .context("BTF type section out of range")?;
        let strings = b
            .get(ss..ss + str_len)
            .context("BTF string section out of range")?
            .to_vec();

        let mut types = vec![Type::Other];
        let mut names = vec![0];
        let mut at = 0;
        while at < tsec.len() {
            let name = u32_at(tsec, at)?;
            let info = u32_at(tsec, at + 4)?;
            let size_or_type = u32_at(tsec, at + 8)?;
            at += 12;
            let vlen = (info & 0xFFFF) as usize;
            let kind = (info >> 24) & 0x1F;
            let kind_flag = info >> 31 == 1;
            let ty = match kind {
                KIND_INT | KIND_VAR | KIND_DECL_TAG => {
                    at += 4;
                    Type::Other
                }
                KIND_PTR | KIND_FWD | KIND_FLOAT => Type::Other,
                KIND_ARRAY => {
                    at += 12;
                    Type::Other
                }
                KIND_STRUCT | KIND_UNION => {
                    let mut members = Vec::with_capacity(vlen);
                    for _ in 0..vlen {
                        let off = u32_at(tsec, at + 8)?;
                        members.push(Member {
                            name: u32_at(tsec, at)?,
                            ty: u32_at(tsec, at + 4)?,
                            // With kind_flag the top 8 bits hold a bitfield's size.
                            bit_offset: if kind_flag { off & 0xFF_FFFF } else { off },
                        });
                        at += 12;
                    }
                    Type::Composite { members }
                }
                KIND_ENUM => {
                    at += 8 * vlen;
                    Type::Other
                }
                KIND_ENUM64 | KIND_DATASEC => {
                    at += 12 * vlen;
                    Type::Other
                }
                KIND_TYPEDEF | KIND_VOLATILE | KIND_CONST | KIND_RESTRICT | KIND_TYPE_TAG => {
                    Type::Alias { ty: size_or_type }
                }
                KIND_FUNC => Type::Func {
                    proto: size_or_type,
                },
                KIND_FUNC_PROTO => {
                    at += 8 * vlen;
                    Type::Proto {
                        params: vlen as u32,
                    }
                }
                other => bail!("BTF type {} has unknown kind {other}", types.len()),
            };
            ensure!(
                at <= tsec.len(),
                "BTF type {} runs past the section",
                types.len()
            );
            types.push(ty);
            names.push(name);
        }

        let mut btf = Btf {
            strings,
            types,
            names,
            by_name: HashMap::new(),
        };
        for id in 1..btf.types.len() as u32 {
            let n = btf.str(btf.names[id as usize]);
            if !n.is_empty() {
                btf.by_name.entry(n.to_string()).or_default().push(id);
            }
        }
        Ok(btf)
    }

    fn str(&self, off: u32) -> &str {
        let s = self.strings.get(off as usize..).unwrap_or_default();
        let end = s.iter().position(|&c| c == 0).unwrap_or(s.len());
        std::str::from_utf8(&s[..end]).unwrap_or("")
    }

    /// The type an alias chain ends at.
    fn resolve(&self, mut id: u32) -> u32 {
        for _ in 0..32 {
            match self.types.get(id as usize) {
                Some(Type::Alias { ty }) => id = *ty,
                _ => break,
            }
        }
        id
    }

    /// The struct or union named `name`, the first one with members.
    fn composite(&self, name: &str) -> Option<&[Member]> {
        self.by_name
            .get(name)?
            .iter()
            .find_map(|&id| match &self.types[id as usize] {
                Type::Composite { members } if !members.is_empty() => Some(members.as_slice()),
                _ => None,
            })
    }

    /// Bit offset of `name` inside `members`, descending into anonymous
    /// struct and union members.
    fn find(&self, members: &[Member], name: &str, depth: u32) -> Option<u32> {
        if depth > 8 {
            return None;
        }
        for m in members {
            let mname = self.str(m.name);
            if mname == name {
                return Some(m.bit_offset);
            }
            if mname.is_empty() {
                if let Some(Type::Composite { members: inner }) =
                    self.types.get(self.resolve(m.ty) as usize)
                {
                    if let Some(off) = self.find(inner, name, depth + 1) {
                        return Some(m.bit_offset + off);
                    }
                }
            }
        }
        None
    }

    /// Byte offset of member `member` of `struct <name>` (or union), found
    /// through anonymous members. `None` when this kernel has no such member,
    /// or when it is a bitfield not on a byte boundary.
    pub fn member_offset(&self, name: &str, member: &str) -> Option<u32> {
        let bits = self.find(self.composite(name)?, member, 0)?;
        (bits % 8 == 0).then_some(bits / 8)
    }

    /// The parameter count of the kernel function `name`.
    pub fn func_params(&self, name: &str) -> Option<u32> {
        self.by_name
            .get(name)?
            .iter()
            .find_map(|&id| match self.types[id as usize] {
                Type::Func { proto } => match self.types.get(self.resolve(proto) as usize) {
                    Some(Type::Proto { params }) => Some(*params),
                    _ => None,
                },
                _ => None,
            })
    }
}

/// Builds BTF blobs for tests, in the layout the kernel documents.
#[cfg(test)]
pub(crate) mod build {
    use super::*;

    #[derive(Default)]
    pub struct Builder {
        strings: Vec<u8>,
        types: Vec<u8>,
        next_id: u32,
    }

    impl Builder {
        pub fn new() -> Self {
            Builder {
                strings: vec![0],
                types: Vec::new(),
                next_id: 1,
            }
        }

        pub fn name(&mut self, s: &str) -> u32 {
            if s.is_empty() {
                return 0;
            }
            let off = self.strings.len() as u32;
            self.strings.extend_from_slice(s.as_bytes());
            self.strings.push(0);
            off
        }

        fn head(&mut self, name: &str, kind: u32, vlen: u32, flag: bool, st: u32) -> u32 {
            let n = self.name(name);
            let info = (kind << 24) | vlen | if flag { 1 << 31 } else { 0 };
            for v in [n, info, st] {
                self.types.extend_from_slice(&v.to_ne_bytes());
            }
            self.next_id += 1;
            self.next_id - 1
        }

        pub fn int(&mut self, name: &str, bytes: u32) -> u32 {
            let id = self.head(name, KIND_INT, 0, false, bytes);
            self.types.extend_from_slice(&(bytes * 8).to_ne_bytes());
            id
        }

        pub fn ptr(&mut self, to: u32) -> u32 {
            self.head("", KIND_PTR, 0, false, to)
        }

        pub fn typedef(&mut self, name: &str, to: u32) -> u32 {
            self.head(name, KIND_TYPEDEF, 0, false, to)
        }

        /// A struct (or union) with members `(name, type, bit offset)`.
        pub fn composite(
            &mut self,
            union: bool,
            name: &str,
            size: u32,
            members: &[(&str, u32, u32)],
        ) -> u32 {
            let kind = if union { KIND_UNION } else { KIND_STRUCT };
            let id = self.head(name, kind, members.len() as u32, false, size);
            for (n, ty, off) in members {
                let n = self.name(n);
                for v in [n, *ty, *off] {
                    self.types.extend_from_slice(&v.to_ne_bytes());
                }
            }
            id
        }

        pub fn func(&mut self, name: &str, params: &[u32]) -> u32 {
            let proto = self.head("", KIND_FUNC_PROTO, params.len() as u32, false, 0);
            for p in params {
                self.types.extend_from_slice(&0u32.to_ne_bytes());
                self.types.extend_from_slice(&p.to_ne_bytes());
            }
            self.head(name, KIND_FUNC, 0, false, proto)
        }

        pub fn enumeration(&mut self, name: &str, values: u32) -> u32 {
            let id = self.head(name, KIND_ENUM, values, false, 4);
            self.types
                .extend(std::iter::repeat_n(0u8, 8 * values as usize));
            id
        }

        pub fn finish(&self) -> Vec<u8> {
            let mut b = Vec::new();
            b.extend_from_slice(&MAGIC.to_ne_bytes());
            b.push(1);
            b.push(0);
            let hdr_len = 24u32;
            let tl = self.types.len() as u32;
            for v in [hdr_len, 0, tl, tl, self.strings.len() as u32] {
                b.extend_from_slice(&v.to_ne_bytes());
            }
            b.extend_from_slice(&self.types);
            b.extend_from_slice(&self.strings);
            b
        }
    }
}

#[cfg(test)]
mod tests {
    use super::build::Builder;
    use super::*;

    /// A small kernel: `struct sock_common` with its addresses inside an
    /// anonymous union holding an anonymous struct, as the kernel lays it out.
    fn sample() -> Vec<u8> {
        let mut b = Builder::new();
        let u32t = b.int("unsigned int", 4);
        let u16t = b.int("short unsigned int", 2);
        let be32 = b.typedef("__be32", u32t);
        let pair = b.composite(
            false,
            "",
            8,
            &[("skc_daddr", be32, 0), ("skc_rcv_saddr", be32, 32)],
        );
        let addrpair = b.composite(true, "", 8, &[("skc_addrpair", u32t, 0), ("", pair, 0)]);
        b.composite(
            false,
            "sock_common",
            136,
            &[
                ("", addrpair, 0),
                ("skc_family", u16t, 16 * 8),
                ("skc_num", u16t, 14 * 8),
            ],
        );
        let task = b.composite(false, "task_struct", 4096, &[("tgid", u32t, 2400 * 8)]);
        let task_p = b.ptr(task);
        b.enumeration("unrelated", 3);
        b.func("inet_csk_accept", &[task_p, u32t]);
        b.finish()
    }

    #[test]
    fn a_member_inside_anonymous_unions_resolves_to_its_byte_offset() {
        let btf = Btf::parse(&sample()).unwrap();
        assert_eq!(btf.member_offset("sock_common", "skc_daddr"), Some(0));
        assert_eq!(btf.member_offset("sock_common", "skc_rcv_saddr"), Some(4));
        assert_eq!(btf.member_offset("sock_common", "skc_family"), Some(16));
        assert_eq!(btf.member_offset("task_struct", "tgid"), Some(2400));
    }

    #[test]
    fn a_member_or_struct_this_kernel_lacks_is_none() {
        let btf = Btf::parse(&sample()).unwrap();
        assert_eq!(btf.member_offset("sock_common", "skc_v6_daddr"), None);
        assert_eq!(btf.member_offset("no_such_struct", "x"), None);
    }

    #[test]
    fn a_function_reports_its_parameter_count() {
        let btf = Btf::parse(&sample()).unwrap();
        assert_eq!(btf.func_params("inet_csk_accept"), Some(2));
        assert_eq!(btf.func_params("tcp_connect"), None);
    }

    #[test]
    fn a_blob_that_is_not_btf_or_is_cut_short_is_refused() {
        assert!(Btf::parse(b"\x7fELF....").is_err());
        let blob = sample();
        assert!(Btf::parse(&blob[..blob.len() - 40]).is_err());
    }

    /// The running kernel's BTF has every member the kernel half reads. The
    /// sensor supports only kernels with BTF, so a Linux host running the
    /// tests must have it.
    #[cfg(target_os = "linux")]
    #[test]
    fn the_running_kernel_has_every_member_the_kernel_half_reads() {
        let blob = std::fs::read("/sys/kernel/btf/vmlinux").expect("kernel BTF");
        let btf = Btf::parse(&blob).unwrap();
        let off = crate::offsets::from_btf(&btf).unwrap();
        assert_ne!(off.task_tgid, goat_edr_sensor_common::ABSENT);
    }
}
