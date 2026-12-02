\timing off
ALTER TABLE Reservation_Rooms DISABLE TRIGGER trg_double_booking;
ALTER TABLE Reservations DISABLE TRIGGER trg_reservation_status_log;
DROP INDEX IF EXISTS idx_resrooms_room, idx_reservations_dates, idx_reservations_guest, idx_payments_reservation;

INSERT INTO Reservations (reservation_id, check_in_date, check_out_date, status, total_price, created_at, guest_id)
SELECT 10000 + g::int,
       d, d + (1 + (g % 7)::int),
       (ARRAY['completed','completed','confirmed','cancelled','pending'])[1 + (g % 5)],
       10000 + ((g % 90) * 1000)::int,
       d, 1 + (g % 50)::int
FROM (SELECT g, DATE '2024-01-01' + (((g * 7919) % 1100)::int) AS d FROM generate_series(1::bigint, 300000) g) s;

INSERT INTO Reservation_Rooms (reservation_id, room_id)
SELECT 10000 + g, 1 + ((g * 31) % 50)::int FROM generate_series(1::bigint, 300000) g;
ANALYZE;
SELECT 'reservations' AS tbl, COUNT(*) FROM Reservations UNION ALL SELECT 'reservation_rooms', COUNT(*) FROM Reservation_Rooms;

\echo '##### BEFORE: no secondary indexes'
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, TIMING OFF)
SELECT r.reservation_id, r.check_in_date, r.check_out_date
FROM Reservation_Rooms rr
JOIN Reservations r ON r.reservation_id = rr.reservation_id
WHERE rr.room_id = 7 AND r.status <> 'cancelled'
  AND r.check_in_date < DATE '2026-12-24' AND r.check_out_date > DATE '2026-12-20';

CREATE INDEX idx_resrooms_room ON Reservation_Rooms (room_id);
ANALYZE Reservation_Rooms;
\echo '##### AFTER: idx_resrooms_room'
EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, TIMING OFF)
SELECT r.reservation_id, r.check_in_date, r.check_out_date
FROM Reservation_Rooms rr
JOIN Reservations r ON r.reservation_id = rr.reservation_id
WHERE rr.room_id = 7 AND r.status <> 'cancelled'
  AND r.check_in_date < DATE '2026-12-24' AND r.check_out_date > DATE '2026-12-20';
