# Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
# Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
# External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.

from __future__ import annotations

import hashlib
import hmac
import io
import json
import lzma
import os
import secrets
import shutil
import struct
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

from archivers.base_archiver import BaseArchiver

MAGIC = b"OPTF"
FORMAT_VERSION = 1
FLAG_ENCRYPTED = 0x01
FLAG_COMPRESSED_LZMA2 = 0x02

OS_CODE_MAP = {"linux": 1, "windows": 2}
HEADER_STRUCT = struct.Struct(">4sBBBBH")  # magic, ver, flags, os_code, reserved, header_json_len
SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
HASH_LEN = 32
PBKDF2_ITERS = 200_000


def _try_aes_gcm_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes) -> bytes | None:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore
    except ImportError:
        return None
    aesgcm = AESGCM(key)
    return aesgcm.encrypt(nonce, plaintext, aad)


def _try_aes_gcm_decrypt(key: bytes, nonce: bytes, ciphertext_and_tag: bytes, aad: bytes) -> bytes | None:
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore
    except ImportError:
        return None
    aesgcm = AESGCM(key)
    return aesgcm.decrypt(nonce, ciphertext_and_tag, aad)


def _openssl_etm_encrypt(enc_key: bytes, mac_key: bytes, iv16: bytes, plaintext: bytes, aad: bytes) -> bytes:
    if not shutil.which("openssl"):
        raise RuntimeError(
            "Neither Python 'cryptography' nor 'openssl' CLI is available for .ofpkg encryption. "
            "Install 'cryptography' or 'openssl', or pass --no-encrypt for unencrypted dev builds."
        )
    res = subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-K", enc_key.hex(), "-iv", iv16.hex()],
        input=plaintext,
        capture_output=True,
        check=True,
    )
    ciphertext = res.stdout
    mac = hmac.new(mac_key, aad + iv16 + ciphertext, hashlib.sha256).digest()
    return ciphertext + mac


def _openssl_etm_decrypt(enc_key: bytes, mac_key: bytes, iv16: bytes, payload_and_mac: bytes, aad: bytes) -> bytes:
    if len(payload_and_mac) < HASH_LEN:
        raise ValueError("Corrupted .ofpkg container (truncated MAC).")
    ciphertext = payload_and_mac[:-HASH_LEN]
    expected_mac = payload_and_mac[-HASH_LEN:]
    actual_mac = hmac.new(mac_key, aad + iv16 + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_mac, actual_mac):
        raise ValueError("Authentication failed: wrong archive passphrase or tampered .ofpkg payload.")
    if not shutil.which("openssl"):
        raise RuntimeError("Missing 'openssl' CLI or Python 'cryptography' to decrypt .ofpkg.")
    res = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-K", enc_key.hex(), "-iv", iv16.hex()],
        input=ciphertext,
        capture_output=True,
        check=True,
    )
    return res.stdout


