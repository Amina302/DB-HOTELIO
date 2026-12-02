-- Payment transactions: every QR code shown to a guest is one row
CREATE TABLE Transactions (
    transaction_id INTEGER PRIMARY KEY,
    tx_code        VARCHAR(40) NOT NULL UNIQUE,   -- e.g. TX-20261125-9F3A1C7E
    reservation_id INTEGER NOT NULL,
    method         VARCHAR(20) NOT NULL,          -- card / kaspi
    amount         DECIMAL(10,2) NOT NULL CHECK (amount > 0),
    status         VARCHAR(20) NOT NULL DEFAULT 'created',   -- created / paid / expired / cancelled
    created_at     TIMESTAMP NOT NULL,
    paid_at        TIMESTAMP,
    payment_id     INTEGER,                       -- filled in when the transaction is paid
    FOREIGN KEY (reservation_id) REFERENCES Reservations(reservation_id),
    FOREIGN KEY (payment_id) REFERENCES Payments(payment_id)
);
