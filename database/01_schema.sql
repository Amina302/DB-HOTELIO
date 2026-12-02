-- Hotel Reservation System: core schema (9 tables from the ER diagram)
-- Run first:  psql -d hotel -f 01_schema.sql

CREATE TABLE Hotels (
    hotel_id    INTEGER PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    address     VARCHAR(200) NOT NULL,
    city        VARCHAR(100) NOT NULL,
    stars       INTEGER CHECK (stars BETWEEN 1 AND 5),
    phone       VARCHAR(30)
);

CREATE TABLE RoomTypes (
    room_type_id    INTEGER PRIMARY KEY,
    name            VARCHAR(50) NOT NULL,
    capacity        INTEGER NOT NULL CHECK (capacity > 0),
    price_per_night DECIMAL(10,2) NOT NULL CHECK (price_per_night >= 0),
    description     VARCHAR(300)
);

CREATE TABLE Rooms (
    room_id      INTEGER PRIMARY KEY,
    room_number  VARCHAR(10) NOT NULL,
    floor        INTEGER,
    status       VARCHAR(20) NOT NULL DEFAULT 'available',
    hotel_id     INTEGER NOT NULL,
    room_type_id INTEGER NOT NULL,
    FOREIGN KEY (hotel_id) REFERENCES Hotels(hotel_id),
    FOREIGN KEY (room_type_id) REFERENCES RoomTypes(room_type_id),
    UNIQUE (hotel_id, room_number)
);

CREATE TABLE Guests (
    guest_id        INTEGER PRIMARY KEY,
    full_name       VARCHAR(100) NOT NULL,
    email           VARCHAR(100) UNIQUE,
    phone           VARCHAR(30),
    passport_number VARCHAR(30) UNIQUE,
    date_of_birth   DATE
);

CREATE TABLE Reservations (
    reservation_id  INTEGER PRIMARY KEY,
    check_in_date   DATE NOT NULL,
    check_out_date  DATE NOT NULL,
    status          VARCHAR(20) NOT NULL DEFAULT 'confirmed',
    total_price     DECIMAL(10,2) DEFAULT 0,
    created_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    guest_id        INTEGER NOT NULL,
    FOREIGN KEY (guest_id) REFERENCES Guests(guest_id),
    CHECK (check_out_date > check_in_date)
);

-- M:N link Reservations - Rooms
CREATE TABLE Reservation_Rooms (
    reservation_id INTEGER NOT NULL,
    room_id        INTEGER NOT NULL,
    PRIMARY KEY (reservation_id, room_id),
    FOREIGN KEY (reservation_id) REFERENCES Reservations(reservation_id),
    FOREIGN KEY (room_id) REFERENCES Rooms(room_id)
);

CREATE TABLE Payments (
    payment_id     INTEGER PRIMARY KEY,
    amount         DECIMAL(10,2) NOT NULL CHECK (amount > 0),
    payment_method VARCHAR(30) NOT NULL,
    payment_date   DATE NOT NULL,
    status         VARCHAR(20) NOT NULL DEFAULT 'paid',
    reservation_id INTEGER NOT NULL,
    FOREIGN KEY (reservation_id) REFERENCES Reservations(reservation_id)
);

CREATE TABLE Services (
    service_id INTEGER PRIMARY KEY,
    name       VARCHAR(100) NOT NULL,
    price      DECIMAL(10,2) NOT NULL CHECK (price >= 0)
);

-- M:N link Reservations - Services
CREATE TABLE Reservation_Services (
    reservation_id INTEGER NOT NULL,
    service_id     INTEGER NOT NULL,
    quantity       INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
    PRIMARY KEY (reservation_id, service_id),
    FOREIGN KEY (reservation_id) REFERENCES Reservations(reservation_id),
    FOREIGN KEY (service_id) REFERENCES Services(service_id)
);

CREATE TABLE Employees (
    employee_id INTEGER PRIMARY KEY,
    full_name   VARCHAR(100) NOT NULL,
    position    VARCHAR(50) NOT NULL,
    phone       VARCHAR(30),
    hotel_id    INTEGER NOT NULL,
    FOREIGN KEY (hotel_id) REFERENCES Hotels(hotel_id)
);

