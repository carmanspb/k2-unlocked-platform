# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 219259732+carmanspb@users.noreply.github.com
# Source: https://github.com/carmanspb/k2-unlocked-platform
"""Verify Ed25519 release signatures using stock Creality's libcrypto."""

import base64
import ctypes
import os
import stat

STOCK_CRYPTO = "/usr/lib/libcrypto.so.1.1"
ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def verify_signature(data, key, signature, *, library=STOCK_CRYPTO):
    descriptor = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4096:
            raise ValueError("Invalid trusted release key file")
        lines = stream.read(4097).splitlines()
    if len(lines) != 3 or lines[0] != b"-----BEGIN PUBLIC KEY-----" or lines[2] != b"-----END PUBLIC KEY-----":
        raise ValueError("Expected a PEM Ed25519 public key")
    key_bytes = base64.b64decode(lines[1], validate=True)
    if not key_bytes.startswith(ED25519_SPKI) or len(key_bytes) != len(ED25519_SPKI) + 32 or len(signature) != 64:
        raise ValueError("Invalid Ed25519 public key or signature size")

    crypto = ctypes.CDLL(library)
    void, pointer, length, integer = None, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int
    for name, result, arguments in (
        ("OBJ_sn2nid", integer, (ctypes.c_char_p,)),
        ("EVP_PKEY_new_raw_public_key", pointer, (integer, pointer, ctypes.c_char_p, length)),
        ("EVP_PKEY_free", void, (pointer,)),
        ("EVP_MD_CTX_new", pointer, ()),
        ("EVP_MD_CTX_free", void, (pointer,)),
        ("EVP_DigestVerifyInit", integer, (pointer, pointer, pointer, pointer, pointer)),
        ("EVP_DigestVerify", integer, (pointer, ctypes.c_char_p, length, ctypes.c_char_p, length)),
    ):
        function = getattr(crypto, name)
        function.restype, function.argtypes = result, arguments

    algorithm = crypto.OBJ_sn2nid(b"ED25519")
    public = crypto.EVP_PKEY_new_raw_public_key(algorithm, None, key_bytes[len(ED25519_SPKI):], 32)
    if not public:
        raise ValueError("Stock crypto could not load the Ed25519 key")
    context = crypto.EVP_MD_CTX_new()
    try:
        valid = (context and crypto.EVP_DigestVerifyInit(context, None, None, None, public) == 1
                 and crypto.EVP_DigestVerify(context, signature, len(signature), data, len(data)) == 1)
        if not valid:
            raise ValueError("Installer manifest signature verification failed")
    finally:
        crypto.EVP_MD_CTX_free(context)
        crypto.EVP_PKEY_free(public)
