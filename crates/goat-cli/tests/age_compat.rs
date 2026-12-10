//! `goat audit` writes operator records encrypted with age to X25519 recipients
//! (src/cmd/audit.rs) and reads them back with the identity file. Files written
//! by the previous release (age 0.11) must open with the current one (age 0.13),
//! and the reverse, with the identity carried as its `AGE-SECRET-KEY-1...` text.

// age 0.13 marks X25519 encryption deprecated; goat audit still writes to X25519.
#![allow(deprecated)]

use std::io::{Read, Write};
use std::str::FromStr;

use age::secrecy::ExposeSecret as _;

const BODY: &[u8] = b"operator action record";

#[test]
fn a_file_encrypted_by_age_0_11_opens_with_age_0_13() {
    let id_old = age_0_11::x25519::Identity::generate();
    let recipient_old = id_old.to_public();
    let encryptor = age_0_11::Encryptor::with_recipients(std::iter::once(
        &recipient_old as &dyn age_0_11::Recipient,
    ))
    .unwrap();
    let mut ciphertext = Vec::new();
    let mut w = encryptor.wrap_output(&mut ciphertext).unwrap();
    w.write_all(BODY).unwrap();
    w.finish().unwrap();

    let id_new = age::x25519::Identity::from_str(age_0_11::secrecy::ExposeSecret::expose_secret(
        &id_old.to_string(),
    ))
    .unwrap();
    let decryptor = age::Decryptor::new(&ciphertext[..]).unwrap();
    let mut r = decryptor
        .decrypt(std::iter::once(&id_new as &dyn age::Identity))
        .unwrap();
    let mut back = Vec::new();
    r.read_to_end(&mut back).unwrap();
    assert_eq!(back, BODY);
}

#[test]
fn a_file_encrypted_by_age_0_13_opens_with_age_0_11() {
    let id_new = age::x25519::Identity::generate();
    let recipient_old =
        age_0_11::x25519::Recipient::from_str(&id_new.to_public().to_string()).unwrap();
    let recipient_new = id_new.to_public();
    let encryptor =
        age::Encryptor::with_recipients(std::iter::once(&recipient_new as &dyn age::Recipient))
            .unwrap();
    let mut ciphertext = Vec::new();
    let mut w = encryptor.wrap_output(&mut ciphertext).unwrap();
    w.write_all(BODY).unwrap();
    w.finish().unwrap();

    let id_old = age_0_11::x25519::Identity::from_str(id_new.to_string().expose_secret()).unwrap();
    assert_eq!(id_old.to_public().to_string(), recipient_old.to_string());
    let decryptor = age_0_11::Decryptor::new(&ciphertext[..]).unwrap();
    let mut r = decryptor
        .decrypt(std::iter::once(&id_old as &dyn age_0_11::Identity))
        .unwrap();
    let mut back = Vec::new();
    r.read_to_end(&mut back).unwrap();
    assert_eq!(back, BODY);
}
