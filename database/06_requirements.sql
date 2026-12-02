-- =====================================================================
-- Hotel Reservation System - advanced database objects (migration v5)
-- CSCI2204 project requirements: CHECK constraints, views, indexes,
-- PL/pgSQL functions and triggers.
--
-- Run ONCE on the database "hotel" (after 01..05 scripts):
--   psql -d hotel -f 06_requirements.sql
-- In DBeaver: open the file, press Option+X (execute script).
-- The script can be re-run safely (CREATE OR REPLACE / IF NOT EXISTS / DROP IF EXISTS).
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. CHECK constraints (domain rules enforced by the DBMS itself)
-- ---------------------------------------------------------------------
ALTER TABLE Reservations   DROP CONSTRAINT IF EXISTS chk_reservation_status;
ALTER TABLE Reservations   ADD  CONSTRAINT chk_reservation_status
    CHECK (status IN ('pending', 'confirmed', 'checked_in', 'completed', 'cancelled'));

ALTER TABLE Reservations   DROP CONSTRAINT IF EXISTS chk_reservation_total;
ALTER TABLE Reservations   ADD  CONSTRAINT chk_reservation_total
    CHECK (total_price >= 0);

ALTER TABLE Rooms          DROP CONSTRAINT IF EXISTS chk_room_status;
ALTER TABLE Rooms          ADD  CONSTRAINT chk_room_status
    CHECK (status IN ('available', 'occupied', 'maintenance'));

ALTER TABLE Payments       DROP CONSTRAINT IF EXISTS chk_payment_method;
ALTER TABLE Payments       ADD  CONSTRAINT chk_payment_method
    CHECK (payment_method IN ('card', 'kaspi', 'cash', 'bank_transfer'));

ALTER TABLE Payments       DROP CONSTRAINT IF EXISTS chk_payment_status;
ALTER TABLE Payments       ADD  CONSTRAINT chk_payment_status
    CHECK (status IN ('paid', 'partial', 'refunded'));

ALTER TABLE Transactions   DROP CONSTRAINT IF EXISTS chk_tx_status;
ALTER TABLE Transactions   ADD  CONSTRAINT chk_tx_status
    CHECK (status IN ('created', 'paid', 'expired', 'cancelled'));

ALTER TABLE Transactions   DROP CONSTRAINT IF EXISTS chk_tx_method;
ALTER TABLE Transactions   ADD  CONSTRAINT chk_tx_method
    CHECK (method IN ('card', 'kaspi'));

ALTER TABLE Guests         DROP CONSTRAINT IF EXISTS chk_guest_email;
ALTER TABLE Guests         ADD  CONSTRAINT chk_guest_email
    CHECK (email LIKE '%_@_%._%');

-- ---------------------------------------------------------------------
-- 2. Audit table: every change of a reservation status is logged
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS Reservation_Status_Log (
    log_id         SERIAL PRIMARY KEY,
    reservation_id INTEGER     NOT NULL REFERENCES Reservations(reservation_id),
    old_status     VARCHAR(20),
    new_status     VARCHAR(20) NOT NULL,
    changed_at     TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    changed_by     TEXT        NOT NULL DEFAULT current_user
);

-- ---------------------------------------------------------------------
-- 3. Indexes (justified in the report with EXPLAIN ANALYZE)
-- ---------------------------------------------------------------------
-- The primary key of Reservation_Rooms is (reservation_id, room_id), so it cannot be used
-- to search by room_id alone. Availability search and the double-booking trigger do exactly that.
CREATE INDEX IF NOT EXISTS idx_resrooms_room        ON Reservation_Rooms (room_id);
-- "My reservations" page and guest statistics filter reservations by guest.
CREATE INDEX IF NOT EXISTS idx_reservations_guest   ON Reservations (guest_id);
-- Overlap check "check_in < :out AND check_out > :in": only the condition on check_out_date is selective
-- (a composite index with check_in_date first was measured and does not help, see report section 6).
CREATE INDEX IF NOT EXISTS idx_reservations_checkout ON Reservations (check_out_date);
-- Payments are always read per reservation.
CREATE INDEX IF NOT EXISTS idx_payments_reservation ON Payments (reservation_id);

