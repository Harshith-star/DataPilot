-- Tables for the Olist data. load.py runs this inside the olist schema only.
-- The six loaded tables have no primary keys on purpose: duplicate keys must
-- load, so the quality checks can report them.
CREATE TABLE IF NOT EXISTS orders (
    order_id                      text,
    customer_id                   text,
    order_status                  text,
    order_purchase_timestamp      timestamp,
    order_approved_at             timestamp,
    order_delivered_carrier_date  timestamp,
    order_delivered_customer_date timestamp,
    order_estimated_delivery_date timestamp
);
CREATE TABLE IF NOT EXISTS order_items (
    order_id            text,
    order_item_id       integer,
    product_id          text,
    seller_id           text,
    shipping_limit_date timestamp,
    price               numeric(10, 2),
    freight_value       numeric(10, 2)
);
CREATE TABLE IF NOT EXISTS payments (
    order_id             text,
    payment_sequential   integer,
    payment_type         text,
    payment_installments integer,
    payment_value        numeric(10, 2)
);
CREATE TABLE IF NOT EXISTS customers (
    customer_id              text,
    customer_unique_id       text,
    customer_zip_code_prefix text,  -- text keeps leading zeros
    customer_city            text,
    customer_state           text
);
CREATE TABLE IF NOT EXISTS products (  -- "lenght" is spelled this way in the source
    product_id                 text,
    product_category_name      text,
    product_name_lenght        integer,
    product_description_lenght integer,
    product_photos_qty         integer,
    product_weight_g           integer,
    product_length_cm          integer,
    product_height_cm          integer,
    product_width_cm           integer
);
CREATE TABLE IF NOT EXISTS sellers (
    seller_id              text,
    seller_zip_code_prefix text,
    seller_city            text,
    seller_state           text
);

-- Not unique, for the same reason. They keep the quality checks' look-ups fast.
CREATE INDEX IF NOT EXISTS orders_key ON orders (order_id);
CREATE INDEX IF NOT EXISTS order_items_key ON order_items (order_id, order_item_id);
CREATE INDEX IF NOT EXISTS payments_key ON payments (order_id, payment_sequential);
CREATE INDEX IF NOT EXISTS customers_key ON customers (customer_id);
CREATE INDEX IF NOT EXISTS products_key ON products (product_id);
CREATE INDEX IF NOT EXISTS sellers_key ON sellers (seller_id);

-- One row per order. Money is in Brazilian reais.
CREATE TABLE IF NOT EXISTS order_summary (
    order_id                text PRIMARY KEY,
    split                   text NOT NULL CHECK (split IN ('development', 'test', 'excluded')),
    customer_id             text,
    status                  text,
    item_count              integer NOT NULL,  -- 0 if the order has no items
    total_price             numeric(12, 2),    -- null if the order has no items
    total_freight           numeric(12, 2),
    total_payment           numeric(12, 2),    -- null if the order has no payments
    payment_type            text,              -- the type that paid most of the order
    payment_type_count      integer NOT NULL,  -- more than 1 means a mix of types
    product_weight_g        bigint,            -- all items; null if any weight is unknown
    purchased_at            timestamp,
    approved_at             timestamp,
    handed_to_carrier_at    timestamp,
    delivered_at            timestamp,
    estimated_delivery_at   timestamp
);

-- Development period only.
CREATE TABLE IF NOT EXISTS quality_results (
    position   smallint PRIMARY KEY,
    area       text NOT NULL,
    check_name text NOT NULL UNIQUE,
    kind       text NOT NULL CHECK (kind IN ('fault', 'info')),
    found      bigint NOT NULL,
    checked    bigint NOT NULL
);

-- Anomaly experiment. Each set mixes real orders with faulty copies under new
-- case numbers. Which cases are faulty is NOT stored in the database.
CREATE TABLE IF NOT EXISTS anomaly_orders (
    case_set       text,  -- tuning or test
    case_id        integer,
    customer_state text,
    total_payment  double precision,
    installments   integer,
    PRIMARY KEY (case_set, case_id)
);
CREATE TABLE IF NOT EXISTS anomaly_items (
    case_set     text,
    case_id      integer,
    item         integer,
    price        double precision,
    freight      double precision,
    weight_g     double precision,
    category     text,
    seller_state text,
    PRIMARY KEY (case_set, case_id, item)
);
CREATE TABLE IF NOT EXISTS anomaly_scores (
    case_set text,
    case_id  integer,
    rules    double precision[] NOT NULL,  -- one deviation per rule, in the order of detectors.RULES
    ml       double precision[] NOT NULL,  -- one score per forest tried; higher is more unusual
    PRIMARY KEY (case_set, case_id)
);
CREATE TABLE IF NOT EXISTS anomaly_settings (
    only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
    settings jsonb NOT NULL
);
