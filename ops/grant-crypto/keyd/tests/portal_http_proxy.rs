//! The portal client ignores proxy variables in the environment: its requests carry a
//! bearer token. Its own test binary: the environment is global to the process.

use std::io::{Read, Write};
use std::net::TcpListener;
use std::thread;

use grant_keyd::directory::AudienceClient;

#[test]
fn a_proxy_in_the_environment_is_ignored() {
    for k in [
        "http_proxy",
        "HTTP_PROXY",
        "https_proxy",
        "HTTPS_PROXY",
        "all_proxy",
        "ALL_PROXY",
    ] {
        // A closed port: a client that used it could not reach the portal.
        std::env::set_var(k, "http://127.0.0.1:1");
    }
    for k in ["no_proxy", "NO_PROXY"] {
        std::env::remove_var(k);
    }
    grant_keyd::install_fips_tls_provider().expect("the first install succeeds");

    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    thread::spawn(move || {
        let (mut sock, _) = listener.accept().unwrap();
        let _ = sock.read(&mut [0u8; 4096]);
        let body = r#"{"release_sets":["prod-a"]}"#;
        let _ = write!(
            sock,
            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
            body.len()
        );
    });

    let sets = AudienceClient::new(base, "tok")
        .expect("portal client")
        .release_sets()
        .expect("the portal is reached directly");
    assert_eq!(sets, vec!["prod-a".to_string()]);
}
