//! `goat-edr run --config <file> [--once]`: tails each configured sensor file,
//! translates its records into goat events, appends them to the output file,
//! and writes the metrics textfile. `--once` reads what is there, however
//! much, and exits.

use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Duration;

use anyhow::{bail, Context, Result};

use goat_edr::adapter::{Adapter, Ctx};
use goat_edr::config::{Config, CONFIG_ERROR};
use goat_edr::metrics::{self, SensorMetrics};
use goat_edr::tail::{self, Tail};
use goat_edr::{adapter_for, clock};

const USAGE: &str = "usage: goat-edr run --config <file> [--once]";

struct Source {
    name: &'static str,
    adapter: Box<dyn Adapter>,
    ctx: Ctx,
    tail: Tail,
    last_event: Option<i64>,
}

fn parse_args(args: &[String]) -> Result<(PathBuf, bool)> {
    let mut config = None;
    let mut once = false;
    let mut it = args.iter();
    match it.next().map(String::as_str) {
        Some("run") => {}
        _ => bail!("{CONFIG_ERROR}: {USAGE}"),
    }
    while let Some(a) = it.next() {
        match a.as_str() {
            "--config" => config = it.next().map(PathBuf::from),
            "--once" => once = true,
            other => bail!("{CONFIG_ERROR}: unknown argument {other}; {USAGE}"),
        }
    }
    let config =
        config.with_context(|| format!("{CONFIG_ERROR}: --config is required; {USAGE}"))?;
    Ok((config, once))
}

fn sources(cfg: &Config) -> Result<Vec<Source>> {
    let host = cfg.host()?;
    std::fs::create_dir_all(&cfg.state_dir)
        .with_context(|| format!("create {}", cfg.state_dir.display()))?;
    let mut out = Vec::new();
    for s in &cfg.sensors {
        let adapter = adapter_for(s.name)
            .with_context(|| format!("{CONFIG_ERROR}: no adapter for {}", s.name.as_str()))?;
        out.push(Source {
            name: s.name.as_str(),
            adapter,
            ctx: Ctx::new(s.name, &s.version, host.clone()),
            tail: Tail::new(&s.path, &cfg.state_dir, s.name.as_str()),
            last_event: None,
        });
    }
    Ok(out)
}

fn poll_all(cfg: &Config, sources: &mut [Source]) -> Result<usize> {
    let mut total = 0;
    let output = cfg.output.clone();
    let mut sink = |events: &[goat_edr::event::Event]| tail::append(&output, events);
    for s in sources.iter_mut() {
        let lines = s.tail.poll(s.adapter.as_mut(), &mut s.ctx, &mut sink)?;
        if lines > 0 {
            s.last_event = Some(clock::now().0);
        }
        total += lines;
    }
    if let Some(dir) = &cfg.textfile_dir {
        let m: Vec<SensorMetrics> = sources
            .iter()
            .map(|s| SensorMetrics {
                sensor: s.name,
                untranslated: s.ctx.untranslated,
                last_event: s.last_event,
            })
            .collect();
        metrics::write(dir, &m)?;
    }
    Ok(total)
}

fn run(args: &[String]) -> Result<()> {
    let (path, once) = parse_args(args)?;
    let cfg = Config::load(&path)?;
    if let Some(dir) = cfg.output.parent() {
        // A directory goat-edr creates itself is 0700; one already there (the
        // deploy role's, setgid to the log group) is left as it is.
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(dir)
            .with_context(|| format!("create {}", dir.display()))?;
    }
    let mut srcs = sources(&cfg)?;
    loop {
        let lines = poll_all(&cfg, &mut srcs)?;
        if once && lines == 0 {
            // A pass that reads nothing has flushed what adapters hold.
            return Ok(());
        }
        if once {
            continue;
        }
        std::thread::sleep(Duration::from_millis(cfg.poll_interval_ms));
    }
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.first().map(String::as_str) == Some("--version") {
        println!("goat-edr {}", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    }
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("goat-edr: {e:#}");
            if e.to_string().starts_with(CONFIG_ERROR) {
                ExitCode::from(2)
            } else {
                ExitCode::from(1)
            }
        }
    }
}
