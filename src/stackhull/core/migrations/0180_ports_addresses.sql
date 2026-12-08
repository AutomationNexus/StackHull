-- WP-18: host port binds and static container addresses (ARCH s4).
CREATE TABLE ports (
    app_id         TEXT NOT NULL,
    container      TEXT NOT NULL,
    container_port INTEGER NOT NULL,
    proto          TEXT NOT NULL CHECK (proto IN ('tcp', 'udp')),
    family         TEXT NOT NULL CHECK (family IN ('v4', 'v6')),
    host_ip        TEXT NOT NULL,
    host_port      INTEGER NOT NULL CHECK (host_port BETWEEN 1 AND 65535),
    created_at     TEXT NOT NULL,
    PRIMARY KEY (app_id, container, container_port, proto, family)
);

CREATE TABLE addresses (
    app_id     TEXT NOT NULL,
    container  TEXT NOT NULL,
    network    TEXT NOT NULL,
    family     TEXT NOT NULL CHECK (family IN ('v4', 'v6')),
    address    TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (app_id, container, network, family),
    UNIQUE (network, address)
);
