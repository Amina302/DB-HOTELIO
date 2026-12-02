# Hotelio

Course project for **CSCI2204 - Database Management Systems** (KBTU, Fall 2026).
A web application on top of a PostgreSQL database: guests search free rooms, book them and pay by QR code
within 24 hours; administrators manage the whole hotel network.

**Team:** "Hotel reservation system" Utebay Amina

## Features

| Role | What it can do |
|------|----------------|
| Guest | register / log in, search free rooms by city, dates and number of guests, book, pay by QR (card or Kaspi demo), see and cancel **only own** reservations |
| Administrator | dashboard, all reservations (confirm / check-in / complete / cancel), payments, transactions, hotels, rooms, prices, employees, guests |
| System | an unpaid reservation is cancelled automatically after 24 hours; a room can never be double-booked (database trigger) |

## Technology stack

* **PostgreSQL** (tested on 16 and 18) - tables, constraints, views, indexes, PL/pgSQL functions, triggers
* **Python 3 + Flask** - backend and HTML pages (Jinja templates)
* **psycopg2** - database driver, parameterised SQL (`%s`), no ORM
* **werkzeug** - password hashing (PBKDF2-SHA256); Flask signed session cookie
* `miniqr.py` - own QR-code generator (no external service)

## Repository structure

```
app.py                 Flask application (routes, SQL, templates)
miniqr.py              QR-code generator
create_admin.py        creates the first administrator account
requirements.txt       Python dependencies
database/
  01_schema.sql        9 core tables
  02_data.sql          realistic test data (50 rows in each main table)
  03_users.sql         accounts (guest / admin)
  04_hotel_images.sql  optional hotel picture column
  05_transactions.sql  QR payment transactions
  06_requirements.sql  CHECK constraints, audit table, indexes, views, functions, triggers
  07_queries.sql       key analytical queries
  08_tests.sql         automatic tests of triggers, functions, constraints (rolls back)
  install.sh           builds the whole database from scratch
docs/                  technical documentation, ER diagram, defense guide
```

## Setup

Requirements: PostgreSQL 14+ (running locally), Python 3.9+.

```bash
# 1. Python environment
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 2. Database (creates database "hotel", loads schema, data, views, triggers)
./database/install.sh
#    manual alternative: createdb hotel, then run database/01 ... 06 with psql -f in this order

# 3. First administrator (asks for e-mail and password)
python create_admin.py

# 4. Run
python app.py
# open http://127.0.0.1:5001
```

### Configuration (environment variables)

| Variable | Default | Meaning |
|----------|---------|---------|
| `HOTEL_DB` | `hotel` | database name |
| `HOTEL_USER` | current OS user | database user |
| `HOTEL_PASSWORD` | _(none)_ | database password (never commit it) |
| `HOTEL_HOST`, `HOTEL_PORT` | `127.0.0.1`, `5432` | PostgreSQL address |
| `SECRET_KEY` | development value | key that signs session cookies - **set your own in production** |
| `HOST`, `PORT` | `127.0.0.1`, `5001` | where the site listens (`HOST=0.0.0.0` lets a phone scan the payment QR in the same Wi-Fi) |
| `PUBLIC_URL` | _(auto)_ | address written into the QR code |

Example: `HOTEL_USER=postgres HOTEL_PASSWORD=secret SECRET_KEY=$(openssl rand -hex 16) python app.py`

## Tests

```bash
psql -d hotel -f database/08_tests.sql     # triggers, functions, constraints, views (data is rolled back)
psql -d hotel -f database/07_queries.sql   # key queries with sample output
```

## Payments

The QR payment is a **demonstration**: the code opens a simulated bank page and the transaction is stored
in the `Transactions` table. Connecting a real acquirer (Kaspi Pay, Halyk ePay) requires a merchant contract.

Detailed documentation: [`docs/TECHNICAL_DOCUMENTATION.md`](docs/TECHNICAL_DOCUMENTATION.md)
