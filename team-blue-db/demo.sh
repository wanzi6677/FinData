#!/usr/bin/env bash
# Standalone demonstration for an isolated, disposable postgres:16 container.
set -euo pipefail
export PGUSER=postgres
src=demo_source
dst=demo_restored
createdb "$src"
createdb "$dst"
db() { psql -X -q -v ON_ERROR_STOP=1 -d "$src" "$@"; }
db <<'SQL'
CREATE TABLE migrations (version text PRIMARY KEY, digest text NOT NULL);
SQL

cat > /tmp/001.sql <<'SQL'
CREATE TABLE outbox (
  topic text NOT NULL, event_id int NOT NULL, attempts int NOT NULL DEFAULT 0,
  state text NOT NULL DEFAULT 'pending', ready_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (topic, event_id)
);
SQL
apply_version() {
  local digest previous
  digest=$(sha256sum /tmp/001.sql | cut -d' ' -f1)
  previous=$(db -Atc "SELECT digest FROM migrations WHERE version = '001'")
  if [[ -n "$previous" ]]; then
    [[ "$previous" == "$digest" ]] || { echo 'Changed version rejected'; return 1; }
    echo 'Unchanged version skipped'
    return
  fi
  db -1 -f /tmp/001.sql -c "INSERT INTO migrations VALUES ('001', '$digest')"
}
apply_version
apply_version
db <<'SQL'
BEGIN;
INSERT INTO outbox (topic,event_id) VALUES ('sample',1),('sample',1),('sample',2),('sample',3)
ON CONFLICT DO NOTHING;
CREATE FUNCTION record_failure(id int) RETURNS void LANGUAGE sql AS $$
  UPDATE outbox SET attempts = attempts+1,
    state = CASE WHEN attempts+1 >= 3 THEN 'dead' ELSE 'retry' END,
    ready_at = now() + make_interval(secs => least(3600,60*power(2,attempts)))
  WHERE topic='sample' AND event_id=id AND state IN ('pending','retry') AND ready_at<=now()
$$;
SELECT record_failure(2);
SELECT record_failure(2); -- not yet due
DO $$
BEGIN
  ASSERT (SELECT count(*)=3 FROM outbox);
  ASSERT (SELECT attempts=1 AND ready_at=now()+interval '60 seconds' FROM outbox WHERE event_id=2);
  FOR n IN 1..3 LOOP
    UPDATE outbox SET ready_at=now() WHERE event_id=3;
    PERFORM record_failure(3);
  END LOOP;
  ASSERT (SELECT state='dead' FROM outbox WHERE event_id=3);
  ASSERT (SELECT count(*)=1 FROM outbox WHERE state IN ('pending','retry') AND ready_at<=now());
END $$;
SELECT event_id,state,attempts FROM outbox ORDER BY event_id;
COMMIT;
SQL

pg_dump -Fc -f /tmp/sample.dump "$src"
sha256sum /tmp/sample.dump > /tmp/sample.sha256
sha256sum -c /tmp/sample.sha256
pg_restore --exit-on-error -d "$dst" /tmp/sample.dump
for table in migrations outbox; do
  for database in "$src" "$dst"; do
    psql -X -v ON_ERROR_STOP=1 -d "$database" -c "COPY (SELECT * FROM $table ORDER BY 1,2) TO STDOUT WITH CSV" > "/tmp/$database.csv"
  done
  cmp "/tmp/$src.csv" "/tmp/$dst.csv"
  echo "$table restore verified"
done
