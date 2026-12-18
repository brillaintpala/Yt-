#!/usr/bin/env python3
"""Assemble and v1-sign the YTDub Studio APK using only the Python stdlib + openssl.

Stages:
  build_apk.py <base.apk> <classes.dex> <out.apk> [--keydir DIR]
      merge classes.dex into the aapt2-linked base APK, then apply a JAR (v1)
      signature: META-INF/MANIFEST.MF with SHA-256 digests, CERT.SF, and a
      PKCS#7/CMS CERT.RSA produced by `openssl cms -sign`.

  build_apk.py --verify <apk>
      independent structural verification: every archive entry digest must match
      MANIFEST.MF, CERT.SF must match the manifest, and the CMS signature over
      CERT.SF must validate (mirrors what Android's v1 scheme checks).

The signing key (key.pem / cert.pem) is generated once into --keydir and must
never be committed to git.
"""
import argparse
import base64
import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile


def sha256_b64(data: bytes) -> str:
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


def wrap_manifest_line(line: str) -> str:
    """JAR manifest line: max 72 bytes per physical line, continuations start
    with a single space. Lines are CRLF-terminated."""
    raw = line.encode("utf-8")
    if len(raw) <= 70:
        return line + "\r\n"
    out, first = [], True
    text = line
    while text:
        limit = 70 if first else 69
        chunk = text[:limit]
        out.append(("" if first else " ") + chunk)
        text = text[len(chunk):]
        first = False
    return "\r\n".join(out) + "\r\n"


def build_manifest(entries):
    """entries: [(name, bytes)] -> (manifest_bytes, [(name, section_bytes)])"""
    main = "".join(
        wrap_manifest_line(l)
        for l in (
            "Manifest-Version: 1.0",
            "Created-By: YTDub Studio build",
            "Signature-Version: 1.0",
        )
    )
    manifest = main + "\r\n"
    sections = []
    for name, data in entries:
        section = (
            wrap_manifest_line("Name: " + name)
            + wrap_manifest_line("SHA-256-Digest: " + sha256_b64(data))
            + "\r\n"
        )
        manifest += section
        sections.append((name, section))
    return manifest.encode("utf-8"), sections


def build_sf(manifest_bytes, sections):
    main = "".join(
        wrap_manifest_line(l)
        for l in (
            "Manifest-Version: 1.0",
            "Created-By: YTDub Studio build",
            "SHA-256-Digest-Manifest: " + sha256_b64(manifest_bytes),
        )
    )
    sf = main + "\r\n"
    for name, section in sections:
        sf += (
            wrap_manifest_line("Name: " + name)
            + wrap_manifest_line("SHA-256-Digest: " + sha256_b64(section.encode("utf-8")))
            + "\r\n"
        )
    return sf.encode("utf-8")


def ensure_key(keydir):
    key = os.path.join(keydir, "key.pem")
    cert = os.path.join(keydir, "cert.pem")
    if not (os.path.exists(key) and os.path.exists(cert)):
        os.makedirs(keydir, exist_ok=True)
        subprocess.run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256",
                "-nodes", "-days", "7300",
                "-keyout", key, "-out", cert,
                "-subj", "/O=YTDub Studio/CN=YTDub Studio",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.chmod(key, 0o600)
        print(f"[key] generated signing key in {keydir}")
    return key, cert


