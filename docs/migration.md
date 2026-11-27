# Migration and rollback

Pre-1.0: no stable-API promise. The SQLite schema has no migration tool yet; `events` rows carry `schema_version`
(currently 1) and are never rewritten.

- **Schema change:** record IDs are now unique per tenant (`PRIMARY KEY (tenant_id, id)`). Databases created earlier
  keep the old global keys; copy their rows into a new database to get the new schema.
- **Outbox:** jobs now carry `tenant_id` (pass it to `enqueue`). Older outbox tables gain the column automatically;
  their jobs have no tenant, and `job_id` stays globally unique in those databases.
- **Upgrade:** take `backup_database`, install the new version, run `python -m agent_memory smoke`, then
  `verify_integrity` on your conversations.
- **Rollback:** reinstall the previous version and restore the backup (changes made after it are lost; see the
  operator playbook on re-applying deletions).
- **Embedding model change:** use `EmbeddingMigrationEngine` (parallel index, parity check, cutover); the ledger is untouched.
