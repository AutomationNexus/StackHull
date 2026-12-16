-- A value-free identity for each secret write, so a request can later remove only the value it stored.
--
-- One additive, nullable column on secrets_index:
--   write_id  a random id SecretStore.set stores with every write (and returns as the write's stamp). A stamped
--             delete removes the row only while it still carries that id, in the same transaction as the file,
--             so a later write of the same name, from this or another process, is never removed by it.
-- Existing rows get a fresh random id: a stamp taken before this migration (the old inode:mtime form) never
-- matches one, so such a delete keeps the value instead of guessing. Forward-only; an older release refuses a
-- database that carries this id (DatabaseTooNew), so a code revert must keep this file.
ALTER TABLE secrets_index ADD COLUMN write_id TEXT;
UPDATE secrets_index SET write_id = lower(hex(randomblob(16)));
