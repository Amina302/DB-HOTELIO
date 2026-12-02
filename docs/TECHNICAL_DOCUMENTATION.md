# Technical Documentation - Hotel Reservation System

## 1. Architecture

![Architecture](architecture.png)

| Component | Role |
|-----------|------|
| Browser | shows server-rendered HTML pages; sends forms (GET/POST); the QR page polls the transaction status every few seconds with a small JavaScript |
| Flask routes (`app.py`) | one function per URL: validate input, check the role, run SQL, render a template |
| Authentication | `session` (signed cookie) stores `user_id`, `role`, `guest_id`; decorators `@login_required` and `@admin_required` guard routes |
| `psycopg2` | opens a connection per call, runs parameterised SQL (`%s` placeholders), `transaction()` runs several statements atomically |
| PostgreSQL | stores all data and enforces the rules (PK/FK/CHECK/UNIQUE, trigger against double booking, audit trigger) |
| `miniqr.py` | draws the payment QR code as inline SVG (no external service) |

No ORM is used: all SQL is written by hand, which keeps the database design visible in the code.

### Request flow (booking a room)

`user action` -> **browser**: guest presses "Book" in the search results -> `GET /book?room_id=..&check_in=..&check_out=..`
-> **Flask** `book()`: checks the session, validates dates, reads the room price from the database, shows the summary
-> guest confirms -> `POST /book` -> **Flask** checks availability (`SELECT ... NOT EXISTS`), then opens **one transaction**:
`INSERT INTO Reservations (status 'pending')` + `INSERT INTO Reservation_Rooms`
-> **PostgreSQL**: trigger `trg_double_booking` locks the room row and rejects the insert if the dates overlap;
trigger `trg_reservation_status_log` writes the audit row
-> **Flask**: commit (or rollback + friendly message if the trigger raised an error) -> redirect to `/pay/<id>`
-> **browser** shows the payment page with the 24-hour deadline.

## 2. Database

### ER diagram
![ER diagram](er_diagram.png)

### Tables (13)

| Table | Purpose | Key columns / constraints |
|-------|---------|---------------------------|
| Hotels | hotels of the network | PK `hotel_id`; `stars` CHECK 1..5; `image_url` optional |
| RoomTypes | kinds of rooms and prices | PK `room_type_id`; `capacity` > 0; `price_per_night` >= 0 |
| Rooms | physical rooms | PK `room_id`; FK `hotel_id`, `room_type_id`; UNIQUE (`hotel_id`, `room_number`); `status` CHECK (available / occupied / maintenance) |
| Guests | people who stay | PK `guest_id`; UNIQUE `email`, `passport_number`; e-mail format CHECK |
| Reservations | a booking | PK `reservation_id`; FK `guest_id`; `check_out_date > check_in_date`; `status` CHECK (pending / confirmed / checked_in / completed / cancelled); `total_price` >= 0 |
| Reservation_Rooms | M:N Reservations - Rooms | composite PK (`reservation_id`, `room_id`), two FKs; trigger |
| Payments | money received | PK `payment_id`; FK `reservation_id`; `amount` > 0; method and status CHECK |
| Services | extra services (spa, transfer ...) | PK `service_id`; `price` >= 0 |
| Reservation_Services | M:N Reservations - Services | composite PK, two FKs, `quantity` > 0 |
| Employees | hotel staff | PK `employee_id`; FK `hotel_id` |
| Users | login accounts | PK `user_id`; UNIQUE `email`; `role` CHECK (guest / admin); FK `guest_id` UNIQUE (1:1) |
| Transactions | one row per shown QR code | PK `transaction_id`; UNIQUE `tx_code`; FK `reservation_id`, `payment_id`; status CHECK (created / paid / expired / cancelled) |
| Reservation_Status_Log | audit of status changes | PK `log_id` (serial); FK `reservation_id` |

### Consistency and concurrency

* Foreign keys prevent orphan rows; CHECK constraints reject impossible values (negative prices, check-out before check-in, unknown statuses).
* Multi-step writes (booking, payment confirmation, cancellation) run in **one transaction**: either all statements succeed or none.
* Two guests booking the same room at the same moment: the trigger locks the room row (`FOR UPDATE`), the second transaction waits and then fails with SQLSTATE `23P01`; the application shows "room already booked". This was tested with two parallel sessions.

### Views, indexes, functions, triggers (`database/06_requirements.sql`)

| Object | Description |
|--------|-------------|
| `v_reservation_details` | reservation + guest + hotel + rooms + paid amount + balance |
| `v_hotel_statistics` | rooms, active reservations and booked revenue per hotel |
| `idx_resrooms_room`, `idx_reservations_checkout` | speed up the availability/overlap query (EXPLAIN ANALYZE: 28.2 ms -> 8.6 ms on 300,000 generated reservations) |
| `idx_reservations_guest`, `idx_payments_reservation` | "my reservations", payment look-ups |
| `fn_room_is_available(room, in, out, ignore)` | boolean availability test, used by the trigger |
| `fn_reservation_total(reservation_id)` | recalculates the price (nights x rooms + services) |
| `fn_cancel_expired_reservations(hours)` | cancels pending reservations older than N hours, returns the count |
| `trg_double_booking` (BEFORE INSERT/UPDATE on Reservation_Rooms) | business rule: no overlapping bookings of one room |
| `trg_reservation_status_log` (AFTER INSERT/UPDATE OF status on Reservations) | business rule: every status change is logged |