def cms_sign(sf_bytes, key, cert, out_path):
    with tempfile.NamedTemporaryFile(suffix=".sf", delete=False) as tmp:
        tmp.write(sf_bytes)
        sf_path = tmp.name
    try:
        subprocess.run(
            [
                "openssl", "cms", "-sign", "-binary",
                "-in", sf_path,
                "-signer", cert, "-inkey", key,
                "-outform", "DER", "-out", out_path,
                "-nodetach", "-md", "sha256", "-nosmimecap",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    finally:
        os.unlink(sf_path)


def assemble(base_apk, dex_path, out_apk, keydir):
    with open(dex_path, "rb") as fh:
        dex = fh.read()
    if dex[:4] != b"dex\n":
        raise SystemExit("classes.dex has a bad magic header")

    with zipfile.ZipFile(base_apk) as src:
        items = []
        for info in src.infolist():
            if info.filename.endswith("/"):
                continue
            if info.filename.startswith("META-INF/"):
                continue  # never carry over unsigned leftovers
            items.append((info, src.read(info.filename)))

    # classes.dex goes in after the aapt2 output, before the signature files.
    dex_info = zipfile.ZipInfo("classes.dex")
    dex_info.compress_type = zipfile.ZIP_DEFLATED
    dex_info.external_attr = 0o644 << 16
    items.append((dex_info, dex))

    entries = [(info.filename, data) for info, data in items]
    manifest_bytes, sections = build_manifest(entries)
    sf_bytes = build_sf(manifest_bytes, sections)

    key, cert = ensure_key(keydir)
    with tempfile.TemporaryDirectory() as tmpdir:
        rsa_path = os.path.join(tmpdir, "CERT.RSA")
        cms_sign(sf_bytes, key, cert, rsa_path)
        with open(rsa_path, "rb") as fh:
            rsa_bytes = fh.read()

    def meta_info(name):
        zi = zipfile.ZipInfo("META-INF/" + name)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.external_attr = 0o644 << 16
        return zi

    with zipfile.ZipFile(out_apk, "w") as out:
        for info, data in items:
            out.writestr(info, data)
        out.writestr(meta_info("MANIFEST.MF"), manifest_bytes)
        out.writestr(meta_info("CERT.SF"), sf_bytes)
        out.writestr(meta_info("CERT.RSA"), rsa_bytes)

    size = os.path.getsize(out_apk)
    print(f"[sign] {out_apk} ({size} bytes, {len(entries)} signed entries)")


def verify(apk_path):
    errors = []
    with zipfile.ZipFile(apk_path) as zf:
        names = zf.namelist()
        for required in ("AndroidManifest.xml", "classes.dex",
                         "META-INF/MANIFEST.MF", "META-INF/CERT.SF",
                         "META-INF/CERT.RSA"):
            if required not in names:
                errors.append(f"missing {required}")
        if errors:
            raise SystemExit("verify failed: " + "; ".join(errors))

        manifest = zf.read("META-INF/MANIFEST.MF")
        sf = zf.read("META-INF/CERT.SF")

        # 1. every archive entry's digest must match MANIFEST.MF
        sections, current = {}, []
        for line in manifest.decode("utf-8").split("\r\n"):
            if line == "":
                if current:
                    name = None
                    digest = None
                    for l in current:
                        if l.startswith("Name: "):
                            name = l[6:]
                        elif l.startswith("SHA-256-Digest: "):
                            digest = l[16:]
                    if name and digest:
                        # ManifestDigester hashes the section INCLUDING its
                        # trailing blank line (lengthWithBlankLine).
                        sections[name] = ("\r\n".join(current) + "\r\n\r\n").encode("utf-8")
                        stored_digest = digest
                        # verify digest against the archive entry below
                        if name not in names:
                            errors.append(f"manifest lists missing entry {name}")
                        else:
                            actual = sha256_b64(zf.read(name))
                            if actual != stored_digest:
                                errors.append(f"digest mismatch for {name}")
                    current = []
                continue
            if line.startswith(" ") and current:
                current[-1] += line[1:]
            else:
                current.append(line)

        for name in names:
            if name.startswith("META-INF/") or name.endswith("/"):
                continue
            if name not in sections:
                errors.append(f"unsigned entry {name}")

        # 2. CERT.SF sections must hash the matching MANIFEST.MF sections
        sf_sections, current = {}, []
        for line in sf.decode("utf-8").split("\r\n"):
            if line == "":
                if current:
                    name = digest = None
                    for l in current:
                        if l.startswith("Name: "):
                            name = l[6:]
                        elif l.startswith("SHA-256-Digest: "):
                            digest = l[16:]
                    if name and digest:
                        if name not in sections:
                            errors.append(f"CERT.SF names unknown section {name}")
                        elif sha256_b64(sections[name]) != digest:
                            errors.append(f"CERT.SF digest mismatch for {name}")
                    current = []
                continue
            if line.startswith(" ") and current:
                current[-1] += line[1:]
            else:
                current.append(line)

        # whole-manifest digest in CERT.SF main section
        if b"SHA-256-Digest-Manifest: " in sf:
            expected = sf.split(b"SHA-256-Digest-Manifest: ", 1)[1].split(b"\r\n", 1)[0].decode("ascii")
            if sha256_b64(manifest) != expected:
                errors.append("SHA-256-Digest-Manifest mismatch")

        # 3. CMS signature over CERT.SF
        with tempfile.TemporaryDirectory() as tmpdir:
            sf_path = os.path.join(tmpdir, "CERT.SF")
            rsa_path = os.path.join(tmpdir, "CERT.RSA")
            with open(sf_path, "wb") as fh:
                fh.write(sf)
            with open(rsa_path, "wb") as fh:
                fh.write(zf.read("META-INF/CERT.RSA"))
            proc = subprocess.run(
                [
                    "openssl", "cms", "-verify", "-binary",
                    "-inform", "DER", "-in", rsa_path,
                    "-content", sf_path,
                    "-noverify", "-purpose", "any",
                    "-out", os.path.join(tmpdir, "out"),
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            if proc.returncode != 0:
                errors.append(
                    "CMS signature invalid: "
                    + proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1]
                )

    if errors:
        raise SystemExit("verify FAILED:\n  - " + "\n  - ".join(errors))
    print(f"[verify] {apk_path}: all entry digests, CERT.SF and CMS signature OK")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify", metavar="APK", help="verify an existing APK and exit")
    ap.add_argument("base", nargs="?", help="aapt2-linked base APK")
    ap.add_argument("dex", nargs="?", help="classes.dex produced by d8")
    ap.add_argument("out", nargs="?", help="output APK path")
    ap.add_argument("--keydir", default=".keys", help="signing key directory")
    args = ap.parse_args()

    if args.verify:
        verify(args.verify)
        return
    if not (args.base and args.dex and args.out):
        ap.error("base, dex and out are required (or use --verify)")
    assemble(args.base, args.dex, args.out, args.keydir)


if __name__ == "__main__":
    main()
