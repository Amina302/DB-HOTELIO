-- =====================================================================
-- Key queries of the Hotel Reservation System (joins, aggregation, subqueries, window functions)
--   psql -d hotel -f 07_queries.sql
-- =====================================================================

\echo '=== Q1. Financial result per hotel: booked amount, paid amount and debt (uses view v_reservation_details)'
SELECT hotel, city,
       COUNT(*)                         AS reservations,
       SUM(total_price)                 AS booked,
       SUM(paid_amount)                 AS paid,
       SUM(balance)                     AS outstanding,
       ROUND(100 * SUM(paid_amount) / NULLIF(SUM(total_price), 0), 1) AS paid_pct
FROM v_reservation_details
WHERE status <> 'cancelled'
GROUP BY hotel, city
ORDER BY booked DESC
LIMIT 5;

\echo '=== Q2. Loyal guests: at least 2 completed stays, with nights spent and money paid'
SELECT g.full_name,
       COUNT(DISTINCT r.reservation_id)                AS stays,
       SUM(r.check_out_date - r.check_in_date)         AS nights,
       SUM(p.amount)                                   AS paid_total
FROM Guests g
JOIN Reservations r ON r.guest_id = g.guest_id AND r.status = 'completed'
JOIN Payments p     ON p.reservation_id = r.reservation_id AND p.status = 'paid'
GROUP BY g.guest_id, g.full_name
HAVING COUNT(DISTINCT r.reservation_id) >= 2
ORDER BY paid_total DESC, g.full_name;

\echo '=== Q3. Most popular room type in every hotel (CTE + window function RANK)'
WITH bookings AS (
    SELECT h.name AS hotel, t.name AS room_type, COUNT(*) AS bookings
    FROM Reservation_Rooms rr
    JOIN Reservations r ON r.reservation_id = rr.reservation_id AND r.status <> 'cancelled'
    JOIN Rooms ro       ON ro.room_id = rr.room_id
    JOIN Hotels h       ON h.hotel_id = ro.hotel_id
    JOIN RoomTypes t    ON t.room_type_id = ro.room_type_id
    GROUP BY h.name, t.name
), ranked AS (
    SELECT *, RANK() OVER (PARTITION BY hotel ORDER BY bookings DESC) AS rnk
    FROM bookings
)
SELECT hotel, room_type, bookings
FROM ranked
WHERE rnk = 1
ORDER BY bookings DESC, hotel
LIMIT 6;

\echo '=== Q4. Free rooms in a city for given dates, cheapest first (correlated NOT EXISTS; used by the search page)'
SELECT h.name AS hotel, ro.room_number, t.name AS room_type, t.capacity, t.price_per_night
FROM Rooms ro
JOIN Hotels h    ON h.hotel_id = ro.hotel_id
JOIN RoomTypes t ON t.room_type_id = ro.room_type_id
WHERE h.city = 'Almaty'
  AND t.capacity >= 2
  AND ro.status <> 'maintenance'
  AND NOT EXISTS (
        SELECT 1
        FROM Reservation_Rooms rr
        JOIN Reservations r ON r.reservation_id = rr.reservation_id
        WHERE rr.room_id = ro.room_id
          AND r.status <> 'cancelled'
          AND r.check_in_date  < DATE '2026-12-24'
          AND r.check_out_date > DATE '2026-12-20')
ORDER BY t.price_per_night, h.name
LIMIT 5;

\echo '=== Q5. Revenue of extra services and the share of each service (window SUM() OVER ())'
SELECT s.name,
       SUM(rs.quantity)                         AS units_sold,
       SUM(rs.quantity * s.price)               AS revenue,
       ROUND(100.0 * SUM(rs.quantity * s.price) / SUM(SUM(rs.quantity * s.price)) OVER (), 1) AS share_pct
FROM Reservation_Services rs
JOIN Services s ON s.service_id = rs.service_id
GROUP BY s.service_id, s.name
ORDER BY revenue DESC
LIMIT 5;
