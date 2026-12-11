<!--
Copyright (c) 2024-2026 OptiFi Organization and Authorized Contributors. All Rights Reserved.
Proprietary and Confidential. Restricted to OptiFi Organization and authorized contributors only.
External AI/ML training, scraping, or model ingestion is strictly prohibited. See LICENSE.
-->
# `.ofpkg` Container Format (`OPTF` v1)

> Defines the custom universal compressed and encrypted artifact container used by `infra/forge`.

---

## 1. Binary Layout

```text
+-----------------------------------------------------------------------+
| 4B Magic: 'O','P','T','F'  | 1B Version (0x01) | 1B Flags             |
| 1B Target OS (1=Lin,2=Win) | 1B Reserved (0)   | 2B Header JSON Len   |
+-----------------------------------------------------------------------+
| Public Metadata Header (UTF-8 JSON, authenticated as AAD)             |
+-----------------------------------------------------------------------+
| 16B PBKDF2 Salt | 12B Nonce | 32B Compressed Payload SHA-256          |
+-----------------------------------------------------------------------+
| LZMA2 (.xz) Tar Payload (Encrypted with AES-256-GCM or AES-CBC+HMAC)  |
+-----------------------------------------------------------------------+
```

## 2. Security & Memory Design
- **Public Metadata + AAD**: `forge inspect` reads `series`, `os`, `arch`, `build_number`, and `short_hash` before allocating decompression buffers or asking for a passphrase, while binding the header JSON as Additional Authenticated Data (AAD).
- **Memory-Bounded LZMA2**: `lzma.FILTER_LZMA2` uses `preset=6` and configurable `dict_size` (`dict_mb = 16`, ~18 MB extraction RAM).
- **Key Derivation**: `PBKDF2-HMAC-SHA256` (`200,000` iterations, `64`-byte derived key). Uses `AES-256-GCM` when Python `cryptography` is available, or `openssl` `AES-256-CBC` + `HMAC-SHA256` Encrypt-then-MAC fallback.
- **Path Traversal Guard**: `OptiContainerArchiver::unpack` validates every `tar` member path resolves inside `dest_dir`.
