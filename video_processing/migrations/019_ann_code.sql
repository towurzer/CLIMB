-- What the vector indexes hold: the code of a vector, sign(x - centre), or sign(x) without a centre.
--
-- An index on an expression makes Postgres compute the expression again for every row the index
-- returns, because the query orders by it. Nobody reads the result, the index has the order, but it
-- takes the whole vector, 2 KB from the TOAST table: 4000 reads per signal, one after another, 2 of
-- the 3 seconds of a new V3C search on the laptop (EXPERIMENTS.md, 2026-12-29). So this function
-- answers NULL without touching the vector while climb.codes_in_index is on.
--
-- That is only right for a query that takes its order from the index. A plan that sorts would sort
-- NULLs, and an INSERT would leave the row out of the index. retrievers._ann_rerank looks at the plan
-- before it switches it on, for that one statement.
--
-- Every name in the body has its schema, pg_restore runs with an empty search_path (see 016).
CREATE FUNCTION ann_code(embedding halfvec, centre halfvec)
    RETURNS bit
    LANGUAGE plpgsql
    IMMUTABLE PARALLEL SAFE
    COST 170
AS
$$
BEGIN
    IF current_setting('climb.codes_in_index', true) = 'on' THEN
        RETURN NULL;
    END IF;
    IF centre IS NULL THEN
        RETURN public.binary_quantize(embedding);
    END IF;
    RETURN public.binary_quantize(embedding OPERATOR(public.-) centre);
END
$$;