## 3. API endpoints (HTML interface)

The application returns HTML pages; there is no separate JSON API except the polling endpoint.

| Method | URL | Access | Purpose |
|--------|-----|--------|---------|
| GET | `/` | all | landing page / guest home with hotel cards |
| GET, POST | `/register` | all | create Guests + Users rows in one transaction |
| GET, POST | `/login`, GET `/logout` | all | authenticate (hash check), start / clear session |
| GET | `/search` | logged in | free rooms by city, dates, guests |
| GET, POST | `/book` | logged in | booking summary / create reservation (status `pending`) |
| GET, POST | `/pay/<rid>` | guest (owner) | choose card or Kaspi, creates a `Transactions` row |
| GET | `/pay/tx/<code>` | guest (owner) | page with QR code and countdown |
| GET | `/pay/tx/<code>/status` | guest (owner) | JSON status used by the polling script |
| POST | `/pay/tx/<code>/confirm`, `/pay/tx/<code>/cancel` | guest (owner) | confirm (demo) / cancel the transaction |
| GET, POST | `/qr/<code>` | anyone with the link | simulated bank page opened from the QR code |
| GET | `/my` | guest | own reservations only |
| POST | `/cancel/<rid>` | guest (owner) / admin | cancel a reservation |
| GET | `/admin` | admin | dashboard |
| GET | `/admin/reservations`, POST `/admin/reservation/<rid>/<action>` | admin | list; confirm / check_in / complete / cancel / mark paid |
| GET | `/admin/payments`, `/admin/transactions` | admin | money reports |
| GET, POST | `/admin/hotels`, `/admin/hotels/<id>` | admin | add / edit hotels |
| GET, POST | `/admin/rooms`, POST `/admin/room/<id>/status` | admin | rooms and their status |
| GET, POST | `/admin/prices`, `/admin/price/<id>` | admin | room-type prices |
| GET, POST | `/admin/employees`, `/admin/guests` | admin | staff and guests |

## 4. Security

* Passwords: only PBKDF2-SHA256 hashes are stored (`werkzeug.security`).
* SQL injection: every query uses `%s` placeholders; user input is never concatenated into SQL.
* Authorization: guests see only their own data - queries filter by `session["guest_id"]` (`/my`, `/pay`, `owned_tx`, `/cancel`); admin pages require `role = 'admin'`.
* The price is calculated on the server from the database, never taken from the form.
* Secrets (`SECRET_KEY`, `HOTEL_PASSWORD`) come from environment variables and are not committed.
* HTML output is escaped by Jinja2 (auto-escaping).

## 5. Error handling

| Situation | Behaviour |
|-----------|-----------|
| Invalid / past dates, unknown room | redirect with a message, nothing is written |
| Room taken between the check and the insert | trigger error `23P01` -> message "room already booked", transaction rolled back |
| Duplicate e-mail / passport on registration | `UniqueViolation` -> message, no half-created account |
| QR code older than 15 minutes | transaction marked `expired`, guest creates a new one |
| PostgreSQL stopped or unreachable | error handler returns HTTP 503 with a clear message (no stack trace) |

## 6. Installation, dependencies, configuration

See the [README](../README.md). Dependencies: `flask`, `psycopg2-binary` (`requirements.txt`).

## 7. Testing procedure and results

1. `./database/install.sh` - clean installation from scratch (verified: 13 tables, 50 rows in the main tables).
2. `psql -d hotel -f database/08_tests.sql` - 8 tests, all passed:
   double booking rejected, free dates accepted and logged, status change audited, cancelled booking frees the room,
   `fn_reservation_total` equals stored price, expired reservation cancelled, three CHECK violations rejected, views return rows.
3. Concurrency test with two parallel sessions - the second booking of the same room failed with
   `Room 1 is already booked between 2031-03-03 and 2031-03-07`; only one row stayed in the database.
4. `psql -d hotel -f database/07_queries.sql` - five analytical queries.
5. Application: stopping PostgreSQL gives the 503 page; manual scenario: register -> search -> book -> pay by QR -> "My reservations" shows *confirmed*.

## 8. Known limitations

* The QR payment is a simulation (no real bank). The simulated bank page `/qr/<code>` works without login, because it is opened from a phone; it is protected only by the random transaction code and the 15-minute lifetime.
* A connection is opened per query (no connection pool) - fine for a course project, would be pooled in production.
* `Reservations.total_price` is stored on purpose (price at the time of booking, even if room prices change later); `fn_reservation_total` can verify it.
* The double-booking trigger checks at insert time; re-activating a cancelled reservation is not re-checked.
