use std::env;

fn main() -> Result<(), env::VarError> {
    let source = "raw_metrics";
    let target = format!("metrics_{}", env::var("REGION")?);
    let tenant = env::var("TENANT")?;
    let snapshot = format!("{}_snapshots", tenant);
    println!("{source} -> {target}, {snapshot}");
    Ok(())
}
