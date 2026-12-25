"""Verify a backup artifact and signing keys on an isolated PostgreSQL restore."""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from mcp_signing_keys.recovery import RecoveryVerificationError, verify_backup_recovery


class Command(BaseCommand):
    help = (
        "Verify a backup artifact and every restored signing key against a recovery "
        "manifest. Run only after restoring into an isolated PostgreSQL environment."
    )

    def add_arguments(self, parser):
        parser.add_argument("--manifest", required=True)
        parser.add_argument("--backup-file", required=True)
        parser.add_argument("--application-release", required=True)
        parser.add_argument("--schema-identifier", required=True)

    def handle(self, *args, **options):
        try:
            manifest_path = Path(options["manifest"])
            if manifest_path.is_symlink() or not manifest_path.is_file():
                raise CommandError("Recovery manifest must be a regular, non-symlink file.")
            with manifest_path.open("r", encoding="utf-8") as stream:
                manifest = json.load(stream)
            report = verify_backup_recovery(
                manifest=manifest,
                backup_file=options["backup_file"],
                application_release=options["application_release"],
                schema_identifier=options["schema_identifier"],
            )
        except (OSError, UnicodeError, json.JSONDecodeError, RecoveryVerificationError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(json.dumps(report, sort_keys=True, indent=2))
        self.stdout.write(self.style.SUCCESS("Signing-key backup recovery verification passed."))
