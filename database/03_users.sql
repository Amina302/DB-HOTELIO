-- User accounts (registration and login). Password is stored only as a salted hash.
CREATE TABLE Users (
    user_id       INTEGER PRIMARY KEY,
    email         VARCHAR(100) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role          VARCHAR(10) NOT NULL DEFAULT 'guest' CHECK (role IN ('guest', 'admin')),
    guest_id      INTEGER UNIQUE,                  -- 1:1 link to Guests (NULL for administrators)
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (guest_id) REFERENCES Guests(guest_id)
);