class OptiContainerArchiver(BaseArchiver):
    """Custom .ofpkg container: OPTF header (AAD) + LZMA2 compressed tar + authenticated AES-256."""

    extension = ".ofpkg"

    def pack(
        self,
        source_dir: Path,
        output_file: Path,
        metadata: dict[str, Any],
        passphrase: str | None = None,
        dict_mb: int = 16,
    ) -> Path:
        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w") as tf:
            for item in sorted(source_dir.rglob("*")):
                tf.add(item, arcname=item.relative_to(source_dir).as_posix(), recursive=False)

        filters = [
            {
                "id": lzma.FILTER_LZMA2,
                "preset": 6,
                "dict_size": max(4, dict_mb) * 1024 * 1024,
            }
        ]
        compressed = lzma.compress(tar_buf.getvalue(), format=lzma.FORMAT_XZ, filters=filters)
        payload_sha = hashlib.sha256(compressed).digest()

        flags = FLAG_COMPRESSED_LZMA2
        cipher_mode = "none"
        salt = b"\x00" * SALT_LEN
        nonce = b"\x00" * NONCE_LEN

        if passphrase:
            flags |= FLAG_ENCRYPTED
            salt = secrets.token_bytes(SALT_LEN)
            nonce = secrets.token_bytes(NONCE_LEN)
            dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, PBKDF2_ITERS, dklen=64)
            enc_key, mac_key = dk[:32], dk[32:]
            # Probe crypto backend early so metadata records the exact scheme
            probe_header = json.dumps(
                {**metadata, "cipher": "aes-256-gcm", "codec": f"lzma2-dict{dict_mb}m"},
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            encrypted = _try_aes_gcm_encrypt(enc_key, nonce, compressed, probe_header)
            if encrypted is not None:
                cipher_mode = "aes-256-gcm"
                header_bytes = probe_header
                body = encrypted
            else:
                cipher_mode = "aes-256-cbc-hmac-sha256"
                header_bytes = json.dumps(
                    {**metadata, "cipher": cipher_mode, "codec": f"lzma2-dict{dict_mb}m"},
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode("utf-8")
                iv16 = hashlib.sha256(nonce + salt).digest()[:16]
                body = _openssl_etm_encrypt(enc_key, mac_key, iv16, compressed, header_bytes)
        else:
            header_bytes = json.dumps(
                {**metadata, "cipher": cipher_mode, "codec": f"lzma2-dict{dict_mb}m"},
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
            body = compressed

        os_code = OS_CODE_MAP.get(metadata.get("os", "linux"), 0)
        fixed_hdr = HEADER_STRUCT.pack(
            MAGIC,
            FORMAT_VERSION,
            flags,
            os_code,
            0,
            len(header_bytes),
        )

        output_file.parent.mkdir(parents=True, exist_ok=True)
        with output_file.open("wb") as f:
            f.write(fixed_hdr)
            f.write(header_bytes)
            f.write(salt)
            f.write(nonce)
            f.write(payload_sha)
            f.write(body)

        return output_file

    def _read_container(self, archive_file: Path) -> tuple[int, bytes, dict[str, Any], bytes, bytes, bytes, bytes]:
        raw = archive_file.read_bytes()
        if len(raw) < HEADER_STRUCT.size + SALT_LEN + NONCE_LEN + HASH_LEN:
            raise ValueError(f"Invalid .ofpkg file (too small): {archive_file}")

        magic, ver, flags, _os_code, _res, hdr_len = HEADER_STRUCT.unpack_from(raw, 0)
        if magic != MAGIC or ver != FORMAT_VERSION:
            raise ValueError(f"Unsupported .ofpkg magic/version in {archive_file}")

        pos = HEADER_STRUCT.size
        header_bytes = raw[pos : pos + hdr_len]
        pos += hdr_len
        salt = raw[pos : pos + SALT_LEN]
        pos += SALT_LEN
        nonce = raw[pos : pos + NONCE_LEN]
        pos += NONCE_LEN
        payload_sha = raw[pos : pos + HASH_LEN]
        pos += HASH_LEN
        body = raw[pos:]
        header_meta = json.loads(header_bytes.decode("utf-8"))
        return flags, header_bytes, header_meta, salt, nonce, payload_sha, body

    def inspect(self, archive_file: Path) -> dict[str, Any]:
        flags, _hb, header_meta, _s, _n, _ps, _body = self._read_container(archive_file)
        return {
            **header_meta,
            "encrypted": bool(flags & FLAG_ENCRYPTED),
            "compressed": bool(flags & FLAG_COMPRESSED_LZMA2),
            "size_bytes": archive_file.stat().st_size,
        }

    def unpack(
        self,
        archive_file: Path,
        dest_dir: Path,
        passphrase: str | None = None,
    ) -> dict[str, Any]:
        flags, header_bytes, header_meta, salt, nonce, expected_sha, body = self._read_container(archive_file)

        if flags & FLAG_ENCRYPTED:
            if not passphrase:
                raise ValueError("Archive is encrypted; provide passphrase via OPTIFI_ARCHIVE_KEY or prompt.")
            dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, PBKDF2_ITERS, dklen=64)
            enc_key, mac_key = dk[:32], dk[32:]
            cipher = header_meta.get("cipher", "aes-256-gcm")
            if cipher == "aes-256-gcm":
                decrypted = _try_aes_gcm_decrypt(enc_key, nonce, body, header_bytes)
                if decrypted is None:
                    raise RuntimeError("Install Python 'cryptography' to decrypt AES-256-GCM .ofpkg bundles.")
                compressed = decrypted
            else:
                iv16 = hashlib.sha256(nonce + salt).digest()[:16]
                compressed = _openssl_etm_decrypt(enc_key, mac_key, iv16, body, header_bytes)
        else:
            compressed = body

        actual_sha = hashlib.sha256(compressed).digest()
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise ValueError("Compressed payload SHA-256 mismatch.")

        tar_bytes = lzma.decompress(compressed) if (flags & FLAG_COMPRESSED_LZMA2) else compressed
        dest_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
            # Prevent path traversal outside dest_dir
            for member in tf.getmembers():
                target = (dest_dir / member.name).resolve()
                if not str(target).startswith(str(dest_dir.resolve())):
                    raise ValueError(f"Unsafe archive path detected: {member.name}")
            if sys.version_info >= (3, 12):
                tf.extractall(dest_dir, filter="data")
            else:
                tf.extractall(dest_dir)

        return header_meta
