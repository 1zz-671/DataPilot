-- 模拟快照，时间均为上海本地时间，金额存整数分。
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, paid_at TEXT, region TEXT NOT NULL,
    paid_cents INTEGER NOT NULL CHECK (paid_cents >= 0)
);
CREATE TABLE items (
    order_id INTEGER REFERENCES orders, category TEXT NOT NULL, share_cents INTEGER NOT NULL
);
CREATE TABLE refunds (
    id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders,
    refunded_at TEXT NOT NULL, cents INTEGER NOT NULL CHECK (cents > 0)
);

INSERT INTO orders VALUES
 (1,'2026-08-31 23:59:59','福建',9000),
 (2,'2026-09-01 00:00:00','福建',10000),
 (3,'2026-09-01 10:00:00','浙江',8000),
 (4,'2026-09-12 08:00:00','广东',7000),
 (5,'2026-09-12 19:00:00','北京',5500),
 (6,'2026-09-21 20:00:00','江苏',4000),
 (7,'2026-09-27 20:00:00','四川',3000),
 (8,'2026-09-30 23:59:59','福建',2001),
 (9,'2026-10-01 00:00:00','福建',60000),
 (10,NULL,'广东',0);
INSERT INTO items VALUES
 (1,'食品',9000),(2,'食品',3000),(2,'食品',1000),(2,'图书',6000),
 (3,'图书',8000),(4,'食品',7000),(5,'图书',5500),(6,'食品',4000),
 (7,'图书',3000),(8,'食品',2001),(9,'食品',60000),(10,'图书',0);
INSERT INTO refunds VALUES
 (1,1,'2026-09-01 09:00:00',500),
 (2,2,'2026-09-02 09:00:00',1000),
 (3,2,'2026-09-03 09:00:00',1500),
 (4,3,'2026-10-01 00:00:00',800);
