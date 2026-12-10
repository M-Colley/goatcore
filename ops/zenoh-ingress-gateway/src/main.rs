use anyhow::Result;
use clap::Parser;
use tracing::info;

mod config;
mod gateway;
mod provenance;
mod tls;
mod zenoh_client;

#[cfg(test)]
mod config_test;

use crate::config::Config;

#[tokio::main]
async fn main() -> Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()),
        )
        .init();

    let config = Config::parse();
    // Before either zenoh session: the router links offer SecP256r1MLKEM768
    // first (src/tls.rs).
    tls::install_router_link_provider()?;
    info!(
        peering_entity = %config.peering_entity,
        peering_id = %config.peering_id,
        "zenoh-ingress-gateway starting"
    );

    gateway::run(config).await
}
