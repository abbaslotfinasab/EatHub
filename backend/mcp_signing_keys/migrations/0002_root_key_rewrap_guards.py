from django.db import migrations


FORWARD = r"""
CREATE OR REPLACE FUNCTION mcp_signing_key_guard_update() RETURNS trigger AS $$
DECLARE
    allowed_key_id text;
    allowed_actor_id text;
BEGIN
    IF NEW.key_id IS DISTINCT FROM OLD.key_id
       OR NEW.algorithm IS DISTINCT FROM OLD.algorithm
       OR NEW.public_jwk IS DISTINCT FROM OLD.public_jwk THEN
        RAISE EXCEPTION 'MCP signing-key identity is immutable' USING ERRCODE = '55000';
    END IF;

    IF NEW.encrypted_private_key IS DISTINCT FROM OLD.encrypted_private_key
       OR NEW.encryption_key_version IS DISTINCT FROM OLD.encryption_key_version THEN
        allowed_key_id := current_setting('eathub.signing_key_rewrap_key_id', true);
        allowed_actor_id := current_setting('eathub.signing_key_rewrap_actor_id', true);

        IF allowed_key_id IS DISTINCT FROM OLD.key_id
           OR allowed_actor_id IS NULL
           OR allowed_actor_id !~ '^[1-9][0-9]*$'
           OR NEW.encryption_key_version <= OLD.encryption_key_version
           OR (to_jsonb(NEW) - ARRAY['encrypted_private_key', 'encryption_key_version', 'updated_at'])
              IS DISTINCT FROM
              (to_jsonb(OLD) - ARRAY['encrypted_private_key', 'encryption_key_version', 'updated_at']) THEN
            RAISE EXCEPTION 'MCP signing-key cryptographic material may change only through root-key rewrap' USING ERRCODE = '55000';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER mcp_signing_key_guard_update
BEFORE UPDATE ON mcp_signing_keys_signingkey
FOR EACH ROW EXECUTE FUNCTION mcp_signing_key_guard_update();

CREATE OR REPLACE FUNCTION mcp_signing_key_require_rewrap_audit() RETURNS trigger AS $$
DECLARE
    actor_text text;
BEGIN
    IF NEW.encrypted_private_key IS DISTINCT FROM OLD.encrypted_private_key
       OR NEW.encryption_key_version IS DISTINCT FROM OLD.encryption_key_version THEN
        actor_text := current_setting('eathub.signing_key_rewrap_actor_id', true);
        IF NOT EXISTS (
            SELECT 1
              FROM mcp_signing_keys_signingkeyauditevent AS event
             WHERE event.key_id = NEW.id
               AND event.actor_id::text = actor_text
               AND event.action = 'root_key_rewrapped'
               AND event.details ->> 'from_version' = OLD.encryption_key_version::text
               AND event.details ->> 'to_version' = NEW.encryption_key_version::text
        ) THEN
            RAISE EXCEPTION 'MCP signing-key rewrap requires a matching audit event' USING ERRCODE = '55000';
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER mcp_signing_key_rewrap_audit_required
AFTER UPDATE ON mcp_signing_keys_signingkey
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION mcp_signing_key_require_rewrap_audit();

CREATE OR REPLACE FUNCTION mcp_signing_key_audit_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'MCP signing-key audit events are immutable' USING ERRCODE = '55000';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER mcp_signing_key_audit_no_update
BEFORE UPDATE OR DELETE ON mcp_signing_keys_signingkeyauditevent
FOR EACH ROW EXECUTE FUNCTION mcp_signing_key_audit_immutable();
"""

REVERSE = r"""
DROP TRIGGER IF EXISTS mcp_signing_key_audit_no_update ON mcp_signing_keys_signingkeyauditevent;
DROP FUNCTION IF EXISTS mcp_signing_key_audit_immutable();
DROP TRIGGER IF EXISTS mcp_signing_key_rewrap_audit_required ON mcp_signing_keys_signingkey;
DROP FUNCTION IF EXISTS mcp_signing_key_require_rewrap_audit();
DROP TRIGGER IF EXISTS mcp_signing_key_guard_update ON mcp_signing_keys_signingkey;
DROP FUNCTION IF EXISTS mcp_signing_key_guard_update();
"""


def install_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(FORWARD)


def remove_guards(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        with schema_editor.connection.cursor() as cursor:
            cursor.execute(REVERSE)


class Migration(migrations.Migration):
    dependencies = [("mcp_signing_keys", "0001_initial")]
    operations = [migrations.RunPython(install_guards, remove_guards)]
