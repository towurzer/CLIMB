-- The average vector of a table that is searched by centred codes, sign(x - centre) instead of
-- sign(x). Its index holds the same vector as a constant (db/index_ops.py), and a query has to
-- subtract exactly that one to match the index, so this is written together with the index and
-- never on its own. A table without a row here is searched by plain codes.
CREATE TABLE ann_centre
(
    table_name TEXT     NOT NULL,
    model_id   SMALLINT NOT NULL REFERENCES embedding_model (model_id),
    centre     HALFVEC  NOT NULL,
    PRIMARY KEY (table_name, model_id)
);
