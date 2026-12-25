"""Create a redacted recovery manifest from an isolated PostgreSQL restore."""
import json
import os
from pathlib import Path
import tempfile

from django.core.management.base import BaseCommand, CommandError

from mcp_signing_keys.recovery import RecoveryVerificationError, create_backup_manifest


class Command(BaseCommand):
    help = (
        "Create a signing-key recovery manifest from an isolated PostgreSQL restore. "
        "The manifest contains no private or root key material."
    )

    def add_arguments(self, parser):
        parser.add_argument("--backup-id", required=True)
        parser.add_argument("--backup-file", required=True)
        parser.add_argument("--application-release", required=True)
        parser.add_argument("--schema-identifier", required=True)
        parser.add_argument("--output", required=True)

    def handle(self, *args, **options):
        output = Path(options["output"])
        if output.exists() or output.is_symlink():
            raise CommandError("Refusing to overwrite an existing manifest or symlink.")
        try:
            manifest = create_backup_manifest(
                backup_id=options["backup_id"],
                backup_file=options["backup_file"],
                application_release=options["application_release"],
                schema_identifier=options["schema_identifier"],
            )
            output.parent.mkdir(parents=False, exist_ok=True)
            fd, temporary_name = tempfile.mkstemp(
                prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent)
            )
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(manifest, stream, sort_keys=True, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary_name, output)
            except Exception:
                try:
                    os.unlink(temporary_name)
                except OSError:
                    pass
                raise
        except (OSError, ValueError, RecoveryVerificationError) as exc:
            raise CommandError(str(exc)) from exc

        inventory = manifest["signing_keys"]
        self.stdout.write(
            self.style.SUCCESS(
                f"Manifest created: {output} | keys={inventory['key_count']} | "
                f"root_versions={inventory['root_key_versions']} | "
                f"envelopes={inventory['envelope_versions']}"
            )
        )
