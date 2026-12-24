CREATE TABLE parents (
    id UUID PRIMARY KEY
);

CREATE TABLE children (
    id UUID PRIMARY KEY,
    parent_id UUID NOT NULL REFERENCES parents(id)
);
