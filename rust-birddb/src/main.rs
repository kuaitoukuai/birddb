use birddb_rs::BirdDb;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    let db_path = args.get(1).cloned().unwrap_or_else(|| {
        r"C:\Users\admin\Desktop\望远镜2026.10.10\鸟片库\鸟片库.db".to_string()
    });
    let cmd = args.get(2).map(|s| s.as_str()).unwrap_or("status");

    let db = BirdDb::open(&db_path)?;
    match cmd {
        "status" => {
            let o = db.overview()?;
            println!("bird library status");
            println!("project_version = {}", o.project_version);
            println!("schema_version  = {}", o.schema_version);
            println!("photos_total    = {}", o.photos_total);
            println!("online          = {}", o.online);
            println!("online_bird     = {}", o.online_bird);
            println!("online_nobird   = {}", o.online_nobird);
            println!("groups          = {}", o.groups);
            println!("species         = {}", o.species);
            println!("unknown         = {}", o.unknown);
        }
        "species" => {
            let rows = db.species_rows()?;
            println!("species,photos,avg_score,max_score,avg_qhead");
            for r in rows {
                println!("{},{},{:.2},{:.2},{:.1}", r.species, r.photos, r.avg_score, r.max_score, r.avg_qhead);
            }
        }
        "csv" => {
            let out = args.get(3).cloned().unwrap_or("species.csv".to_string());
            let n = db.csv_species(&out)?;
            println!("wrote {} species rows to {}", n, out);
        }
        other => {
            eprintln!("unknown command: {}", other);
            eprintln!("usage: birddb-rs <db-path> [status|species|csv out.csv]");
            std::process::exit(2);
        }
    }
    Ok(())
}