-- ---------------------------------------------------------------------
-- 4. Views
-- ---------------------------------------------------------------------
-- 4.1 One row per reservation with guest, hotel, rooms and the payment balance
CREATE OR REPLACE VIEW v_reservation_details AS
SELECT r.reservation_id,
       g.full_name                              AS guest,
       h.name                                   AS hotel,
       h.city,
       string_agg(ro.room_number, ', ' ORDER BY ro.room_number) AS rooms,
       r.check_in_date,
       r.check_out_date,
       (r.check_out_date - r.check_in_date)     AS nights,
       r.status,
       r.total_price,
       COALESCE(p.paid, 0)                      AS paid_amount,
       r.total_price - COALESCE(p.paid, 0)      AS balance
FROM Reservations r
JOIN Guests g            ON g.guest_id = r.guest_id
JOIN Reservation_Rooms rr ON rr.reservation_id = r.reservation_id
JOIN Rooms ro            ON ro.room_id = rr.room_id
JOIN Hotels h            ON h.hotel_id = ro.hotel_id
LEFT JOIN (SELECT reservation_id, SUM(amount) AS paid
           FROM Payments WHERE status IN ('paid', 'partial')
           GROUP BY reservation_id) p ON p.reservation_id = r.reservation_id
GROUP BY r.reservation_id, g.full_name, h.name, h.city, r.check_in_date, r.check_out_date,
         r.status, r.total_price, p.paid;

-- 4.2 Management report: revenue and occupancy per hotel
CREATE OR REPLACE VIEW v_hotel_statistics AS
SELECT h.hotel_id,
       h.name AS hotel,
       h.city,
       COUNT(DISTINCT ro.room_id)                                         AS rooms,
       COUNT(DISTINCT r.reservation_id) FILTER (WHERE r.status <> 'cancelled') AS active_reservations,
       COALESCE(SUM(r.total_price) FILTER (WHERE r.status IN ('confirmed', 'checked_in', 'completed')), 0)
                                                                          AS booked_revenue
FROM Hotels h
LEFT JOIN Rooms ro             ON ro.hotel_id = h.hotel_id
LEFT JOIN Reservation_Rooms rr ON rr.room_id = ro.room_id
LEFT JOIN Reservations r       ON r.reservation_id = rr.reservation_id
GROUP BY h.hotel_id, h.name, h.city;

-- ---------------------------------------------------------------------
-- 5. PL/pgSQL functions
-- ---------------------------------------------------------------------
-- 5.1 Is a room free for the given dates?
CREATE OR REPLACE FUNCTION fn_room_is_available(p_room_id INT, p_in DATE, p_out DATE,
                                                p_ignore_reservation INT DEFAULT NULL)
RETURNS BOOLEAN
LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF p_out <= p_in THEN
        RAISE EXCEPTION 'check-out date must be later than check-in date';
    END IF;
    RETURN NOT EXISTS (
        SELECT 1
        FROM Reservation_Rooms rr
        JOIN Reservations r ON r.reservation_id = rr.reservation_id
        WHERE rr.room_id = p_room_id
          AND r.status <> 'cancelled'
          AND r.check_in_date  < p_out
          AND r.check_out_date > p_in
          AND r.reservation_id IS DISTINCT FROM p_ignore_reservation);
END;
$$;

-- 5.2 Price of a reservation: nights * price of every room + extra services
CREATE OR REPLACE FUNCTION fn_reservation_total(p_reservation_id INT)
RETURNS NUMERIC
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_nights   INT;
    v_rooms    NUMERIC;
    v_services NUMERIC;
