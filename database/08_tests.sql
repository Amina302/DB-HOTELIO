-- =====================================================================
-- Tests for views, functions, triggers and CHECK constraints.
-- Everything runs inside a transaction that is rolled back at the end,
-- so the data in the database stays unchanged.
--   psql -d hotel -f 08_tests.sql
-- =====================================================================
BEGIN;

\echo '--- TEST 1: trigger trg_double_booking rejects an overlapping booking'
DO $$
DECLARE
    v_room INT; v_in DATE; v_out DATE; v_new INT;
BEGIN
    -- take any active reservation and try to book the same room for overlapping dates
    SELECT rr.room_id, r.check_in_date, r.check_out_date INTO v_room, v_in, v_out
    FROM Reservations r JOIN Reservation_Rooms rr USING (reservation_id)
    WHERE r.status = 'confirmed' LIMIT 1;

    SELECT MAX(reservation_id) + 1 INTO v_new FROM Reservations;
    INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, status, total_price, guest_id)
    VALUES (v_new, v_in + 1, v_out + 1, 'pending', 1000, 1);
    BEGIN
        INSERT INTO Reservation_Rooms (reservation_id, room_id) VALUES (v_new, v_room);
        RAISE NOTICE 'FAIL: double booking was NOT blocked';
    EXCEPTION WHEN exclusion_violation THEN
        RAISE NOTICE 'PASS: %', SQLERRM;
    END;
END $$;

\echo '--- TEST 2: a booking for free dates is accepted and logged'
DO $$
DECLARE
    v_new INT; v_room INT := 1; v_log INT;
BEGIN
    SELECT MAX(reservation_id) + 1 INTO v_new FROM Reservations;
    INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, status, total_price, guest_id)
    VALUES (v_new, DATE '2030-01-10', DATE '2030-01-13', 'pending', 3000, 1);
    INSERT INTO Reservation_Rooms (reservation_id, room_id) VALUES (v_new, v_room);
    SELECT COUNT(*) INTO v_log FROM Reservation_Status_Log WHERE reservation_id = v_new;
    RAISE NOTICE 'PASS: reservation % created, audit rows: %', v_new, v_log;
END $$;

\echo '--- TEST 3: status change is written to the audit log (trg_reservation_status_log)'
UPDATE Reservations SET status = 'confirmed'
 WHERE reservation_id = (SELECT MAX(reservation_id) FROM Reservations);
SELECT reservation_id, old_status, new_status
FROM Reservation_Status_Log ORDER BY log_id;

\echo '--- TEST 4: cancelled reservation frees the room again'
SELECT fn_room_is_available(1, DATE '2030-01-10', DATE '2030-01-13') AS free_before;
UPDATE Reservations SET status = 'cancelled'
 WHERE reservation_id = (SELECT MAX(reservation_id) FROM Reservations);
SELECT fn_room_is_available(1, DATE '2030-01-10', DATE '2030-01-13') AS free_after_cancel;

\echo '--- TEST 5: fn_reservation_total equals stored total_price'
SELECT reservation_id, total_price, fn_reservation_total(reservation_id) AS recalculated
FROM Reservations WHERE reservation_id IN (1, 2, 3) ORDER BY 1;

\echo '--- TEST 6: fn_cancel_expired_reservations(24)'
INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, status, total_price, created_at, guest_id)
VALUES (9001, DATE '2030-05-01', DATE '2030-05-03', 'pending', 5000, CURRENT_TIMESTAMP - INTERVAL '30 hours', 2);
SELECT fn_cancel_expired_reservations(24) AS cancelled_now;
SELECT reservation_id, status FROM Reservations WHERE reservation_id = 9001;

\echo '--- TEST 7: CHECK constraints reject invalid data'
DO $$
BEGIN
    BEGIN
        UPDATE Reservations SET status = 'maybe' WHERE reservation_id = 1;
        RAISE NOTICE 'FAIL: invalid status accepted';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS: %', SQLERRM; END;
    BEGIN
        INSERT INTO Payments (payment_id, amount, payment_method, payment_date, status, reservation_id)
        VALUES (9999, -50, 'card', CURRENT_DATE, 'paid', 1);
        RAISE NOTICE 'FAIL: negative amount accepted';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS: %', SQLERRM; END;
    BEGIN
        INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, guest_id)
        VALUES (9998, DATE '2030-02-10', DATE '2030-02-05', 1);
        RAISE NOTICE 'FAIL: check-out before check-in accepted';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS: %', SQLERRM; END;
END $$;

\echo '--- TEST 8: views'
SELECT * FROM v_reservation_details ORDER BY reservation_id LIMIT 3;
SELECT hotel, city, rooms, active_reservations, booked_revenue FROM v_hotel_statistics ORDER BY booked_revenue DESC LIMIT 3;

ROLLBACK;
