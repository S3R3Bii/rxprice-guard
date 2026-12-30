-- Bind service and known as ISO dates. A subsequent correction cannot hide history.
SELECT s.id,s.sha256,s.observed_on,s.uri,s.complete,s.kind,s.snapshot_date,
       s.publication_date,s.record_count,s.reported_count,s.page_offset,s.resource_id,s.revision
FROM source s
WHERE s.snapshot_date=(
    SELECT MAX(snapshot_date) FROM source WHERE snapshot_date<=:service AND observed_on<=:known
) AND s.observed_on<=:known
AND NOT EXISTS (
    SELECT 1 FROM supersession e JOIN source newer ON newer.id=e.child
    WHERE e.parent=s.id AND newer.observed_on<=:known
) ORDER BY s.sha256;

-- Run only for a single live source on the exact service date. No fallback to older data.
SELECT record_index,description,effective,price,unit FROM rate
WHERE source_id=:source_id AND ndc=:ndc AND effective<=:service ORDER BY record_index;