BEGIN
    SELECT check_out_date - check_in_date INTO v_nights
    FROM Reservations WHERE reservation_id = p_reservation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'reservation % does not exist', p_reservation_id;
    END IF;

    SELECT COALESCE(SUM(t.price_per_night), 0) INTO v_rooms
    FROM Reservation_Rooms rr
    JOIN Rooms ro      ON ro.room_id = rr.room_id
    JOIN RoomTypes t   ON t.room_type_id = ro.room_type_id
    WHERE rr.reservation_id = p_reservation_id;

    SELECT COALESCE(SUM(s.price * rs.quantity), 0) INTO v_services
    FROM Reservation_Services rs
    JOIN Services s ON s.service_id = rs.service_id
    WHERE rs.reservation_id = p_reservation_id;

    RETURN v_nights * v_rooms + v_services;
END;
$$;

-- 5.3 Business rule "unpaid reservation is cancelled after N hours"; returns how many were cancelled
CREATE OR REPLACE FUNCTION fn_cancel_expired_reservations(p_hours INT DEFAULT 24)
RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE
    v_count INT;
BEGIN
    UPDATE Reservations
       SET status = 'cancelled'
     WHERE status = 'pending'
       AND created_at < CURRENT_TIMESTAMP - make_interval(hours => p_hours);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END;
$$;

-- ---------------------------------------------------------------------
-- 6. Triggers
-- ---------------------------------------------------------------------
-- 6.1 Business rule: a room can never be booked twice for overlapping dates.
--     The room row is locked first (FOR UPDATE), so two concurrent bookings of the same room
--     are executed one after another and the second one fails (no race condition).
CREATE OR REPLACE FUNCTION trg_prevent_double_booking()
RETURNS TRIGGER
LANGUAGE plpgsql AS $$
DECLARE
    v_in     DATE;
    v_out    DATE;
    v_status VARCHAR(20);
BEGIN
    SELECT check_in_date, check_out_date, status INTO v_in, v_out, v_status
    FROM Reservations WHERE reservation_id = NEW.reservation_id;

    IF v_status = 'cancelled' THEN
        RETURN NEW;                      -- a cancelled reservation does not occupy the room
    END IF;

    PERFORM 1 FROM Rooms WHERE room_id = NEW.room_id FOR UPDATE;   -- serialize bookings per room

    IF NOT fn_room_is_available(NEW.room_id, v_in, v_out, NEW.reservation_id) THEN
        RAISE EXCEPTION 'Room % is already booked between % and %', NEW.room_id, v_in, v_out
              USING ERRCODE = '23P01';   -- exclusion_violation
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_double_booking ON Reservation_Rooms;
CREATE TRIGGER trg_double_booking
    BEFORE INSERT OR UPDATE ON Reservation_Rooms
    FOR EACH ROW EXECUTE FUNCTION trg_prevent_double_booking();

-- 6.2 Audit rule: every status change of a reservation is written to Reservation_Status_Log
CREATE OR REPLACE FUNCTION trg_log_reservation_status()
RETURNS TRIGGER
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO Reservation_Status_Log (reservation_id, old_status, new_status)
        VALUES (NEW.reservation_id, NULL, NEW.status);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO Reservation_Status_Log (reservation_id, old_status, new_status)
        VALUES (NEW.reservation_id, OLD.status, NEW.status);
    END IF;
    RETURN NULL;                         -- AFTER trigger: return value is ignored
END;
$$;

DROP TRIGGER IF EXISTS trg_reservation_status_log ON Reservations;
CREATE TRIGGER trg_reservation_status_log
    AFTER INSERT OR UPDATE OF status ON Reservations
    FOR EACH ROW EXECUTE FUNCTION trg_log_reservation_status();

-- 6.3 Back-fill the audit log with the current state of reservations created before the trigger existed
INSERT INTO Reservation_Status_Log (reservation_id, old_status, new_status, changed_at)
SELECT r.reservation_id, NULL, r.status, COALESCE(r.created_at, CURRENT_TIMESTAMP)
FROM Reservations r
WHERE NOT EXISTS (SELECT 1 FROM Reservation_Status_Log l WHERE l.reservation_id = r.reservation_id);
