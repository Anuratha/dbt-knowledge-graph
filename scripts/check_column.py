
import csv
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
seeds_folder = project_root / "seeds"

csv_path = seeds_folder / "genres.csv"

if not csv_path.exists():
    raise FileNotFoundError(f"Seed CSV not found: {csv_path}")

with csv_path.open("r", encoding="utf-8-sig", newline="") as file:
    reader = csv.reader(file)
    columns = next(reader, [])

print("Seed:", csv_path.name)
print("Columns:")
for column in columns:
    print("-", column)
