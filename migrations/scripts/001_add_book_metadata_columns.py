import sqlite3
import os
import sys

def migrate():
    db_path = os.environ.get("DATABASE_PATH", "src/libraryassembler/libraryassembler.db")
    if not os.path.exists(db_path):
        print(f"Database not found at {db_path}, skipping migration.")
        return

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Get existing columns
    cursor.execute("PRAGMA table_info(books)")
    columns = [row[1] for row in cursor.fetchall()]

    new_columns = [
        ("isbn", "VARCHAR(20)"),
        ("publisher", "VARCHAR(255)"),
        ("published_date", "VARCHAR(50)"),
        ("description", "VARCHAR(4096)"),
        ("cover_url", "VARCHAR(1024)")
    ]

    added = []
    for col_name, col_type in new_columns:
        if col_name not in columns:
            print(f"Adding column {col_name} to books table...")
            cursor.execute(f"ALTER TABLE books ADD COLUMN {col_name} {col_type}")
            added.append(col_name)

    conn.commit()
    conn.close()
    if added:
        print(f"Migration successful. Added columns: {', '.join(added)}")
    else:
        print("No migration needed. All columns exist.")

if __name__ == "__main__":
    migrate()
