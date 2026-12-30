import gzip
import io
import json
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from comparator.management.commands.restore_pricematch import file_sha256
from comparator.models import Product


class RestoreMediaSafetyTests(TestCase):
    def make_backup(self, root, *, declare_media):
        data = root / "data.json.gz"
        with gzip.open(data, "wt", encoding="utf-8") as handle:
            handle.write("[]")
        media = root / "media.tar.gz"
        with tarfile.open(media, "w:gz") as archive:
            payload = b"restored file"
            member = tarfile.TarInfo("restored.txt")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
        files = {"data.json.gz": file_sha256(data)}
        if declare_media:
            files["media.tar.gz"] = file_sha256(media)
        (root / "manifest.json").write_text(json.dumps({"format": 1, "files": files}))

    def test_unmanifested_media_is_rejected_before_database_changes(self):
        marker = Product.objects.create(name="Keep", base_unit="BUC")
        with TemporaryDirectory() as directory:
            self.make_backup(Path(directory), declare_media=False)
            with self.assertRaisesMessage(CommandError, "nu este declarată"):
                call_command("restore_pricematch", Path(directory), confirm="RESTORE")
        self.assertTrue(Product.objects.filter(pk=marker.pk).exists())

    def test_failed_media_swap_preserves_previous_files_and_rolls_back_database(self):
        marker = Product.objects.create(name="Keep", base_unit="BUC")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            backup = root / "backup"
            backup.mkdir()
            self.make_backup(backup, declare_media=True)
            media = root / "media"
            media.mkdir()
            (media / "existing.txt").write_text("original")
            original_rename = Path.rename

            def fail_staged_swap(path, target):
                if path.name == "staged":
                    raise OSError("simulated media replacement failure")
                return original_rename(path, target)

            with override_settings(MEDIA_ROOT=media):
                with patch.object(Path, "rename", fail_staged_swap):
                    with self.assertRaises(OSError):
                        call_command("restore_pricematch", backup, confirm="RESTORE", verbosity=0)

            self.assertEqual((media / "existing.txt").read_text(), "original")
            self.assertFalse((media / "restored.txt").exists())
            self.assertTrue(Product.objects.filter(pk=marker.pk).exists())


    def test_verified_media_replaces_files_only_after_successful_restore(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            backup = root / "backup"
            backup.mkdir()
            self.make_backup(backup, declare_media=True)
            media = root / "media"
            media.mkdir()
            (media / "existing.txt").write_text("original")
            with override_settings(MEDIA_ROOT=media):
                call_command("restore_pricematch", backup, confirm="RESTORE", verbosity=0)
            self.assertFalse((media / "existing.txt").exists())
            self.assertEqual((media / "restored.txt").read_bytes(), b"restored file")

    def test_verify_command_also_validates_media_archive(self):
        with TemporaryDirectory() as directory:
            backup = Path(directory)
            self.make_backup(backup, declare_media=True)
            media = backup / "media.tar.gz"
            media.write_bytes(b"not a tar archive")
            manifest = json.loads((backup / "manifest.json").read_text())
            manifest["files"]["media.tar.gz"] = file_sha256(media)
            (backup / "manifest.json").write_text(json.dumps(manifest))
            with self.assertRaises(CommandError):
                call_command("verify_backup_restore", backup, verbosity=0)
