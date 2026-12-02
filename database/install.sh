#!/usr/bin/env bash
# Creates the database "hotel" from scratch and loads everything (tables, data, views, triggers ...).
#   ./install.sh            -> uses the current OS user, no password (Homebrew PostgreSQL on macOS)
#   PGUSER=... PGHOST=... ./install.sh   -> standard libpq environment variables are respected
set -euo pipefail
DB="${HOTEL_DB:-hotel}"
cd "$(dirname "$0")"
dropdb --if-exists "$DB"
createdb "$DB"
for f in 01_schema.sql 02_data.sql 03_users.sql 04_hotel_images.sql 05_transactions.sql 06_requirements.sql; do
    echo ">> $f"
    psql -q -v ON_ERROR_STOP=1 -d "$DB" -f "$f" 2>&1 | grep -v "NOTICE:" || true
done
echo "Done. Optional: psql -d $DB -f 07_queries.sql   and   psql -d $DB -f 08_tests.sql"
