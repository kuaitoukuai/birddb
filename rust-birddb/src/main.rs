use birddb_rs::BirdDb;

fn print_help() {
    println!("birddb-rs - read-only bird library CLI");
    println!();
    println!("Usage:");
    println!("  birddb-rs [db-path] [status|species|csv out.csv]");
    println!();
    println!("Commands:");
    println!("  status        print overview counters");
    println!("  species       print species statistics as CSV to stdout");
    println!("  csv <path>    write species statistics CSV to path (UTF-8 BOM)");
    println!();
    println!("Environment:");
    println!("  BIRDDB_PYTHON  Python interpreter path used for read-only SQLite queries");
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "-h" || a == "--help") {
        print_help();
        return Ok(());
    }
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
            print!("species,photos,avg_score,max_score,avg_qhead\n");
            for r in &rows {
                print!("{}", db.species_csv_line(r));
            }
        }
        "csv" => {
            let out = args.get(3).cloned().unwrap_or("species.csv".to_string());
            let n = db.csv_species(&out)?;
            println!("wrote {} species rows to {}", n, out);
        }
        other => {
            eprintln!("unknown command: {}", other);
            print_help();
            std::process::exit(2);
        }
    }
    Ok(())
}
