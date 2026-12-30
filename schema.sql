-- Version 2. Rebuild databases made with the earlier snapshot from the original inputs.
PRAGMA foreign_keys=ON;
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS source (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE CHECK(length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
    observed_on TEXT NOT NULL,
    uri TEXT,
    complete INTEGER NOT NULL CHECK(complete IN (0,1)),
    kind TEXT NOT NULL CHECK(kind IN ('synthetic','cms')),
    snapshot_date TEXT NOT NULL CHECK(snapshot_date<=observed_on),
    publication_date TEXT CHECK(publication_date BETWEEN snapshot_date AND observed_on),
    record_count INTEGER NOT NULL CHECK(record_count>0),
    reported_count INTEGER CHECK(reported_count>=record_count),
    page_offset INTEGER NOT NULL CHECK(page_offset>=0),
    resource_id TEXT,
    revision INTEGER NOT NULL CHECK(revision>0),
    rows_sha256 TEXT NOT NULL CHECK(length(rows_sha256)=64),
    metadata_sha256 TEXT NOT NULL CHECK(length(metadata_sha256)=64),
    CHECK(complete=0 OR (page_offset=0 AND reported_count=record_count AND reported_count IS NOT NULL)),
    CHECK((kind='cms' AND complete=0 AND uri IS NOT NULL AND resource_id IS NOT NULL)
      OR (kind='synthetic' AND uri IS NULL AND resource_id IS NULL))
);
CREATE INDEX IF NOT EXISTS source_cutoff ON source(snapshot_date,observed_on);
CREATE TABLE IF NOT EXISTS supersession (
    child INTEGER NOT NULL REFERENCES source(id),
    parent INTEGER NOT NULL REFERENCES source(id),
    PRIMARY KEY(child,parent), CHECK(child<>parent)
);
CREATE INDEX IF NOT EXISTS by_parent ON supersession(parent);
CREATE TABLE IF NOT EXISTS rate (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES source(id),
    record_index INTEGER NOT NULL CHECK(record_index>=1),
    ndc TEXT NOT NULL CHECK(length(ndc)=11 AND ndc NOT GLOB '*[^0-9]*'),
    description TEXT NOT NULL,
    effective TEXT NOT NULL,
    as_of TEXT NOT NULL CHECK(effective<=as_of),
    price TEXT NOT NULL,
    unit TEXT NOT NULL CHECK(unit IN ('EA','ML','GM')),
    UNIQUE(source_id,record_index)
);
CREATE INDEX IF NOT EXISTS rate_lookup ON rate(source_id,ndc,effective);
PRAGMA user_version=2;
COMMIT;
