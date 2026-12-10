//! `goat-pull-agent tick --config <file>`: one tick of the pull converger's
//! on-host agent (docs/design/goatbuilder-pull-converger-stages.md, stage 2).
//! A systemd timer runs it; nothing here installs it on a machine (stages 3
//! and 4).

use goat_pull::Verification;
use goat_pull_agent::agent;

/// The signature check this binary passes to the acceptance rule. The agent
/// does not carry its own check yet, so every intent is refused as unchecked
/// (`Unverified`), never applied.
fn binary_verifier(_raw: &[u8], _sig_der: &[u8], _spki_pem: &str) -> Verification {
    Verification::Unavailable("this goat-pull-agent carries no signature check".into())
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let code = match args.as_slice() {
        [tick, flag, path] if tick == "tick" && flag == "--config" => {
            match agent::Config::load(std::path::Path::new(path)) {
                Ok(cfg) => {
                    let deps = agent::Deps {
                        now: chrono::Utc::now(),
                        verify: &binary_verifier,
                    };
                    match agent::tick(&cfg, &deps) {
                        Ok(t) => {
                            println!("{t}");
                            t.exit_code()
                        }
                        Err(e) => {
                            eprintln!("{}", agent::render(&e));
                            1
                        }
                    }
                }
                Err(e) => {
                    eprintln!("{}", agent::render(&e));
                    1
                }
            }
        }
        _ => {
            eprintln!("usage: goat-pull-agent tick --config <file>");
            2
        }
    };
    std::process::exit(code);
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_binary_s_check_is_unavailable_so_every_intent_is_refused() {
        assert!(matches!(
            super::binary_verifier(b"{}", b"sig", "key"),
            goat_pull::Verification::Unavailable(_)
        ));
    }
}
